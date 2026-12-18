"""R2 planning pipeline: the Lambda handlers behind PlanningStateMachine (CONTRACTS.md §3, §5).

GenerateOptions -> WeatherRisk -> Optimize -> IsFeasible -> [Negotiate] -> Mediate (R4) -> MarkPlansReady.
Each handler gets the Step Functions state, does one job and returns the state with ids/flags added.
Option lists never travel between states (256 KB payload limit): they live in DynamoDB RUN#<runId>#OPTIONS.
Timetables/fares are MOCK (S3 data/options.json from tools/mockdata); the fog forecast is LIVE (Open-Meteo).
"""
from __future__ import annotations

import json
import urllib.request

import engine
from converge_common import models, store

OPTIONS_TTL_DAYS = 14
PLANSET_TTL_DAYS = 30
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_TIMEOUT_S = 4


# ------------------------------------------------------------------ GenerateOptions
def load_options(event, _ctx):
    """Options arriving inside the group's window, with seats, from the members' origins -> RUN#<runId>#OPTIONS.

    Raises ValueError (-> MarkFailed with a readable lastError) if fewer than 2 members have submitted.
    Returns the state plus {runId, memberCount, noOptions: [memberIds without any feasible option]}.
    """
    gid, run_id = event["groupId"], event["runId"]
    group = store.get(gid, models.SK.META)
    if not group:
        raise ValueError(f"Group {gid} not found")
    members = store.members(gid)
    if len(members) < models.MIN_MEMBERS_TO_PLAN:
        raise ValueError("Need at least 2 submitted members")
    lo, hi = group["arriveFromEpoch"], group["arriveToEpoch"]
    origins = {m["origin"] for m in members.values()}
    opts = [o for o in store.load_options()
            if o["origin"] in origins and lo <= o["arrive"] <= hi and o.get("seatsLeft", 1) > 0]
    store.put(gid, models.SK.run_options(run_id), {"options": opts}, ttl_days=OPTIONS_TTL_DAYS)
    no_options = sorted(p for p, m in members.items() if not engine.feasible_options(m, opts))
    return {**event, "runId": run_id, "memberCount": len(members), "noOptions": no_options}


# ------------------------------------------------------------------ WeatherRisk
def fog_level(min_visibility_m: float | None) -> float | None:
    """Worst visibility in the forecast -> fog level 0..1 (contract §7.6 formula). None = no data."""
    return None if min_visibility_m is None else models.fog_level_from_visibility(min_visibility_m)


def adjust_risk(risk: dict, fog: float) -> dict:
    """Fog makes an option riskier in proportion to how exposed it is (its fogExposure):
    mu += 0.8 x fog x fogExposure (median delay x e^(0.8 at worst)); pCancel x (1 + 2 x fog), capped at 0.5."""
    r = dict(risk)
    r["mu"] = round(r["mu"] + 0.8 * fog * r.get("fogExposure", 0), 3)
    r["pCancel"] = round(min(r["pCancel"] * (1 + 2 * fog), 0.5), 4)
    return r


def _fetch_min_visibility(cities: list[str]) -> dict[str, float | None]:
    """Minimum hourly visibility (m) over the next 48 h per city, ONE batched Open-Meteo call.
    Any failure (network, timeout, bad JSON) -> None for every city (caller falls back to the baseline)."""
    coords = [(c, models.CITIES[c]) for c in cities if c in models.CITIES]
    out: dict[str, float | None] = {c: None for c in cities}
    if not coords:
        return out
    url = (f"{OPEN_METEO_URL}?latitude={','.join(str(v['lat']) for _, v in coords)}"
           f"&longitude={','.join(str(v['lon']) for _, v in coords)}"
           f"&hourly=visibility&forecast_days=2&timezone=Asia%2FKolkata")
    try:
        with urllib.request.urlopen(url, timeout=WEATHER_TIMEOUT_S) as r:
            body = json.load(r)
        results = body if isinstance(body, list) else [body]          # one location -> object, several -> list
        for (city, _), res in zip(coords, results):
            vis = [v for v in (res.get("hourly") or {}).get("visibility") or [] if v is not None]
            out[city] = min(vis) if vis else None
    except Exception:                                                  # noqa: BLE001 - any failure -> baseline
        pass
    return out


def weather_risk(event, _ctx):
    """B1: scale each option's delay model by the LIVE fog forecast at its origin (Open-Meteo visibility).

    weatherConfidence = "live" if every origin got a forecast, else "baseline" (those options keep the mock risk).
    Idempotent: Step Functions may retry this state, so a run that was already adjusted is not adjusted twice.
    """
    gid, run_id = event["groupId"], event["runId"]
    item = store.get(gid, models.SK.run_options(run_id)) or {"options": []}
    if "weatherConfidence" in item:                                    # already done (retry after success)
        return {**event, "fogForecast": item.get("fogForecast", {}), "weatherConfidence": item["weatherConfidence"]}
    opts = item["options"]
    cities = sorted({o["origin"] for o in opts})
    fog = {c: fog_level(v) for c, v in _fetch_min_visibility(cities).items()}
    for o in opts:
        if fog.get(o["origin"]) is not None:
            o["risk"] = adjust_risk(o["risk"], fog[o["origin"]])
    confidence = "live" if cities and all(fog.get(c) is not None for c in cities) else "baseline"
    fog_out = {c: (round(f, 3) if f is not None else None) for c, f in fog.items()}
    store.put(gid, models.SK.run_options(run_id), {"options": opts, "fogForecast": fog_out,
                                                    "weatherConfidence": confidence}, ttl_days=OPTIONS_TTL_DAYS)
    return {**event, "fogForecast": fog_out, "weatherConfidence": confidence}


# ------------------------------------------------------------------ Optimize / Negotiate
def _fallback_explanation(feasible: bool, blocked: list[str], offers: list[dict], members: dict) -> str:
    """Template text so PLANSET always has an explanation, even if the Mediator agent (R4) fails."""
    name = lambda p: members.get(p, {}).get("name", p)                    # noqa: E731
    if feasible:
        return ("We found plans that get everyone to Goa: compare the tightest, cheapest, safest and fairest "
                "options and vote for one.")
    who = ", ".join(name(p) for p in blocked) or "the group"
    if offers:
        o = offers[0]
        return (f"No plan fits everyone's limits ({who} has no option that works). If {name(o['member'])} "
                f"accepts '{o['concession']}', a plan becomes possible.")
    return f"No plan fits everyone's limits ({who} has no option that works), and no single concession fixes it."


def optimize(event, _ctx):
    """Run engine.solve and write PLANSET#<runId> (CONTRACTS.md PlanSet). Returns {planSetId, feasible, blocked}."""
    gid, run_id = event["groupId"], event["runId"]
    members = store.members(gid)
    opts = store.get(gid, models.SK.run_options(run_id))["options"]
    res = engine.solve(members, opts)
    plan_set = {
        "planSetId": run_id, "feasible": res["feasible"], "blocked": res["blocked"], "plans": res["plans"],
        "offers": [], "explanation": _fallback_explanation(res["feasible"], res["blocked"], [], members),
        "explanationFallback": True, "weatherConfidence": event.get("weatherConfidence", "baseline"),
        "createdAt": store.now(),
    }
    store.put(gid, models.SK.planset(run_id), plan_set, ttl_days=PLANSET_TTL_DAYS)
    return {**event, "planSetId": run_id, "feasible": res["feasible"], "blocked": res["blocked"]}


def negotiate(event, _ctx):
    """Infeasible group: engine.negotiate prices each concession; offers are merged into the PLANSET.
    feasible stays false (the plans come with the offers); the Mediator explains them."""
    gid, run_id, ps_id = event["groupId"], event["runId"], event["planSetId"]
    members = store.members(gid)
    opts = store.get(gid, models.SK.run_options(run_id))["options"]
    offers = engine.negotiate(members, opts)["offers"]
    ps = store.get(gid, models.SK.planset(ps_id))
    ps.pop("PK", None), ps.pop("SK", None), ps.pop("ttl", None)
    ps["offers"] = offers
    ps["explanation"] = _fallback_explanation(ps["feasible"], ps["blocked"], offers, members)
    store.put(gid, models.SK.planset(ps_id), ps, ttl_days=PLANSET_TTL_DAYS)
    return {**event, "offerCount": len(offers)}
