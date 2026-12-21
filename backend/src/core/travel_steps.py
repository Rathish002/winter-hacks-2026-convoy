"""R3 travel pipeline: what happens after the group locks a plan.

  prepare_travel  API -> sync invoke on lock: LOCKED_PLAN + JOURNEY#<m> + META.meetupTargetEpoch
  lock            MonitorStateMachine first/last step: one monitor run per group at a time
  estimate        delay estimate per journey from signals (Kalman)
  assess_risk     forecast arrival (fog ahead) -> P(miss meetup) per member -> ASSESS
  alert_policy    WATCH / HEADS_UP / ACT with hysteresis, cooldowns and one-question-at-a-time
  replan          propose (reroute_options -> PROPOSAL) / request_confirmation (CONFIRM + 2 emails) / apply

Named travel_steps (not travel) because backend/src/api/travel.py exists and tests put core and api on one sys.path.
"""
from __future__ import annotations

import json
import math
import os
import uuid

import boto3
from botocore.exceptions import ClientError

import concessions
import engine
import fog as fog_mod
import auto_moments
import providers
from converge_common import models, store

LOCK_EXPIRY_S = 600          # a crashed run frees the group after 10 min


def _data(item: dict) -> dict:
    """Item without its DynamoDB keys (store.get returns PK/SK too)."""
    return {k: v for k, v in item.items() if k not in ("PK", "SK", "ttl")}


# ------------------------------------------------------------------ prepare_travel
def resolve_choice(planset: dict, choice: str) -> tuple[dict, dict | None]:
    """`choice` is a plan label ("safest") or "offer:<i>" (a negotiated plan). Returns (plan, offer or None)."""
    if choice.startswith("day:"):
        rungs = planset.get("dayPlans") or []
        i = int(choice.split(":", 1)[1])
        if not 0 <= i < len(rungs):
            raise ValueError(f"choice {choice!r}: plan set has {len(rungs)} day plans")
        return rungs[i]["plan"], None
    if choice.startswith("offer:"):
        offers = planset.get("offers") or []
        i = int(choice.split(":", 1)[1])
        if not 0 <= i < len(offers):
            raise ValueError(f"choice {choice!r}: plan set has {len(offers)} offers")
        return offers[i]["plan"], offers[i]
    plan = next((p for p in planset.get("plans") or [] if p["label"] == choice), None)
    if plan is None:
        raise ValueError(f"choice {choice!r} is not a plan in {planset.get('planSetId')}")
    return plan, None


def journey_from_leg(member_id: str, leg: dict) -> dict:
    """Journey (CONTRACTS.md §2) exactly: the option's timing + PLANNED, no estimate until the monitor runs."""
    return {"memberId": member_id, "optionId": leg["optionId"], "bookedOptionId": None,
            "origin": leg["origin"], "mode": leg["mode"], "depart": leg["depart"],
            "scheduledArrive": leg["arrive"], "arrivalPoint": leg.get("arrivalPoint"),
            "status": "PLANNED", "fogLevel": (leg.get("risk") or {}).get("fogExposure", 0.0), "estimator": None}


def prepare_travel(event, _ctx):
    """API -> on lock, `{groupId, choice}` -> `{journeys, backups, meetupTargetEpoch}` (CONTRACTS.md §5).

    Idempotent: the API may retry the sync invoke; if LOCKED_PLAN already exists nothing is rewritten (journeys may
    have moved on to BOOKED/TRAVELLING since) and the existing counts are returned.
    """
    gid, choice = event["groupId"], event["choice"]
    existing = store.get(gid, models.SK.LOCKED_PLAN)
    if existing:
        return _counts(gid, existing)

    group = store.get(gid, models.SK.META)
    if not group or not group.get("currentPlanSet"):
        raise ValueError(f"group {gid} has no plan set to lock")
    planset = store.get(gid, models.SK.planset(group["currentPlanSet"]))
    if not planset:
        raise ValueError(f"plan set {group['currentPlanSet']} not found")
    plan, offer = resolve_choice(planset, choice)

    members = store.members(gid)
    if offer:   # the members accepted these concessions by agreeing to this deal, so their Plan B may use them too
        changes = offer.get("concessions") or [{"member": offer["member"], "concession": offer["concession"]}]
        members = concessions.apply_all(members, changes)

    lo, hi = group["arriveFromEpoch"], group["arriveToEpoch"]
    origins = {leg["origin"] for leg in plan["legs"].values()}
    options = providers.options(origins, lo, hi)
    backups = engine.compute_backups(plan, members, options)

    # journeys first, LOCKED_PLAN last: if we crash in between, a retry still sees "not prepared" and redoes it
    for member_id, leg in plan["legs"].items():
        store.put(gid, models.SK.journey(member_id), journey_from_leg(member_id, leg))
    locked = {"plan": plan, "choice": choice, "backups": backups}
    try:
        store.put(gid, models.SK.LOCKED_PLAN, locked, condition="attribute_not_exists(PK)")
    except ClientError as e:            # a concurrent retry won the race: same inputs, same result
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
    # update one attribute, never put the whole META back (the API writes META too)
    store.table().update_item(Key={"PK": store.pk(gid), "SK": models.SK.META},
                              UpdateExpression="SET meetupTargetEpoch = :t",
                              ExpressionAttributeValues={":t": int(plan["target"])})
    return {"journeys": len(plan["legs"]), "backups": len(backups), "meetupTargetEpoch": int(plan["target"])}


def _counts(gid: str, locked: dict) -> dict:
    group = store.get(gid, models.SK.META) or {}
    target = group.get("meetupTargetEpoch", locked["plan"]["target"])
    return {"journeys": len(locked["plan"]["legs"]), "backups": len(locked.get("backups") or {}),
            "meetupTargetEpoch": int(target)}


# ------------------------------------------------------------------ lock
def lock(event, _ctx):
    """`{action: acquire|release, groupId, owner}`; owner = Step Functions execution name.

    acquire: conditional put, succeeds if there is no LOCK, it has expired, or this run already owns it
             (a Step Functions retry of the same state must not lock itself out) -> {"acquired": bool}
    release: delete only our own lock (a run that outlived its expiry must not free a newer run's lock).
    """
    gid, owner, now = event["groupId"], event["owner"], int(store.now())
    key = {"PK": store.pk(gid), "SK": models.SK.LOCK}
    if event["action"] == "acquire":
        try:
            store.table().put_item(
                Item={**key, "owner": owner, "expiresAt": now + LOCK_EXPIRY_S, "ttl": now + 86400},
                ConditionExpression="attribute_not_exists(PK) OR expiresAt < :n OR #o = :o",
                ExpressionAttributeNames={"#o": "owner"},
                ExpressionAttributeValues={":n": now, ":o": owner})
            return {"acquired": True}
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return {"acquired": False}
            raise
    if event["action"] == "release":
        try:
            store.table().delete_item(Key=key, ConditionExpression="#o = :o",
                                      ExpressionAttributeNames={"#o": "owner"},
                                      ExpressionAttributeValues={":o": owner})
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        return {"released": True}
    raise ValueError(f"unknown lock action {event['action']!r}")


# ------------------------------------------------------------------ estimate
DEFAULT_RISK = {"mu": 2.5, "sigma": 0.8}      # used only if the journey's option can't be found (median ~12 min)
DONE = ("ARRIVED", "CANCELLED")


def fog_mode() -> str:
    mode = os.environ.get("FOG_MODE", "live")
    return mode if mode in models.FOG_MODES else "live"


def baseline_estimator(risk: dict, t: int) -> dict:
    """Prior before any signal: the option's lognormal delay (minutes) as mean and variance in seconds.
    mean = exp(mu + s^2/2), var = (exp(s^2) - 1) * exp(2 mu + s^2)."""
    mu, s = float(risk.get("mu", DEFAULT_RISK["mu"])), float(risk.get("sigma", DEFAULT_RISK["sigma"]))
    mean_min = math.exp(mu + s * s / 2)
    var_min2 = (math.exp(s * s) - 1) * math.exp(2 * mu + s * s)
    return {"delayMean": mean_min * 60, "delayVar": var_min2 * 3600, "t": int(t), "stalenessMin": 0.0,
            "cancelled": False}


def _journey_risk(journey: dict, locked: dict | None) -> dict:
    """The delay model of the option the member is on now (a REPLANNED journey points at its new option)."""
    by_id = {o["optionId"]: o for o in store.load_options()}
    opt = by_id.get(journey.get("optionId"))
    if opt is None and locked:
        opt = (locked.get("plan") or {}).get("legs", {}).get(journey["memberId"])
    return (opt or {}).get("risk") or DEFAULT_RISK


def prior_risk(journey: dict, risk: dict, hubs: list[dict]) -> dict:
    """The delay prior BEFORE any signal. The option's risk is the whole-trip delay INCLUDING typical fog; when the
    forecast adds the fog ahead itself (the journey has stops), that fog must come out of the prior, or it is
    counted twice (audit 20 Dec: a Delhi Rajdhani showed 296 +- 331 min and ACT at departure in clear weather)."""
    if not hubs:
        return risk                                     # drift fallback: the prior is the only fog term
    return fog_mod.refog_risk(risk, journey.get("mode", ""), int(journey.get("depart", 0)), 0.0)


GPS_MAX_OFF_ROUTE_KM = 40      # farther than this from the route: not on this journey, treat the ping as a heartbeat
GPS_MAX_AHEAD_S = 30 * 60      # trains rarely run > 30 min early; more means the projection is wrong


def route_polyline(journey: dict, hubs: list[dict], dest: dict | None) -> list[tuple[float, float, float]]:
    """[(lat, lon, scheduled progress)] origin -> stops -> Goa, for projecting a GPS fix onto the route."""
    city = models.CITIES.get(journey.get("origin", ""))
    if not city or not hubs:
        return []
    d = dest or {"lat": 15.27, "lon": 73.96}
    return ([(city["lat"], city["lon"], 0.0)] + [(h["lat"], h["lon"], float(h["progress"])) for h in
                                                  sorted(hubs, key=lambda h: h["progress"])]
            + [(d["lat"], d["lon"], 1.0)])


def gps_delay(line: list[tuple[float, float, float]], journey: dict, lat: float, lon: float, ts: int) -> float | None:
    """Delay (s) implied by a GPS fix: project it onto the route, read the SCHEDULED time at that point from the
    timetable progress, delay = ts - scheduled time. None when off the route, before departure, or implausibly early.
    Between two stops the train is assumed to move at the timetable's average speed (equirectangular projection)."""
    if len(line) < 2 or ts < journey["depart"]:
        return None
    kx = 111.32 * math.cos(math.radians(lat))                   # km per degree of longitude here
    best = None
    for (la1, lo1, p1), (la2, lo2, p2) in zip(line, line[1:]):
        ax, ay = (lo1 - lon) * kx, (la1 - lat) * 110.57
        bx, by = (lo2 - lon) * kx, (la2 - lat) * 110.57
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        f = 0.0 if seg2 == 0 else min(max(-(ax * dx + ay * dy) / seg2, 0.0), 1.0)
        dist = math.hypot(ax + f * dx, ay + f * dy)
        if best is None or dist < best[0]:
            best = (dist, p1 + f * (p2 - p1))
    if best is None or best[0] > GPS_MAX_OFF_ROUTE_KM:
        return None
    scheduled_at = journey["depart"] + best[1] * (journey["scheduledArrive"] - journey["depart"])
    delay = ts - scheduled_at
    if delay < -GPS_MAX_AHEAD_S:
        return None
    return max(delay, 0.0)


DEMO_SIGNAL_GAP_SEC = 15 * 60   # demo replay: each signal counts as >= one monitor interval after the previous one


def apply_signals(st: dict, signals: list[dict], fog: float, gate: bool, min_gap: int = 0,
                  gps_to_delay=None) -> tuple[dict, int]:
    """Fold signals (time order) into the estimator. Returns (state, number of rejected measurements).

    min_gap > 0 (demo mode only): the replay sends what would be ~15 min apart a few seconds apart, so the predict
    step adds almost no uncertainty and the filter stays sure of an old estimate (live E2E run: an official
    "290 min late" moved a 121 +- 4 min estimate only to 144). Treating each signal as >= min_gap after the previous
    one restores the uncertainty real time would have added. Live mode (min_gap 0) is unchanged.

    gps/official with delaySec -> Kalman update (after the plausibility gate, unless gate=False in demo mode, where
    the replay sends hours of delay seconds apart);  gps without delaySec -> heartbeat: time passes, staleness 0
    (the phone is alive, it just has no delay reading);  checkin -> predict with the status's fog boost;
    cancelled -> flag.  arrived is handled by the API (journey status), nothing to estimate.
    """
    rejected = 0
    for s in sorted(signals, key=lambda x: x["ts"]):
        kind, delay = s.get("type"), s.get("delaySec")
        source = s.get("source", kind)
        if kind == "gps" and delay is None and gps_to_delay and s.get("lat") is not None and s.get("lon") is not None:
            delay = gps_to_delay(float(s["lat"]), float(s["lon"]), int(s["ts"]))
            # position -> delay assumes timetable speed between stops: roughly +-10 min, so it is weighted like an
            # official status, not like a GPS delay reading (engine.MEASUREMENT_NOISE).
            source = "official"
        if min_gap and s["ts"] - st["t"] < min_gap:
            st = {**st, "t": s["ts"] - min_gap}        # predict over one virtual interval (kalman keeps t = ts after)
        if kind == "cancelled":
            st = {**st, "cancelled": True}
        elif delay is not None:
            if gate and not engine.is_plausible_measurement(st, delay, s["ts"]):
                rejected += 1
                st = engine.kalman_update(st, s["ts"], None, fog)       # time still passed
                continue
            st = engine.kalman_update(st, s["ts"], {"source": source, "delay": delay}, fog)
        elif kind == "checkin":
            st = engine.kalman_update(st, s["ts"], {"source": "checkin", "delay": None, "status": s.get("status")}, fog)
        elif kind == "gps":
            st = {**engine.kalman_update(st, s["ts"], None, fog), "stalenessMin": 0.0}
    return st, rejected


def _summary(st: dict | None, journey: dict) -> dict:
    """Assessment.estimates entry (CONTRACTS.md §2), minutes."""
    st = st or {"delayMean": 0, "delayVar": 0}
    return {"delayMin": round(st["delayMean"] / 60), "sdMin": round(math.sqrt(max(st["delayVar"], 0)) / 60),
            "stalenessMin": round(st.get("stalenessMin", 0)),
            "cancelled": bool(st.get("cancelled")) or journey.get("status") == "CANCELLED",
            "arrived": journey.get("status") == "ARRIVED"}


def estimate(event, _ctx):
    """B3: bring every journey's delay estimate up to now. Returns the state + `estimates` {memberId: summary}.

    before depart, no signals : lognormal prior of the option, staleness 0
    otherwise : start from the prior (at depart or just before the first signal) or the stored estimator, fold in
                new signals since estimator.t, then predict to now (variance grows with silence, faster in fog)
    ARRIVED / CANCELLED journeys are reported, not updated. Writes only `estimator` (and PLANNED/BOOKED ->
    TRAVELLING, CANCELLED) with update_item, so it never overwrites what the API writes (status ARRIVED, bookedOptionId).
    """
    gid, now = event["groupId"], int(store.now())
    locked = store.get(gid, models.SK.LOCKED_PLAN)
    gate = fog_mode() != "demo"
    try:
        hubs_doc = fog_mod.load_hubs()
    except Exception:                                              # noqa: BLE001
        hubs_doc = {}
    out = {}
    for j in store.query(gid, "JOURNEY#"):
        m = j["memberId"]
        if j.get("status") in DONE:
            out[m] = _summary(j.get("estimator"), j)
            continue
        hubs = fog_mod.journey_hubs(j, hubs_doc, fog_mode()) if j.get("mode") != "taxi" else []
        risk = prior_risk(j, _journey_risk(j, locked), hubs)
        # GPS fix -> delay in both fog modes (demo mode projects onto the hubs.json route, live onto routes.json stops)
        line = route_polyline(j, hubs, hubs_doc.get("destination")) if j.get("mode") != "flight" else []
        to_delay = (lambda la, lo, t, _j=j, _l=line: gps_delay(_l, {**_j, "scheduledArrive": _j["scheduledArrive"]},
                                                              la, lo, t)) if line else None
        st = j.get("estimator")
        all_signals = store.query(gid, f"SIGNAL#{m}#")
        if now < j["depart"] and not all_signals:
            st = baseline_estimator(risk, now)
        else:
            # signals before depart count too: a "departing 40 min late" announcement is real news (and the demo
            # replays its story before the mock train's date)
            first = min([j["depart"]] + [s["ts"] - 1 for s in all_signals])
            st = st or baseline_estimator(risk, first)
            signals = [s for s in all_signals if s["ts"] > st["t"]]
            st, rejected = apply_signals(st, signals, j.get("fogLevel", 0.5), gate,
                                         min_gap=0 if gate else DEMO_SIGNAL_GAP_SEC, gps_to_delay=to_delay)
            if rejected:
                print(json.dumps({"msg": "implausible measurements skipped", "member": m, "count": rejected}))
            if now > st["t"]:
                st = engine.kalman_update(st, now, None, j.get("fogLevel", 0.5))
        new_status = None
        if st.get("cancelled"):
            new_status = "CANCELLED"
        elif (now >= j["depart"] or any(s.get("type") in ("gps", "checkin") for s in all_signals)) \
                and j.get("status") in ("PLANNED", "BOOKED"):
            new_status = "TRAVELLING"
        _save_estimator(gid, m, st, j.get("status"), new_status)
        out[m] = _summary(st, {**j, "status": new_status or j.get("status")})
    travel_day_reminder(gid, now)
    return {**event, "estimates": out}


# ------------------------------------------------------------------ travel day
TRAVEL_DAY_SK = "NOTICE#TRAVEL_DAY"          # CONTRACTS.md §3 v2.5: written once, when the travel-day email went out
IST_OFFSET_S = 19800


def travel_day_opens_at(journeys: list[dict]) -> int | None:
    """00:00 IST on the day of the group's first departure: the live map opens then (the UI uses the same rule)."""
    departs = [int(j["depart"]) for j in journeys if j.get("status") not in DONE and j.get("depart")]
    if not departs:
        return None
    first = min(departs)
    return first - (first + IST_OFFSET_S) % 86400


def travel_day_reminder(gid: str, now: int) -> bool:
    """On the travel day, email everyone ONCE: who travels when, and a link to open the live trip in the app.
    The NOTICE item is written with a condition first, so overlapping runs never send twice. Never raises."""
    try:
        journeys = store.query(gid, "JOURNEY#")
        opens = travel_day_opens_at(journeys)
        if opens is None or now < opens:
            return False
        try:
            store.put(gid, TRAVEL_DAY_SK, {"sentAt": now}, condition="attribute_not_exists(PK)",
                      ttl_days=models.TTL_DAYS["ASSESS"])
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False                                       # already sent
            raise
        meta = store.get(gid, models.SK.META) or {}
        names = {m["memberId"]: m.get("name") or m["memberId"] for m in store.query(gid, "MEMBER#")}
        lines = [f"- {names.get(j['memberId'], j['memberId'])}: {j.get('mode', 'journey')} from {j.get('origin')}, "
                 f"leaves {_ist(int(j['depart']))}" for j in sorted(journeys, key=lambda j: j.get("depart", 0))
                 if j.get("status") not in DONE]
        link = f"{meta.get('frontendUrl', '').rstrip('/')}/g/{gid}/trip" if meta.get("frontendUrl") else ""
        text = ("Today's the day! Your Goa trip starts now.\n\n" + "\n".join(lines) +
                "\n\nOpen the app to see everyone on the live map, check in as you travel and share moments. "
                "Turn on location sharing so we can warn you early if fog slows a train down."
                + (f"\n\n{link}" if link else "") + "\n\nSafe travels! - Converge")
        try:
            _publish(f"Travel day: {meta.get('name') or 'your Goa trip'} starts today", text, gid,
                     models.AUDIENCE_GROUP)
        except Exception:                                          # noqa: BLE001 - not sent: let the next run retry
            store.table().delete_item(Key={"PK": store.pk(gid), "SK": TRAVEL_DAY_SK})
            raise
        return True
    except Exception as exc:                                       # noqa: BLE001 - a reminder must not stop the monitor
        print(json.dumps({"msg": "travel day reminder failed", "groupId": gid, "error": repr(exc)[:200]}))
        return False


def _ist(epoch: int) -> str:
    from datetime import datetime, timedelta, timezone
    return datetime.fromtimestamp(epoch, timezone(timedelta(hours=5, minutes=30))).strftime("%a %d %b, %H:%M IST")


def _save_estimator(gid: str, member: str, st: dict, old_status: str | None, new_status: str | None) -> None:
    key = {"PK": store.pk(gid), "SK": models.SK.journey(member)}
    est = store.to_ddb({k: round(v, 3) if isinstance(v, float) else v for k, v in st.items()})
    if new_status:
        try:   # change status only if the API hasn't changed it meanwhile (e.g. to ARRIVED)
            store.table().update_item(Key=key, UpdateExpression="SET estimator = :e, #s = :new",
                                      ConditionExpression="#s = :old", ExpressionAttributeNames={"#s": "status"},
                                      ExpressionAttributeValues={":e": est, ":new": new_status, ":old": old_status})
            return
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    store.table().update_item(Key=key, UpdateExpression="SET estimator = :e", ExpressionAttributeValues={":e": est})


# ------------------------------------------------------------------ assess_risk
MIN_SD_S = 60                  # never divide by a zero sd


def p_miss(eta: float, sd_s: float, target: float) -> float:
    """P(arrive after target) for arrival ~ Normal(eta, sd)."""
    z = (target - eta) / max(sd_s, MIN_SD_S)
    return round(1 - 0.5 * (1 + math.erf(z / math.sqrt(2))), 3)


def drift_forecast(st: dict, journey: dict, now: int) -> dict:
    """No hubs for this route (flights, buses, unmapped trains): keep the estimator's uniform fog drift running until
    the predicted arrival (one Kalman predict step, no measurement). Before departure the lognormal prior already
    covers the whole trip, so nothing is added. Same keys as engine.forecast_arrival."""
    if now >= journey["depart"]:
        end = journey["scheduledArrive"] + max(st["delayMean"], 0)
        if end > st["t"]:
            st = engine.kalman_update(st, int(end), None, journey.get("fogLevel", 0.5))
    delay = max(st["delayMean"], 0.0)
    return {"forecastDelayMin": round(delay / 60), "forecastSdMin": round(math.sqrt(max(st["delayVar"], 0)) / 60),
            "etaEpoch": int(journey["scheduledArrive"] + delay), "nextHub": None, "fogAhead": []}


# Fog delays a flight on the ground (low-visibility take-off rules, slot holds), not per hour in the air. ASSUMPTION
# shaped on Delhi winter fog days (CAT III operations): (min fog, extra min, sd min) at the departure airport.
FLIGHT_FOG_DELAY = ((0.8, 90, 60), (0.4, 25, 20), (0.0, 0, 5))
FLIGHT_AIRBORNE_AFTER_S = 30 * 60      # once airborne, departure fog no longer matters


def flight_forecast(st: dict, journey: dict, hubs: list[dict], fog_at, now: int) -> dict:
    delay = max(st["delayMean"], 0.0)
    var = max(st["delayVar"], 0.0)
    fog_ahead = []
    if hubs and now < journey["depart"] + FLIGHT_AIRBORNE_AFTER_S:
        airport = hubs[0]
        at = int(journey["depart"] + delay)                        # when it will actually try to take off
        fog, source = fog_at(airport["code"], at)
        fog = min(max(fog, 0.0), 1.0)
        extra, sd = next((e, d) for m, e, d in FLIGHT_FOG_DELAY if fog >= m)
        delay += extra * 60
        var += (sd * 60) ** 2
        fog_ahead.append({"hub": airport["code"], "at": at, "fog": round(fog, 2), "source": source,
                          "name": airport["name"], "lat": airport["lat"], "lon": airport["lon"]})
    return {"forecastDelayMin": round(delay / 60), "forecastSdMin": round(math.sqrt(var) / 60),
            "etaEpoch": int(journey["scheduledArrive"] + delay),
            "nextHub": fog_ahead[0]["hub"] if fog_ahead else None, "fogAhead": fog_ahead}


def forecast_journey(journey: dict, st: dict, hubs_doc: dict | None, now: int) -> dict:
    """Segment forecast with time-of-passage fog where the route has hubs, else the drift fallback.
    Any failure in the fog/forecast path also falls back (the monitor must never stop on a forecast bug)."""
    hubs = fog_mod.journey_hubs(journey, hubs_doc, fog_mode())
    if hubs:
        try:
            fog_at = fog_mod.make_fog_at(fog_mode(), hubs, now, baseline=(hubs_doc or {}).get("fogNightBaseline"))
            if journey.get("mode") == "flight":
                return flight_forecast(st, journey, hubs, fog_at, now)
            fc = engine.forecast_arrival(st, journey, hubs, fog_at, max(now, journey["depart"]),
                                         hubs_doc["fogDelayTable"])
            by_code = {h["code"]: h for h in hubs}
            for fp in fc.get("fogAhead") or []:           # name + position so the UI can draw the real route
                h = by_code.get(fp["hub"])
                if h:
                    fp.update({"name": h["name"].removesuffix(" Jn"), "lat": h["lat"], "lon": h["lon"]})
            return fc
        except Exception as exc:                                   # noqa: BLE001
            print(json.dumps({"msg": "forecast_arrival failed, drift fallback", "member": journey["memberId"],
                              "error": repr(exc)[:200]}))
    return drift_forecast(st, journey, now)


def assess_risk(event, _ctx):
    """B2/B4 (v1.1): forecast each travelling member's arrival at Goa and P(miss the meetup target).

    arrived -> pMiss 0; cancelled -> pMiss 1 (no eta); otherwise forecast (delay so far + fog ahead) -> etaEpoch,
    pMiss = P(Normal(eta, sd) > META.meetupTargetEpoch). Writes ASSESS#<now> (TTL 7 d, CONTRACTS.md §2 + §7.4).
    minutesUntilFallbackCloses = minutes until the worst member's stored backup departs (null if none / gone).
    """
    gid, now = event["groupId"], int(store.now())
    group = store.get(gid, models.SK.META) or {}
    target = group["meetupTargetEpoch"]
    try:
        hubs_doc = fog_mod.load_hubs()
    except Exception:                                              # noqa: BLE001 - no hubs.json -> drift for all
        hubs_doc = None
    journeys = {j["memberId"]: j for j in store.query(gid, "JOURNEY#")}
    per = {}
    for m, e in event["estimates"].items():
        if e["arrived"]:
            per[m] = {"pMiss": 0.0}
            continue
        if e["cancelled"] or m not in journeys:
            per[m] = {"pMiss": 1.0}
            continue
        j = journeys[m]
        st = j.get("estimator") or {"delayMean": e["delayMin"] * 60, "delayVar": (e["sdMin"] * 60) ** 2, "t": now}
        fc = forecast_journey(j, st, hubs_doc, now)
        per[m] = {"pMiss": p_miss(fc["etaEpoch"], fc["forecastSdMin"] * 60, target), "etaEpoch": fc["etaEpoch"],
                  **{k: fc[k] for k in ("forecastDelayMin", "forecastSdMin", "nextHub", "fogAhead")}}

    travelling = {m: v for m, v in per.items() if not event["estimates"][m]["arrived"]}
    worst = max(travelling, key=lambda m: travelling[m]["pMiss"]) if travelling else None
    backup = ((store.get(gid, models.SK.LOCKED_PLAN) or {}).get("backups") or {}).get(worst) if worst else None
    closes = None
    if backup and backup["depart"] > now:
        closes = round((backup["depart"] - now) / 60)

    assessment_id = str(now)
    store.put(gid, models.SK.assess(now), {"assessmentId": assessment_id, "worst": worst, "perMember": per,
                                           "estimates": event["estimates"]},
              ttl_days=models.TTL_DAYS["ASSESS"])
    auto_moments.post_auto_moments(gid, event["estimates"], per, journeys, hubs_doc, now)   # never raises
    estimates = event["estimates"].values()
    return {**event, "assessmentId": assessment_id, "worstMember": worst,
            "pMissWorst": per[worst]["pMiss"] if worst else 0.0,
            "allArrived": bool(event["estimates"]) and all(e["arrived"] for e in estimates),
            "minutesUntilFallbackCloses": closes}


# ------------------------------------------------------------------ alert_policy
HEADS_UP_COOLDOWN_S = 45 * 60     # don't repeat the same heads-up email within 45 min
ACT_COOLDOWN_S = 45 * 60          # after a proposal was rejected / expired, don't propose again straight away
LEVEL_ORDER = {"WATCH": 0, "HEADS_UP": 1, "ACT": 2}


def _latest_proposal(gid: str, member: str | None) -> dict | None:
    if not member:
        return None
    mine = [p for p in store.query(gid, "PROPOSAL#") if p.get("member") == member]
    return max(mine, key=lambda p: p.get("createdAt", 0)) if mine else None


def alert_policy(event, _ctx):
    """B4: tiered level with hysteresis (engine.alert_level), then de-duplication before anything is sent.

    The STORED level (ALERT.level) is the true level, so hysteresis and /live see it. The RETURNED `level` is what the
    state machine acts on, and is downgraded to WATCH (= send nothing) when:
      - HEADS_UP again within 45 min of the last one (cooldown);
      - ACT while a proposal for the worst member is still PENDING (`pendingExists: true`: one question at a time);
      - ACT within 45 min of that member's last proposal being REJECTED or EXPIRED (don't nag right after a "no").
      - the level went DOWN (e.g. ACT -> HEADS_UP as fog clears): good news must not go out as a warning;
        falling back to WATCH after a warning was sent returns `improved: true` (the state machine's all-clear).
    ALERT.sentAt changes only when something is actually sent.
    """
    gid, now = event["groupId"], int(store.now())
    prev = store.get(gid, models.SK.ALERT) or {"level": "WATCH", "sentAt": 0}
    level = engine.alert_level(event.get("pMissWorst", 0.0), event.get("minutesUntilFallbackCloses"), prev["level"])
    routed, pending = level, False
    stepped_down = LEVEL_ORDER[level] < LEVEL_ORDER[prev["level"]]
    improved = stepped_down and level == "WATCH" and prev.get("sentAt", 0) > 0     # all clear after a warning
    if stepped_down:
        routed = "WATCH"            # ACT -> HEADS_UP is good news: never send it with the warning template
    elif level == "HEADS_UP" and prev["level"] == "HEADS_UP" and now - prev.get("sentAt", 0) < HEADS_UP_COOLDOWN_S:
        routed = "WATCH"
    elif level == "ACT":
        last = _latest_proposal(gid, event.get("worstMember"))
        if last and last.get("status") == "PENDING":
            routed, pending = "WATCH", True
        elif last and last.get("status") in ("REJECTED", "EXPIRED") and now - last.get("createdAt", 0) < ACT_COOLDOWN_S:
            routed = "WATCH"
    sent_at = now if routed != "WATCH" else prev.get("sentAt", 0)
    store.put(gid, models.SK.ALERT, {"level": level, "sentAt": sent_at})
    return {**event, "level": routed, "pendingExists": pending, "improved": improved,
            "confirmTimeoutSeconds": int(os.environ.get("CONFIRM_TIMEOUT_SECONDS", "1800"))}


# ------------------------------------------------------------------ replan: propose
PROPOSE_MARGIN = 0.05        # an alternative must beat "stay" by this much score, else we only alert ...
MIN_ON_TIME_GAIN = 0.30      # ... unless it raises the chance of making the meetup by this much (the traveller decides
                             # whether that is worth the money; live E2E: a 23% -> 99% flight lost on cost by 0.007)
MAX_ALTERNATIVES = 2
MIN_BACKUP_LEAD_S = 30 * 60  # a stored Plan B must still depart >= 30 min from now


def _name(member: dict | None, member_id: str) -> str:
    return (member or {}).get("name") or member_id


def pick_alternatives(alts: list[dict]) -> list[dict]:
    """Top 2 alternatives worth proposing (alts are sorted best first, by score): an alternative qualifies when it
    beats `stay` by PROPOSE_MARGIN, or raises the on-time chance by MIN_ON_TIME_GAIN (a costly flight that rescues
    the meetup is still worth showing; the traveller decides). Order stays by score.
    If the best two are both reroutes via the same hub (e.g. two Vadodara flights), #2 becomes the next candidate of a
    different kind or hub, so the traveller gets a real choice. Falls back to the same-hub one if nothing else qualifies."""
    stay = next((a for a in alts if a["kind"] == "stay"), None)
    bar = (stay["score"] - PROPOSE_MARGIN) if stay else float("inf")
    stay_on_time = stay.get("pOnTime") if stay else None
    good = [a for a in alts if a["kind"] != "stay" and (
        a["score"] < bar or (stay_on_time is not None and a.get("pOnTime") is not None
                             and a["pOnTime"] - stay_on_time >= MIN_ON_TIME_GAIN))]
    if len(good) < 2:
        return good
    first = good[0]
    same = lambda a: a["kind"] == first["kind"] == "reroute" and a.get("via") == first.get("via")  # noqa: E731
    second = next((a for a in good[1:] if not same(a)), good[1])
    return [first, second]


def _planb_alternative(backup: dict, journey: dict, target: int, now: int) -> dict | None:
    """Cancelled journey: the stored Plan B from the origin (v1 behaviour), as a v1.1 Alternative."""
    if backup["depart"] - now < MIN_BACKUP_LEAD_S or backup.get("seatsLeft", 1) <= 0:
        return None
    st = baseline_estimator(backup.get("risk") or DEFAULT_RISK, now)
    p_on_time = 1 - p_miss(backup["arrive"] + st["delayMean"], math.sqrt(st["delayVar"]), target)
    seg = {"mode": backup["mode"], "from": backup["origin"], "to": backup.get("destination", "GOA"),
           "depart": backup["depart"], "arrive": backup["arrive"], "price": backup["price"],
           "risk": backup.get("risk") or DEFAULT_RISK, "label": f"{backup['mode'].title()} {backup['optionId']}"}
    return {"kind": "planB", "via": None, "segments": [seg], "arriveEpoch": int(backup["arrive"]),
            "extraCost": int(backup["price"]), "pOnTime": round(p_on_time, 3),
            "needsConcession": backup.get("needsConcession"), "newTargetEpoch": None, "score": 0.0,
            "summary": f"Your journey was cancelled: take the {backup['mode']} departing "
                       f"{engine._hhmm(backup['depart'])}, reach Goa {engine._hhmm(backup['arrive'])}"}


def propose(event) -> dict:
    """ACT for the worst member -> PROPOSAL#<now> with 1-2 alternatives (CONTRACTS.md §7.3), or hasProposal false.

    Travelling: engine.reroute_options (stay / shiftMeetup / get off at a hub ahead and fly or take a taxi), ranked by
    score_alternative with the member's own weights. Cancelled: the stored Plan B, if it still departs in time.
    """
    gid, now = event["groupId"], int(store.now())
    a = store.get(gid, models.SK.assess(int(event["assessmentId"])))
    m = a["worst"]
    group = store.get(gid, models.SK.META)
    target = group["meetupTargetEpoch"]
    journey = store.get(gid, models.SK.journey(m))
    member = store.get(gid, models.SK.member(m)) or {"budget": 0, "hard": {}, "relaxable": []}
    est = a["estimates"].get(m, {})
    per = a["perMember"].get(m, {})

    if est.get("cancelled") or "etaEpoch" not in per:
        backup = ((store.get(gid, models.SK.LOCKED_PLAN) or {}).get("backups") or {}).get(m)
        alt = _planb_alternative(backup, journey, target, now) if backup else None
        alternatives = [alt] if alt else []
    else:
        try:
            hubs_doc = fog_mod.load_hubs()
        except Exception:                                          # noqa: BLE001
            hubs_doc = {}
        hubs = fog_mod.journey_hubs(journey, hubs_doc, fog_mode())
        locked = store.get(gid, models.SK.LOCKED_PLAN)
        j = {**journey, "risk": _journey_risk(journey, locked)}   # local copy: reroute_options reads the train's risk
        forecast = {k: per[k] for k in ("etaEpoch", "forecastDelayMin", "forecastSdMin", "fogAhead") if k in per}
        forecast.setdefault("fogAhead", [])
        forecast.setdefault("forecastSdMin", est.get("sdMin", 30))
        # real flights from the member's city and the airports along the route first (dataset fallback)
        starts = {journey["origin"]} | {h["airport"] for h in hubs if h.get("airport")}
        options = providers.options(starts, now + 1, now + 2 * 86400, by="depart") + \
            [providers.label(o) for o in store.load_options() if o["depart"] > now and o["origin"] not in starts]
        alts = engine.reroute_options(j, forecast, hubs, options, member, target, now,
                                      hubs_doc.get("taxi") or {}, hubs_doc.get("fogDelayTable") or [])
        alternatives = pick_alternatives(alts)

    if not alternatives:
        return {"proposalId": None, "hasProposal": False}
    pid = str(now)
    first = alternatives[0]
    store.put(gid, models.SK.proposal(now), {
        "proposalId": pid, "type": first["kind"], "member": m, "option": None,
        "newTargetEpoch": first.get("newTargetEpoch") if first["kind"] == "shiftMeetup" else None,
        "status": "PENDING", "confirmId": None, "message": None, "createdAt": now,
        "alternatives": alternatives, "chosenIndex": None}, ttl_days=models.TTL_DAYS["PROPOSAL"])
    return {"proposalId": pid, "hasProposal": True}


# ------------------------------------------------------------------ replan: request_confirmation
def _fmt_money(inr: int) -> str:
    return f"₹{int(inr):,}"


def fallback_message(proposal: dict, name: str) -> dict:
    """Template texts (no LLM) from the proposal's own numbers. Used when compose_alert returned nothing usable."""
    lines = []
    for i, alt in enumerate(proposal.get("alternatives") or []):
        extra = f", extra {_fmt_money(alt['extraCost'])}" if alt.get("extraCost") else ""
        ok = " (needs your OK: " + alt["needsConcession"] + ")" if alt.get("needsConcession") else ""
        lines.append(f"Option {i + 1}: {alt['summary']} — {round(alt['pOnTime'] * 100)}% on time{extra}{ok}")
    opts = "\n".join(lines)
    return {"subject": f"Converge: {name}'s journey is at risk",
            "text": f"{name}'s journey is running late and may miss the meetup. Options offered to {name}:\n{opts}\n"
                    f"Everyone else stays as planned.",
            "travellerSubject": "Converge: your journey is at risk — choose an option",
            "travellerText": f"Your journey is running late and you may miss the meetup.\n{opts}\n"
                             f"Pick one with the links below, or reject to stay as you are."}


def confirm_links(base: str, gid: str, cid: str, n_alternatives: int) -> list[tuple[str, str]]:
    """[(label, url)]: one Accept link per alternative (i=<index>), then Reject."""
    url = f"{base.rstrip('/')}/confirm?g={gid}&c={cid}"
    links = [(f"Accept option {i + 1}", f"{url}&a=yes&i={i}") for i in range(n_alternatives)]
    return links + [("Reject (stay as planned)", f"{url}&a=no")]


def _publish(subject: str, text: str, gid: str, audience: str) -> None:
    boto3.client("sns").publish(TopicArn=os.environ.get("ALERTS_TOPIC_ARN", ""), Subject=subject[:99], Message=text,
                MessageAttributes={"groupId": {"DataType": "String", "StringValue": gid},
                                   "audience": {"DataType": "String", "StringValue": audience}})


def request_confirmation(event) -> dict:
    """Store the Step Functions task token under a short id (CONFIRM#<12 hex>, TTL 2 d), save the message on the
    proposal and email twice (CONTRACTS.md §7.5): group text (audience=group, no links: the traveller decides) and
    traveller text with Accept-per-alternative and Reject links (audience=<memberId>)."""
    gid, pid = event["groupId"], event["proposalId"]
    proposal = store.get(gid, models.SK.proposal(int(pid)))
    m = proposal["member"]
    name = _name(store.get(gid, models.SK.member(m)), m)
    fallback = fallback_message(proposal, name)
    given = event.get("message") or {}
    msg = {k: (given.get(k) or fallback[k]) for k in fallback}

    cid = uuid.uuid4().hex[:12]
    store.put(gid, models.SK.confirm(cid), {"taskToken": event["taskToken"], "proposalId": pid},
              ttl_days=models.TTL_DAYS["CONFIRM"])
    store.table().update_item(Key={"PK": store.pk(gid), "SK": models.SK.proposal(int(pid))},
                              UpdateExpression="SET confirmId = :c, message = :m",
                              ExpressionAttributeValues={":c": cid, ":m": msg})
    base = (store.get(gid, models.SK.META) or {}).get("apiBaseUrl", "")
    links = "\n".join(f"{label}: {url}" for label, url in
                      confirm_links(base, gid, cid, len(proposal.get("alternatives") or [1])))
    _publish(msg["subject"], msg["text"], gid, models.AUDIENCE_GROUP)
    _publish(msg["travellerSubject"], f"{msg['travellerText']}\n\n{links}", gid, m)
    return {"sent": True, "confirmId": cid}


# ------------------------------------------------------------------ replan: apply
def _reroute_journey(journey: dict, alt: dict, now: int) -> dict:
    """Journey fields after a reroute: the LAST segment (flight / taxi to Goa) becomes the journey to monitor.
    The flight is matched back to its Option for optionId / risk / arrivalPoint; a taxi gets the hubs.json taxi risk."""
    last = alt["segments"][-1]
    opt = next((o for o in store.load_options() if o["origin"] == last["from"] and o["mode"] == last["mode"]
                and o["depart"] == last["depart"]), None)
    risk = (opt or {}).get("risk") or last.get("risk") or DEFAULT_RISK
    return {**_data(journey),
            "optionId": opt["optionId"] if opt else f"{last['mode']}:{alt.get('via') or last['from']}:{last['depart']}",
            "bookedOptionId": None, "origin": last["from"], "mode": last["mode"], "depart": int(last["depart"]),
            "scheduledArrive": int(alt["arriveEpoch"]),
            "arrivalPoint": (opt or {}).get("arrivalPoint") or journey.get("arrivalPoint"),
            "status": "REPLANNED", "fogLevel": risk.get("fogExposure", 0.0),
            # fresh estimate from now: the old train's signals must not be folded into the new leg
            "estimator": baseline_estimator(risk, now)}


def apply(event) -> dict:
    """Apply an ACCEPTED proposal (the API set status and chosenIndex). Idempotent: re-applying changes nothing.
    reroute/planB -> JOURNEY (REPLANNED); shiftMeetup -> META.meetupTargetEpoch; stay -> nothing.
    Old v1 planB proposals (with `option`, no `alternatives`) are still applied."""
    gid, pid, now = event["groupId"], event["proposalId"], int(store.now())
    p = store.get(gid, models.SK.proposal(int(pid)))
    if not p or p.get("status") != "ACCEPTED":
        return {"applied": False, "reason": f"proposal status {p.get('status') if p else 'missing'}"}
    m = p["member"]
    alts = p.get("alternatives") or []
    if alts:
        alt = alts[int(p.get("chosenIndex") or 0)]
    elif p.get("type") == "shiftMeetup":
        alt = {"kind": "shiftMeetup", "newTargetEpoch": p["newTargetEpoch"]}
    else:                                                          # v1 planB with option
        o = p["option"]
        alt = {"kind": "planB", "arriveEpoch": o["arrive"], "segments": [
            {"mode": o["mode"], "from": o["origin"], "to": o.get("destination", "GOA"), "depart": o["depart"],
             "arrive": o["arrive"], "price": o["price"], "risk": o.get("risk") or DEFAULT_RISK, "label": ""}]}

    kind = alt["kind"]
    if kind == "shiftMeetup":
        store.table().update_item(Key={"PK": store.pk(gid), "SK": models.SK.META},
                                  UpdateExpression="SET meetupTargetEpoch = :t",
                                  ExpressionAttributeValues={":t": int(alt["newTargetEpoch"])})
    elif kind in ("reroute", "planB"):
        j = store.get(gid, models.SK.journey(m))
        if j.get("status") == "REPLANNED" and j.get("scheduledArrive") == int(alt["arriveEpoch"]):
            return {"applied": True, "kind": kind, "alreadyApplied": True}
        store.put(gid, models.SK.journey(m), _reroute_journey(j, alt, now))
    if kind != "stay":
        refresh_after_apply(gid)
    return {"applied": True, "kind": kind}


def refresh_after_apply(gid: str) -> None:
    """Re-run Estimate -> AssessRisk and store the new alert level right after a change is applied, so /live (cards,
    map, banner) shows the NEW journey at once, not the old train's forecast until the next 15-min run.
    Nothing is sent from here; the next scheduled run decides alerts as usual. Best effort: never fails the apply."""
    try:
        ev = assess_risk(estimate({"groupId": gid}, None), None)
        prev = store.get(gid, models.SK.ALERT) or {"level": "WATCH", "sentAt": 0}
        level = engine.alert_level(ev["pMissWorst"], ev.get("minutesUntilFallbackCloses"), prev["level"])
        store.put(gid, models.SK.ALERT, {"level": level, "sentAt": prev.get("sentAt", 0)})
    except Exception as exc:                                       # noqa: BLE001
        print(json.dumps({"msg": "refresh after apply failed", "groupId": gid, "error": repr(exc)[:200]}))


def replan(event, _ctx):
    """ReplannerFunction entry: action = propose | request_confirmation | apply."""
    action = event.get("action")
    if action == "propose":
        return propose(event)
    if action == "request_confirmation":
        return request_confirmation(event)
    if action == "apply":
        return apply(event)
    raise ValueError(f"unknown replan action {action!r}")
