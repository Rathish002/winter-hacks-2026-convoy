"""Lambda entry points for the core engine. Each handler receives the Step Functions state,
does one job, and returns the state with its results added (large artifacts go to DynamoDB,
only ids travel through Step Functions to stay under the 256 KB payload limit)."""
import json
import math
import os
import urllib.request
import uuid

import boto3
from botocore.exceptions import ClientError

import engine
from converge_common import store

sns = boto3.client("sns")
TOPIC = os.environ.get("ALERTS_TOPIC_ARN", "")
CITY_COORDS = {"DEL": (28.61, 77.21), "CCU": (22.57, 88.36), "BOM": (19.08, 72.88),
               "BLR": (12.97, 77.59), "HYD": (17.39, 78.49), "MAA": (13.08, 80.27)}


# ------------------------------------------------------------------ planning
def load_options(event, _ctx):
    gid = event["groupId"]
    group = store.get(gid, "META")
    mem = store.members(gid)
    lo, hi = group["arriveFromEpoch"], group["arriveToEpoch"]
    opts = [o for o in store.load_options() if lo <= o["arrive"] <= hi and o.get("seatsLeft", 1) > 0]
    by_person = {p: engine.feasible_options(m, opts) for p, m in mem.items()}
    run_id = event.get("runId") or uuid.uuid4().hex[:10]
    store.put(gid, f"RUN#{run_id}#OPTIONS", {"options": opts}, ttl_days=14)
    return {**event, "runId": run_id, "memberCount": len(mem),
            "noOptions": [p for p, o in by_person.items() if not o]}


def _fog_forecast(origin: str) -> float | None:
    """0..1 fog level from Open-Meteo hourly visibility (min over next 48 h). None if unavailable."""
    lat, lon = CITY_COORDS.get(origin, (None, None))
    if lat is None:
        return None
    url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
           f"&hourly=visibility&forecast_days=2&timezone=Asia%2FKolkata")
    try:
        with urllib.request.urlopen(url, timeout=4) as r:
            vis = [v for v in json.load(r)["hourly"]["visibility"] if v is not None]
        worst = min(vis) if vis else 10000
        return max(0.0, min(1.0, (2000 - worst) / 1800))  # <200 m -> 1.0, >2 km -> 0
    except Exception:
        return None


def weather_risk(event, _ctx):
    """B1: scale each option's delay distribution by the live fog forecast at its origin.
    Edge case: if the API fails, keep the historical baseline and flag lower confidence."""
    gid, run = event["groupId"], event["runId"]
    opts = store.get(gid, f"RUN#{run}#OPTIONS")["options"]
    fog = {c: _fog_forecast(c) for c in {o["origin"] for o in opts}}
    for o in opts:
        f = fog.get(o["origin"])
        if f is not None:
            r = o["risk"]
            r["mu"] = round(r["mu"] + 0.8 * f * r.get("fogExposure", 0), 3)
            r["pCancel"] = round(min(r["pCancel"] * (1 + 2 * f), 0.5), 4)
    store.put(gid, f"RUN#{run}#OPTIONS", {"options": opts}, ttl_days=14)
    return {**event, "fogForecast": fog, "weatherConfidence": "live" if all(v is not None for v in fog.values()) else "baseline"}


def optimize(event, _ctx):
    gid, run = event["groupId"], event["runId"]
    mem = store.members(gid)
    opts = store.get(gid, f"RUN#{run}#OPTIONS")["options"]
    res = engine.solve(mem, opts)
    plan_set = f"{run}"
    store.put(gid, f"PLANSET#{plan_set}", {"plans": res["plans"], "blocked": res["blocked"], "feasible": res["feasible"]}, ttl_days=30)
    return {**event, "planSetId": plan_set, "feasible": res["feasible"], "blocked": res["blocked"]}


def negotiate(event, _ctx):
    gid, run = event["groupId"], event["runId"]
    mem = store.members(gid)
    opts = store.get(gid, f"RUN#{run}#OPTIONS")["options"]
    neg = engine.negotiate(mem, opts)
    ps = store.get(gid, f"PLANSET#{event['planSetId']}")
    ps["offers"] = neg["offers"]
    store.put(gid, f"PLANSET#{event['planSetId']}", ps, ttl_days=30)
    return {**event, "offerCount": len(neg["offers"])}


# ------------------------------------------------------------------ monitoring
def lock(event, _ctx):
    gid, owner = event["groupId"], event["owner"]
    if event["action"] == "acquire":
        try:
            # conditional write: succeeds only if no lock exists, it has expired, or we already own it
            store.TABLE.put_item(
                Item={"PK": store.pk(gid), "SK": "LOCK", "owner": owner, "expiresAt": store.now() + 600},
                ConditionExpression="attribute_not_exists(PK) OR expiresAt < :n OR #o = :o",
                ExpressionAttributeNames={"#o": "owner"},
                ExpressionAttributeValues={":n": store.now(), ":o": owner})
            return {"acquired": True}
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return {"acquired": False}
            raise
    try:
        store.TABLE.delete_item(Key={"PK": store.pk(gid), "SK": "LOCK"},
                                ConditionExpression="#o = :o",
                                ExpressionAttributeNames={"#o": "owner"}, ExpressionAttributeValues={":o": owner})
    except ClientError:
        pass
    return {"released": True}


def estimate(event, _ctx):
    """B3: update every active journey's delay estimate from new signals (gps, check-in, official)."""
    gid = event["groupId"]
    out = {}
    for j in store.query(gid, "JOURNEY#"):
        st = j.get("estimator") or {"delayMean": 0, "delayVar": (10 * 60) ** 2, "t": store.now()}
        signals = [s for s in store.query(gid, f"SIGNAL#{j['memberId']}#") if s["ts"] > st["t"]]
        fog = j.get("fogLevel", 0.5)
        if not signals:
            st = engine.kalman_update(st, store.now(), None, fog)
        for s in sorted(signals, key=lambda x: x["ts"]):
            if s.get("type") == "cancelled":
                st = {**st, "cancelled": True}
                continue
            if s.get("delaySec") is None:     # e.g. GPS ping off-route or a 'stuck' check-in with no delay value
                st = engine.kalman_update(st, s["ts"], None, max(fog, 0.8 if s.get("status") == "stuck" else fog))
                continue
            st = engine.kalman_update(st, s["ts"], {"source": s["source"], "delay": s["delaySec"]}, fog)
        j["estimator"] = st
        store.put(gid, f"JOURNEY#{j['memberId']}", {k: v for k, v in j.items() if k not in ("PK", "SK")})
        out[j["memberId"]] = {"delayMin": round(st["delayMean"] / 60), "sdMin": round(math.sqrt(st["delayVar"]) / 60),
                              "stalenessMin": round(st.get("stalenessMin", 0)), "cancelled": st.get("cancelled", False),
                              "arrived": j.get("status") == "ARRIVED"}
    return {**event, "estimates": out}


def assess_risk(event, _ctx):
    """B2/B4: P(member misses the meetup target) from a normal approx of the estimate; urgency from fallbacks."""
    gid = event["groupId"]
    group = store.get(gid, "META")
    target = group.get("meetupTargetEpoch")
    per = {}
    for m, e in event["estimates"].items():
        if e["arrived"]:
            per[m] = {"pMiss": 0.0}
            continue
        if e["cancelled"]:
            per[m] = {"pMiss": 1.0}
            continue
        j = store.get(gid, f"JOURNEY#{m}")
        eta = j["scheduledArrive"] + e["delayMin"] * 60
        sd = max(e["sdMin"] * 60, 60)
        z = (target - eta) / sd
        per[m] = {"pMiss": round(1 - 0.5 * (1 + math.erf(z / math.sqrt(2))), 3), "etaEpoch": int(eta)}
    worst = max(per.items(), key=lambda kv: kv[1]["pMiss"]) if per else (None, {"pMiss": 0})
    assessment_id = f"{store.now()}"
    store.put(gid, f"ASSESS#{assessment_id}", {"perMember": per, "worst": worst[0], "estimates": event["estimates"]}, ttl_days=7)
    return {**event, "assessmentId": assessment_id, "pMissWorst": worst[1]["pMiss"], "worstMember": worst[0],
            "allArrived": all(e["arrived"] for e in event["estimates"].values()) if event["estimates"] else False,
            "minutesUntilFallbackCloses": group.get("fallbackClosesInMin")}


def alert_policy(event, _ctx):
    gid = event["groupId"]
    prev = store.get(gid, "ALERT") or {"level": "WATCH", "sentAt": 0}
    level = engine.alert_level(event["pMissWorst"], event.get("minutesUntilFallbackCloses"), prev["level"])
    # cooldown: do not repeat the same HEADS_UP within 45 minutes
    if level == "HEADS_UP" and prev["level"] == "HEADS_UP" and store.now() - prev["sentAt"] < 45 * 60:
        level = "WATCH"
        store.put(gid, "ALERT", {**prev})
    else:
        store.put(gid, "ALERT", {"level": level, "sentAt": store.now() if level != "WATCH" else prev["sentAt"]})
    return {**event, "level": level, "confirmTimeoutSeconds": int(os.environ.get("CONFIRM_TIMEOUT_SECONDS", "1800"))}


def replan(event, _ctx):
    gid = event["groupId"]
    action = event["action"]
    if action == "propose":
        a = store.get(gid, f"ASSESS#{event['assessmentId']}")
        m = a["worst"]
        plan = store.get(gid, "LOCKED_PLAN") or {}
        backup = (plan.get("backups") or {}).get(m)
        proposal = None
        if backup:                                    # B6: precomputed Plan B first
            proposal = {"type": "planB", "member": m, "option": backup}
        else:                                         # B5: re-optimize only changeable legs
            proposal = {"type": "shiftMeetup", "member": m,
                        "newTargetEpoch": a["perMember"][m].get("etaEpoch", 0) + 30 * 60}
        pid = f"{store.now()}"
        store.put(gid, f"PROPOSAL#{pid}", proposal, ttl_days=7)
        return {"proposalId": pid, "hasProposal": proposal is not None}
    if action == "request_confirmation":
        cid = uuid.uuid4().hex[:12]
        store.put(gid, f"CONFIRM#{cid}", {"taskToken": event["taskToken"], "proposalId": event["proposalId"]}, ttl_days=2)
        group = store.get(gid, "META")
        link = f"{group.get('apiBaseUrl', '')}/confirm?g={gid}&c={cid}"
        msg = event.get("message") or {"subject": "Converge: plan change needed", "text": "A journey is delayed."}
        sns.publish(TopicArn=TOPIC, Subject=msg["subject"][:99],
                    Message=f"{msg['text']}\n\nAccept: {link}&a=yes\nReject: {link}&a=no",
                    MessageAttributes={"groupId": {"DataType": "String", "StringValue": gid}})
        return {"sent": True}
    if action == "apply":
        p = store.get(gid, f"PROPOSAL#{event['proposalId']}")
        if p["type"] == "shiftMeetup":
            g = store.get(gid, "META")
            g["meetupTargetEpoch"] = p["newTargetEpoch"]
            store.put(gid, "META", {k: v for k, v in g.items() if k not in ("PK", "SK")})
        else:
            j = store.get(gid, f"JOURNEY#{p['member']}")
            j.update({"optionId": p["option"]["optionId"], "scheduledArrive": p["option"]["arrive"],
                      "estimator": None, "status": "REPLANNED"})
            store.put(gid, f"JOURNEY#{p['member']}", {k: v for k, v in j.items() if k not in ("PK", "SK")})
        return {"applied": True}
    raise ValueError(f"unknown action {action}")
