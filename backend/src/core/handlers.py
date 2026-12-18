"""Lambda entry module for the core functions. template.yaml points every core Lambda at `handlers.<name>`, so
this module re-exports the handlers that live elsewhere and the template never needs renames:
  planning (R2, planning_steps.py): load_options, weather_risk, optimize, negotiate
  travel   (R3, below until R3 moves them): lock, estimate, assess_risk, alert_policy, replan, prepare_travel
Each handler receives the Step Functions state, does one job, and returns the state with its results added (large
artifacts go to DynamoDB, only ids travel through Step Functions to stay under the 256 KB payload limit)."""
import math
import os
import uuid

import boto3
from botocore.exceptions import ClientError

import engine
from converge_common import store
from planning_steps import load_options, negotiate, optimize, weather_risk  # noqa: F401  (re-exported for template.yaml)

sns = boto3.client("sns")
TOPIC = os.environ.get("ALERTS_TOPIC_ARN", "")


def prepare_travel(event, _ctx):
    """Creates LOCKED_PLAN and JOURNEY#* when a plan is locked (CONTRACTS.md §5). Implemented in R3."""
    raise NotImplementedError("prepare_travel is implemented in module R3")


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
