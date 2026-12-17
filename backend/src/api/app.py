"""Converge REST API (one Lambda, small router). Routes are declared in template.yaml."""
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

ddb = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
sfn = boto3.client("stepfunctions")
sns = boto3.client("sns")
lam = boto3.client("lambda")
scheduler = boto3.client("scheduler")
s3 = boto3.client("s3")

TOPIC = os.environ["ALERTS_TOPIC_ARN"]
MAX_MEMBERS = 12
CITIES = {"DEL", "CCU", "BOM", "BLR", "HYD", "MAA"}


# ------------------------------------------------------------------ helpers
def resp(code, body):
    return {"statusCode": code, "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps(body, default=lambda d: float(d) if isinstance(d, Decimal) else str(d))}


def pk(g):
    return f"GROUP#{g}"


def get(g, sk):
    return ddb.get_item(Key={"PK": pk(g), "SK": sk}).get("Item")


def items(g, prefix):
    return ddb.query(KeyConditionExpression=Key("PK").eq(pk(g)) & Key("SK").begins_with(prefix))["Items"]


def dd(obj):
    return json.loads(json.dumps(obj), parse_float=Decimal)


def epoch(iso):
    return int(datetime.fromisoformat(iso).timestamp())


def authorised(event, group):
    token = (event.get("headers") or {}).get("X-Invite-Token") or (event.get("headers") or {}).get("x-invite-token")
    return group and token and secrets.compare_digest(token, group["inviteToken"])


def subscribe(email, g, role="member"):
    if not email:
        return
    sns.subscribe(TopicArn=TOPIC, Protocol="email", Endpoint=email, ReturnSubscriptionArn=True,
                  Attributes={"FilterPolicy": json.dumps({"groupId": [g]})})


# ------------------------------------------------------------------ handlers
def create_group(event, body):
    for f in ("name", "arriveFrom", "arriveTo", "organiserEmail"):
        if not body.get(f):
            return resp(400, {"error": f"missing {f}"})
    if epoch(body["arriveTo"]) <= epoch(body["arriveFrom"]):
        return resp(400, {"error": "arriveTo must be after arriveFrom"})
    g = uuid.uuid4().hex[:8]
    rc = event["requestContext"]
    meta = {
        "PK": pk(g), "SK": "META", "groupId": g, "name": body["name"][:80],
        "destination": body.get("destination", "GOA"), "event": body.get("event", ""),
        "arriveFromEpoch": epoch(body["arriveFrom"]), "arriveToEpoch": epoch(body["arriveTo"]),
        "meetupTargetEpoch": epoch(body.get("meetupTarget", body["arriveTo"])),
        "quorum": int(body.get("quorum", 0)), "deadlineEpoch": epoch(body["deadline"]) if body.get("deadline") else None,
        "organiserEmail": body["organiserEmail"], "inviteToken": secrets.token_urlsafe(16),
        "apiBaseUrl": f"https://{rc['domainName']}/{rc['stage']}", "status": "COLLECTING", "createdAt": int(time.time()),
    }
    ddb.put_item(Item=dd(meta))
    subscribe(body["organiserEmail"], g, "organiser")
    return resp(201, {"groupId": g, "inviteToken": meta["inviteToken"]})


def get_group(event, g):
    group = get(g, "META")
    if not authorised(event, group):
        return resp(403, {"error": "invalid invite token"})
    members = [{k: m.get(k) for k in ("memberId", "name", "origin", "status", "version")} for m in items(g, "MEMBER#")]
    safe = {k: v for k, v in group.items() if k not in ("inviteToken", "organiserEmail", "PK", "SK")}
    return resp(200, {"group": safe, "members": members})


def submit_member(event, g, body):
    group = get(g, "META")
    if not authorised(event, group):
        return resp(403, {"error": "invalid invite token"})
    if group["status"] in ("LOCKED", "TRAVELLING", "ARRIVED"):
        return resp(409, {"error": "plan already locked; ask the organiser to reopen"})
    existing = items(g, "MEMBER#")
    mid = (body.get("memberId") or body.get("name", "")).strip().lower().replace(" ", "-")[:30]
    if not mid:
        return resp(400, {"error": "name required"})
    if mid not in {m["memberId"] for m in existing} and len(existing) >= MAX_MEMBERS:
        return resp(400, {"error": f"group is limited to {MAX_MEMBERS} people"})
    if body.get("origin") not in CITIES:
        return resp(400, {"error": f"origin must be one of {sorted(CITIES)} in this demo"})
    budget = int(body.get("budget", 0))
    if budget <= 0:
        return resp(400, {"error": "budget must be positive"})

    # A1: free text -> structured constraints via the preference agent (falls back to the form fields)
    captured = {"hard": {}, "soft": {}, "relaxable": [], "followUp": None}
    if body.get("freeText"):
        r = lam.invoke(FunctionName=os.environ["AGENT_FUNCTION_NAME"],
                       Payload=json.dumps({"mode": "capture", "groupId": g, "text": body["freeText"][:1500], "form": body}))
        captured = json.loads(r["Payload"].read())
    hard = {"modes": body.get("modes") or ["flight", "train", "bus"], "noOvernight": bool(body.get("noOvernight", False)),
            **(captured.get("hard") or {})}
    member = {
        "PK": pk(g), "SK": f"MEMBER#{mid}", "memberId": mid, "name": body.get("name", mid)[:40],
        "email": body.get("email"), "origin": body["origin"], "budget": budget, "hard": hard,
        "soft": captured.get("soft") or {"weights": body.get("weights") or {"cost": 40, "time": 30, "comfort": 30}},
        "relaxable": captured.get("relaxable") or body.get("relaxable") or [],
        "status": "NEEDS_INFO" if captured.get("followUp") else "SUBMITTED",
        "version": int(time.time()),
    }
    ddb.put_item(Item=dd(member))
    subscribe(body.get("email"), g)
    if group["status"] == "PLANS_READY":   # edge case: edits after plans exist invalidate them
        ddb.update_item(Key={"PK": pk(g), "SK": "META"}, UpdateExpression="SET #s = :s",
                        ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":s": "STALE_PLANS"})
    return resp(200, {"memberId": mid, "status": member["status"], "followUp": captured.get("followUp"),
                      "understood": {"hard": hard, "soft": member["soft"], "relaxable": member["relaxable"]}})


def start_planning(event, g):
    group = get(g, "META")
    if not authorised(event, group):
        return resp(403, {"error": "invalid invite token"})
    if group["status"] == "PLANNING":
        return resp(409, {"error": "planning already running"})
    members = items(g, "MEMBER#")
    submitted = [m for m in members if m["status"] == "SUBMITTED"]
    quorum = int(group.get("quorum") or len(members))
    deadline_passed = group.get("deadlineEpoch") and time.time() > float(group["deadlineEpoch"])
    if len(submitted) < 2:
        return resp(400, {"error": "need at least 2 submitted members"})
    if len(submitted) < quorum and not deadline_passed:
        waiting = [m["memberId"] for m in members if m["status"] != "SUBMITTED"]
        return resp(400, {"error": "waiting for members", "waitingFor": waiting})
    run = f"{g}-{int(time.time())}"
    sfn.start_execution(stateMachineArn=os.environ["PLANNING_SM_ARN"], name=run,
                        input=json.dumps({"groupId": g, "runId": run}))
    return resp(202, {"runId": run})


def get_plans(event, g):
    group = get(g, "META")
    if not authorised(event, group):
        return resp(403, {"error": "invalid invite token"})
    ps = group.get("currentPlanSet")
    return resp(200, {"status": group["status"], "planSet": get(g, f"PLANSET#{ps}") if ps else None})


def vote(event, g, body):
    group = get(g, "META")
    if not authorised(event, group):
        return resp(403, {"error": "invalid invite token"})
    ps = group.get("currentPlanSet")
    if not ps or group["status"] != "PLANS_READY":
        return resp(409, {"error": "no plans open for voting"})
    mid, choice = body.get("memberId"), body.get("choice")   # choice: plan label or "offer:<i>" or "veto"
    if not get(g, f"MEMBER#{mid}"):
        return resp(404, {"error": "unknown member"})
    ddb.put_item(Item={"PK": pk(g), "SK": f"VOTE#{ps}#{mid}", "memberId": mid, "choice": choice, "at": int(time.time())})
    votes = items(g, f"VOTE#{ps}#")
    members = [m for m in items(g, "MEMBER#") if m["status"] == "SUBMITTED"]
    tally = {}
    for v in votes:
        tally[v["choice"]] = tally.get(v["choice"], 0) + 1
    vetoed = tally.get("veto", 0) > 0
    winner, count = max(((k, c) for k, c in tally.items() if k != "veto"), key=lambda kc: kc[1], default=(None, 0))
    consensus = winner and not vetoed and (count == len(members) or (len(votes) == len(members) and count > len(members) / 2))
    if consensus:
        lock_plan(g, group, ps, winner)
    return resp(200, {"tally": tally, "votes": len(votes), "of": len(members), "locked": bool(consensus), "winner": winner})


def lock_plan(g, group, ps, winner):
    """Consensus reached: freeze the plan (conditional write so two last votes can't double-lock),
    create journeys, precompute Plan B (B6) and start the monitoring schedule."""
    try:
        ddb.update_item(Key={"PK": pk(g), "SK": "META"}, UpdateExpression="SET #s = :l, lockedChoice = :w",
                        ConditionExpression="#s = :r", ExpressionAttributeNames={"#s": "status"},
                        ExpressionAttributeValues={":l": "LOCKED", ":r": "PLANS_READY", ":w": winner})
    except ClientError:
        return
    planset = get(g, f"PLANSET#{ps}")
    if winner.startswith("offer:"):
        plan = planset["offers"][int(winner.split(":")[1])]["plan"]
    else:
        plan = next(p for p in planset["plans"] if p["label"] == winner)
    options = json.loads(s3.get_object(Bucket=os.environ["DATA_BUCKET"], Key="data/options.json")["Body"].read())
    backups = {}
    for m, leg in plan["legs"].items():
        alts = [o for o in options if o["origin"] == leg["origin"] and o["optionId"] != leg["optionId"]
                and abs(o["arrive"] - float(leg["arrive"])) < 8 * 3600 and o["risk"]["mu"] < float(leg["risk"]["mu"])]
        if alts:
            backups[m] = min(alts, key=lambda o: (o["risk"]["mu"], o["price"]))
        ddb.put_item(Item=dd({"PK": pk(g), "SK": f"JOURNEY#{m}", "memberId": m, "optionId": leg["optionId"],
                              "scheduledArrive": leg["arrive"], "status": "PLANNED",
                              "fogLevel": leg["risk"].get("fogExposure", 0.3)}))
    ddb.put_item(Item=dd({"PK": pk(g), "SK": "LOCKED_PLAN", "plan": plan, "backups": backups}))
    ddb.update_item(Key={"PK": pk(g), "SK": "META"}, UpdateExpression="SET meetupTargetEpoch = :t",
                    ExpressionAttributeValues={":t": dd(plan["target"])})
    end = datetime.fromtimestamp(float(group["arriveToEpoch"])) + timedelta(days=1)
    try:
        scheduler.create_schedule(
            Name=f"converge-{g}", GroupName=os.environ["SCHEDULE_GROUP"],
            ScheduleExpression="rate(15 minutes)", EndDate=end, FlexibleTimeWindow={"Mode": "OFF"},
            Target={"Arn": os.environ["MONITOR_SM_ARN"], "RoleArn": os.environ["SCHEDULER_ROLE_ARN"],
                    "Input": json.dumps({"groupId": g})})
    except scheduler.exceptions.ConflictException:
        pass


def record_booking(event, g, m, body):
    group = get(g, "META")
    if not authorised(event, group):
        return resp(403, {"error": "invalid invite token"})
    j = get(g, f"JOURNEY#{m}")
    if not j:
        return resp(404, {"error": "no journey for member"})
    # edge case: they booked something different from the plan -> track what they actually booked
    j.update({"bookedOptionId": body.get("optionId", j["optionId"]), "scheduledArrive": dd(body.get("arriveEpoch", j["scheduledArrive"])),
              "status": "BOOKED"})
    ddb.put_item(Item=j)
    return resp(200, {"ok": True})


def add_signal(event, g, m, body):
    group = get(g, "META")
    if not authorised(event, group):
        return resp(403, {"error": "invalid invite token"})
    t = body.get("type")
    if t not in ("gps", "checkin", "official", "arrived", "cancelled"):
        return resp(400, {"error": "bad signal type"})
    ts = int(body.get("ts", time.time()))
    if ts > time.time() + 120:
        return resp(400, {"error": "timestamp in the future"})
    if t == "arrived":
        ddb.update_item(Key={"PK": pk(g), "SK": f"JOURNEY#{m}"}, UpdateExpression="SET #s = :a",
                        ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":a": "ARRIVED"})
    sig = {"PK": pk(g), "SK": f"SIGNAL#{m}#{ts}#{uuid.uuid4().hex[:4]}", "ts": ts, "type": t,
           "source": {"gps": "gps", "checkin": "checkin", "official": "official"}.get(t, "official"),
           "status": body.get("status"), "delaySec": body.get("delaySec"), "ttl": ts + 3 * 86400}
    ddb.put_item(Item=dd({k: v for k, v in sig.items() if v is not None}))
    return resp(202, {"ok": True})


def confirm(event):
    q = event.get("queryStringParameters") or {}
    g, c, a = q.get("g"), q.get("c"), q.get("a")
    rec = get(g, f"CONFIRM#{c}") if g and c else None
    if not rec:
        return resp(410, {"message": "This link was already used or has expired."})
    try:
        if a == "yes":
            sfn.send_task_success(taskToken=rec["taskToken"], output=json.dumps({"accepted": True}))
        else:
            sfn.send_task_failure(taskToken=rec["taskToken"], error="Rejected", cause="Member rejected the proposal")
    except (sfn.exceptions.TaskTimedOut, sfn.exceptions.InvalidToken):
        pass
    ddb.delete_item(Key={"PK": pk(g), "SK": f"CONFIRM#{c}"})
    return resp(200, {"message": "Thanks, your answer was recorded."})


# ------------------------------------------------------------------ router
def handler(event, _ctx):
    method, path = event["httpMethod"], event["resource"]
    p = event.get("pathParameters") or {}
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return resp(400, {"error": "invalid JSON"})
    routes = {
        ("POST", "/groups"): lambda: create_group(event, body),
        ("GET", "/groups/{groupId}"): lambda: get_group(event, p["groupId"]),
        ("POST", "/groups/{groupId}/members"): lambda: submit_member(event, p["groupId"], body),
        ("POST", "/groups/{groupId}/plan"): lambda: start_planning(event, p["groupId"]),
        ("GET", "/groups/{groupId}/plans"): lambda: get_plans(event, p["groupId"]),
        ("POST", "/groups/{groupId}/votes"): lambda: vote(event, p["groupId"], body),
        ("PUT", "/groups/{groupId}/journeys/{memberId}"): lambda: record_booking(event, p["groupId"], p["memberId"], body),
        ("POST", "/groups/{groupId}/journeys/{memberId}/signals"): lambda: add_signal(event, p["groupId"], p["memberId"], body),
        ("GET", "/confirm"): lambda: confirm(event),
    }
    fn = routes.get((method, path))
    return fn() if fn else resp(404, {"error": "not found"})
