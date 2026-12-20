"""R2 planning pipeline: the Lambda handlers behind PlanningStateMachine (CONTRACTS.md §3, §5).

GenerateOptions -> WeatherRisk -> Optimize -> IsFeasible -> [Negotiate] -> Mediate (R4) -> MarkPlansReady.
Each handler gets the Step Functions state, does one job and returns the state with ids/flags added.
Option lists never travel between states (256 KB payload limit): they live in DynamoDB RUN#<runId>#OPTIONS.
Timetables/fares are MOCK (S3 data/options.json from tools/mockdata; with --realistic the train timings are REAL
datameet/railways data, fares/days estimated); the fog forecast is LIVE (Open-Meteo).
RUN options above GZIP_OVER bytes are stored gzip-compressed (DynamoDB items max 400 KB); use put/get_run_options.
"""
from __future__ import annotations

import gzip
import json
import os
import urllib.request

import concessions
import days
import engine
import fog as fog_mod
from converge_common import models, store

OPTIONS_TTL_DAYS = 14
PLANSET_TTL_DAYS = 30
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_TIMEOUT_S = 4
GZIP_OVER = 250_000          # bytes of JSON; a 10-day, 6-city room with the realistic dataset is ~400 KB raw


def put_run_options(gid: str, run_id: str, item: dict) -> None:
    """RUN#<runId>#OPTIONS. Small lists stay plain JSON ({"options": [...]}, as in CONTRACTS.md §3); large ones go
    into one gzip Binary attribute `optionsGz` so the item stays far below DynamoDB's 400 KB limit."""
    raw = json.dumps(item["options"]).encode()
    if len(raw) <= GZIP_OVER:
        store.put(gid, models.SK.run_options(run_id), item, ttl_days=OPTIONS_TTL_DAYS)
        return
    rest = store.to_ddb({k: v for k, v in item.items() if k != "options"})
    store.table().put_item(Item={"PK": store.pk(gid), "SK": models.SK.run_options(run_id), **rest,
                                 "optionsGz": gzip.compress(raw), "ttl": store.now() + OPTIONS_TTL_DAYS * 86400})


def get_run_options(gid: str, run_id: str) -> dict | None:
    """-> {"options": [...], ...other keys} for either storage form, or None."""
    raw = store.table().get_item(Key={"PK": store.pk(gid), "SK": models.SK.run_options(run_id)}).get("Item")
    if not raw:
        return None
    gz = raw.pop("optionsGz", None)
    item = store.from_ddb(raw)
    if gz is not None:
        item["options"] = json.loads(gzip.decompress(bytes(getattr(gz, "value", gz))))
    return item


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
    put_run_options(gid, run_id, {"options": opts})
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


# ------------------------------------------------------------------ live fog ALONG the route (FOG_MODE=live)
# The mock risk already contains a typical-fog term (tools/mockdata risk_from_fog: mu += k x fog, pCancel += c x fog,
# flights only when departing 05-10 IST). In live mode that typical fog is SWAPPED for the forecast fog the journey
# will actually pass through, with the same coefficients, so fog is never counted twice.
def _hour_index(series: dict) -> tuple[int, dict]:
    """{epoch str: vis} -> (first slot, {slot epoch: vis}) for O(1) lookups (slots are 1 h apart)."""
    slots = {int(t): v for t, v in series.items()}
    return (min(slots) if slots else 0), slots


def route_points(option: dict, stops: list[dict], dest: dict) -> list[tuple[dict, int, float]]:
    """[(point, epoch it is passed, weight)] for the stops and Goa. weight = share of the journey the segment
    ending at that point covers, so a long fog-bound stretch counts more than a short one."""
    dur = option["arrive"] - option["depart"]
    pts, last = [], 0.0
    for s in sorted(stops, key=lambda x: x["progress"]):
        pts.append((s, int(option["depart"] + s["progress"] * dur), max(s["progress"] - last, 0.02)))
        last = s["progress"]
    pts.append(({**dest, "code": dest.get("code", "GOA"), "fogZone": "low"}, option["arrive"], max(1 - last, 0.02)))
    return pts


def route_fog(points: list[tuple[dict, int, float]], series: dict, baseline: dict) -> tuple[float, int]:
    """Weighted mean fog (0..1) over the route at passage times; second value = how many points had live data."""
    total = weight = 0.0
    live = 0
    for p, epoch, w in points:
        fog = None
        idx = series.get(p["code"])
        if idx:
            t0, slots = idx
            vis = slots.get(t0 + ((epoch - t0) // 3600) * 3600)
            if vis is not None:
                fog, live = models.fog_level_from_visibility(vis), live + 1
        if fog is None:
            fog = fog_mod.baseline_fog(p, epoch, baseline)
        total, weight = total + fog * w, weight + w
    return (round(total / weight, 3) if weight else 0.0), live


refog_risk = fog_mod.refog_risk          # shared with the monitor (travel_steps.prior_risk)


def apply_route_fog(opts: list[dict], hubs_doc: dict, routes_doc: dict, http_get=None) -> dict:
    """Live mode: set every option's fogExposure from the forecast at each stop on its real route.
    Returns {"withRoute": n options that had a real route, "livePoints": points with forecast data}."""
    dest = hubs_doc.get("destination") or {"code": "GOA", "lat": 15.27, "lon": 73.96}
    baseline = hubs_doc.get("fogNightBaseline") or {}
    plans = []
    for o in opts:
        stops = fog_mod.journey_hubs(o, hubs_doc, "live", routes_doc)
        if stops:
            plans.append((o, route_points(o, stops, dest)))
    unique = {p["code"]: p for _, pts in plans for p, _, _ in pts}
    raw = fog_mod.openmeteo_series(list(unique.values()), days=16, http_get=http_get)
    series = {code: _hour_index(s) for code, s in raw.items()}
    live_points = 0
    for o, pts in plans:
        fog, live = route_fog(pts, series, baseline)
        o["risk"] = refog_risk(o["risk"], o["mode"], o["depart"], fog)
        live_points += live
    return {"withRoute": len(plans), "livePoints": live_points}


def weather_risk(event, _ctx):
    """B1: scale each option's delay model by the LIVE fog forecast at its origin (Open-Meteo visibility).

    weatherConfidence = "live" if every origin got a forecast, else "baseline" (those options keep the mock risk).
    Idempotent: Step Functions may retry this state, so a run that was already adjusted is not adjusted twice.
    """
    gid, run_id = event["groupId"], event["runId"]
    item = get_run_options(gid, run_id) or {"options": []}
    if "weatherConfidence" in item:                                    # already done (retry after success)
        return {**event, "fogForecast": item.get("fogForecast", {}), "weatherConfidence": item["weatherConfidence"]}
    opts = item["options"]
    if os.environ.get("FOG_MODE", "live") == "live":
        routes_doc = fog_mod.load_routes()
        try:
            hubs_doc = fog_mod.load_hubs()
        except Exception:                                              # noqa: BLE001
            hubs_doc = {}
        if routes_doc:
            stats = apply_route_fog(opts, hubs_doc, routes_doc)
            confidence = "live" if stats["livePoints"] else "baseline"
            print(json.dumps({"msg": "route fog", "groupId": gid, **stats}))
            by_city: dict[str, list[float]] = {}
            for o in opts:
                by_city.setdefault(o["origin"], []).append(o["risk"]["fogExposure"])
            fog_out = {c: round(sum(v) / len(v), 3) for c, v in by_city.items()}   # mean fog along the routes
            put_run_options(gid, run_id, {"options": opts, "fogForecast": fog_out, "weatherConfidence": confidence,
                                          "fogSource": "route"})
            return {**event, "fogForecast": fog_out, "weatherConfidence": confidence}
    # demo mode, or no routes.json uploaded: the v1 origin-city forecast (mock fogExposure x live origin fog)
    cities = sorted({o["origin"] for o in opts})
    fog = {c: fog_level(v) for c, v in _fetch_min_visibility(cities).items()}
    for o in opts:
        if fog.get(o["origin"]) is not None:
            o["risk"] = adjust_risk(o["risk"], fog[o["origin"]])
    confidence = "live" if cities and all(fog.get(c) is not None for c in cities) else "baseline"
    fog_out = {c: (round(f, 3) if f is not None else None) for c, f in fog.items()}
    put_run_options(gid, run_id, {"options": opts, "fogForecast": fog_out, "weatherConfidence": confidence})
    return {**event, "fogForecast": fog_out, "weatherConfidence": confidence}


# ------------------------------------------------------------------ Optimize / Negotiate
def _fallback_explanation(feasible: bool, blocked: list[str], offers: list[dict], members: dict) -> str:
    """Template text so PLANSET always has an explanation, even if the Mediator agent (R4) fails."""
    name = lambda p: members.get(p, {}).get("name", p)                    # noqa: E731
    if feasible:
        return ("We found plans that get everyone to Goa: compare the tightest, cheapest, safest and fairest "
                "options and vote for one.")
    if not blocked:
        why = (f"everyone has options, but none get the whole group there within {engine.MAX_SPREAD_SEC // 3600} h of "
               f"each other with at least a {round(engine.MIN_P_ALL_BY_TARGET * 100)}% chance that all arrive on time")
        if offers:
            o = offers[0]
            return f"No plan works yet: {why}. If {name(o['member'])} accepts '{o['concession']}', a plan becomes possible."
        return f"No plan works yet: {why}, and no small change fixes it."
    who = ", ".join(name(p) for p in blocked)
    if offers:
        o = offers[0]
        return (f"No plan fits everyone's limits ({who} has no option that works). If {name(o['member'])} "
                f"accepts '{o['concession']}', a plan becomes possible.")
    return f"No plan fits everyone's limits ({who} has no option that works), and no single concession fixes it."


def optimize(event, _ctx):
    """Run engine.solve and write PLANSET#<runId> (CONTRACTS.md PlanSet). Returns {planSetId, feasible, blocked}."""
    gid, run_id = event["groupId"], event["runId"]
    members = store.members(gid)
    opts = get_run_options(gid, run_id)["options"]
    res = engine.solve(members, opts)
    plan_set = {
        "planSetId": run_id, "feasible": res["feasible"], "blocked": res["blocked"], "plans": res["plans"],
        "offers": [], "explanation": _fallback_explanation(res["feasible"], res["blocked"], [], members),
        "explanationFallback": True, "weatherConfidence": event.get("weatherConfidence", "baseline"),
        "createdAt": store.now(),
    }
    if res["feasible"]:
        try:                                    # the day ladder is an extra: any failure keeps the normal plans
            plan_set["dayPlans"] = days.rank_days(members, opts)
        except Exception as exc:                # noqa: BLE001
            print(json.dumps({"level": "WARN", "msg": "rank_days failed", "groupId": gid, "error": type(exc).__name__}))
    store.put(gid, models.SK.planset(run_id), plan_set, ttl_days=PLANSET_TTL_DAYS)
    return {**event, "planSetId": run_id, "feasible": res["feasible"], "blocked": res["blocked"]}


def negotiate(event, _ctx):
    """Infeasible group: concessions.find_deals searches every change (and pairs of changes) for every member,
    cheapest ask first, budget last; the deals become the PLANSET offers. feasible stays false (the plans come with
    the offers); the Mediator explains them and the chat agent asks the people involved privately."""
    gid, run_id, ps_id = event["groupId"], event["runId"], event["planSetId"]
    members = store.members(gid)
    opts = get_run_options(gid, run_id)["options"]
    offers = concessions.find_deals(members, opts)["offers"]
    ps = store.get(gid, models.SK.planset(ps_id))
    ps.pop("PK", None), ps.pop("SK", None), ps.pop("ttl", None)
    ps["offers"] = offers
    ps["explanation"] = _fallback_explanation(ps["feasible"], ps["blocked"], offers, members)
    store.put(gid, models.SK.planset(ps_id), ps, ttl_days=PLANSET_TTL_DAYS)
    return {**event, "offerCount": len(offers)}
