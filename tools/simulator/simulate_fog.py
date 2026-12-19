"""Demo replay: Rohan's Delhi train goes quiet in fog, then reports a big delay (MOCK signals).

Replays the steps of shared/contracts/fixtures/fog_scenario.json as signals to the API so the MonitorWorkflow
escalates WATCH -> WATCH -> HEADS_UP -> ACT, then prints the pending proposal's alternatives (CONTRACTS.md §7.3).
The stack must run with FOG_MODE=demo for the scripted fog (fogOverride in fog_scenario.json) to apply.

Usage:
  python tools/simulator/simulate_fog.py --api URL --group ID --token T [--member rohan]
         [--auto] [--trigger-monitor --stack converge-demo [--region ap-south-1]]
         [--demo-setup [--slack-h 4] [--reset] [--others-arrived] [--yes]]

  --trigger-monitor  after each step, start a MonitorStateMachine execution (ARN from the stack outputs), wait for it
                     (or, on ACT, until the proposal is waiting for the traveller's answer) and compare the /live
                     alert level with the step's expectLevel.
  --demo-setup       before the replay: check the stack runs FOG_MODE=demo, show where the scripted fog meets the
                     traveller's train, and set the meetup target to <scheduled arrival + slack-h> (DEMO SETTING,
                     written straight to DynamoDB). Why: the alert level depends on how much slack the traveller has.
                     The replay sends its 4 signals seconds apart; in FOG_MODE=demo the estimator counts each as
                     >= 15 min after the previous one (one monitor interval), so the filter's uncertainty grows as it
                     would in real time. With 4 h slack the night train ('safest' plan) gives WATCH, WATCH, HEADS_UP,
                     ACT (calibrated in backend/tests/core/test_travel.py). The night train lands hours before the
                     others, so with an honest meetup it has ~9 h slack and the story never leaves WATCH.
  --others-arrived   with --demo-setup: members who would land after the demo meetup are checked in as `arrived`
                     through the API (DEMO SETTING: "the other five are already in Goa").
  --reset            with --demo-setup: delete this group's previous replay data (traveller's signals, ALERT,
                     ASSESS, PROPOSAL, CONFIRM items), reset the traveller's estimate and stop this group's monitor
                     runs still waiting for an answer, so the story starts fresh. Asks for confirmation unless --yes.
  --auto             do not pause between steps (otherwise press Enter after running the monitor yourself).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCENARIO = REPO / "shared" / "contracts" / "fixtures" / "fog_scenario.json"
HUBS = REPO / "shared" / "contracts" / "hubs.json"
IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_SLACK_H = 4.0   # calibrated: 4-4.5 h gives WATCH, WATCH, HEADS_UP, ACT (test_travel burst replay)
OTHERS_MARGIN_H = 2.0   # everyone else must be in Goa this long before the demo meetup
RESET_PREFIXES = ("ALERT", "ASSESS#", "PROPOSAL#", "CONFIRM#")


def call(api, path, token, body=None):
    req = urllib.request.Request(f"{api.rstrip('/')}{path}", method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-Invite-Token": token})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return r.status, (json.loads(raw) if raw else None)


def ist(epoch) -> str:
    return datetime.fromtimestamp(int(epoch), IST).strftime("%a %d %b %H:%M IST")


# ------------------------------------------------------------------ pure helpers (unit-tested)
def _hhmm_min(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def demo_fog(override: dict, code: str, epoch: int) -> float:
    """fogOverride lookup, same rule as backend/src/core/fog.py demo mode (IST windows, every day)."""
    t = datetime.fromtimestamp(int(epoch), IST)
    minute = t.hour * 60 + t.minute
    for w in override.get(code) or []:
        a, b = _hhmm_min(w["fromLocal"]), _hhmm_min(w["toLocal"])
        if (a <= minute < b) if a <= b else (minute >= a or minute < b):
            return float(w["fog"])
    return 0.0


def fog_along_route(journey: dict, hubs_doc: dict, override: dict) -> list[dict]:
    """Scheduled passage time of each hub on the journey's route and the scripted fog there at that time."""
    hubs = (hubs_doc.get("routes") or {}).get(f"{journey['origin']}-{journey['mode']}") or []
    dur = journey["scheduledArrive"] - journey["depart"]
    out = []
    for h in hubs:
        at = int(journey["depart"] + h["progress"] * dur)
        out.append({"hub": h["code"], "name": h["name"], "at": at, "fog": demo_fog(override, h["code"], at)})
    return out


def demo_target(journey: dict, slack_h: float) -> int:
    return int(journey["scheduledArrive"] + slack_h * 3600)


def late_others(target: int, others_arrive: dict) -> list[str]:
    """Members (other than the traveller) who would NOT reach Goa OTHERS_MARGIN_H before the demo meetup.
    Any such member becomes the 'worst' at step 1 and hijacks the story (seen in the first E2E run: Sana)."""
    return sorted(m for m, a in others_arrive.items() if a + OTHERS_MARGIN_H * 3600 > target)


def demo_fit(traveller_leg: dict, hubs_doc: dict, override: dict) -> bool:
    """True when the traveller's route passes scripted fog (>= 0.5). `traveller_leg` is an Option (depart/arrive)
    or a Journey (depart/scheduledArrive)."""
    j = {**traveller_leg, "scheduledArrive": traveller_leg.get("scheduledArrive", traveller_leg.get("arrive"))}
    route = fog_along_route(j, hubs_doc, override)
    return bool(route) and max(r["fog"] for r in route) >= 0.5


def mark_arrived(api: str, group: str, token: str, members: list[str]) -> list[str]:
    """DEMO SETTING: check these members in as `arrived` through the real API (POST .../signals type=arrived ->
    journey ARRIVED -> pMiss 0), so the fogged traveller is the only one still on the way."""
    done = []
    for m in members:
        status, _ = call(api, f"/groups/{group}/journeys/{m}/signals", token, {"type": "arrived"})
        if status == 202:
            done.append(m)
    return done


# ------------------------------------------------------------------ AWS side
def stack_resource(stack, logical_id, region):
    import boto3
    cfn = boto3.client("cloudformation", region_name=region)
    return cfn.describe_stack_resource(StackName=stack, LogicalResourceId=logical_id)["StackResourceDetail"][
        "PhysicalResourceId"]


def fog_mode_of_stack(stack, region) -> str | None:
    import boto3
    fn = stack_resource(stack, "RiskFunction", region)
    env = boto3.client("lambda", region_name=region).get_function_configuration(FunctionName=fn)
    return ((env.get("Environment") or {}).get("Variables") or {}).get("FOG_MODE")


def _from_ddb(item):
    return json.loads(json.dumps(item, default=lambda d: float(d) if hasattr(d, "as_tuple") else str(d)))


def stop_waiting_runs(stack, region, group_id) -> int:
    """Stop this group's monitor executions that are still RUNNING (e.g. paused at RequestConfirmation from an earlier
    replay). Otherwise, after --reset deletes their proposal, they would time out later and escalate by email."""
    import boto3
    outputs = boto3.client("cloudformation", region_name=region).describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    arn = next(o["OutputValue"] for o in outputs if o["OutputKey"] == "MonitorStateMachineArn")
    sfn = boto3.client("stepfunctions", region_name=region)
    stopped = 0
    for ex in sfn.list_executions(stateMachineArn=arn, statusFilter="RUNNING")["executions"]:
        if json.loads(sfn.describe_execution(executionArn=ex["executionArn"])["input"]).get("groupId") == group_id:
            sfn.stop_execution(executionArn=ex["executionArn"], cause="simulate_fog --reset")
            stopped += 1
    return stopped


def demo_setup(table, group_id: str, member: str, slack_h: float, reset: bool = False) -> dict:
    """Set META.meetupTargetEpoch = traveller's scheduled arrival + slack (and optionally clear old replay data).
    `table` is a boto3 DynamoDB Table. Returns a report dict for printing (and tests)."""
    from boto3.dynamodb.conditions import Key
    pk = f"GROUP#{group_id}"
    journey = table.get_item(Key={"PK": pk, "SK": f"JOURNEY#{member}"}).get("Item")
    meta = table.get_item(Key={"PK": pk, "SK": "META"}).get("Item")
    if not journey or not meta:
        raise SystemExit(f"group {group_id} has no META/JOURNEY#{member}: lock a plan first")
    journey, meta = _from_ddb(journey), _from_ddb(meta)
    deleted = 0
    if reset:
        items = table.query(KeyConditionExpression=Key("PK").eq(pk))["Items"]
        doomed = [i["SK"] for i in items
                  if i["SK"].startswith(f"SIGNAL#{member}#") or i["SK"] == "ALERT"
                  or any(i["SK"].startswith(p) for p in RESET_PREFIXES[1:])]
        with table.batch_writer() as bw:
            for sk in doomed:
                bw.delete_item(Key={"PK": pk, "SK": sk})
        deleted = len(doomed)
        table.update_item(Key={"PK": pk, "SK": f"JOURNEY#{member}"},
                          UpdateExpression="SET estimator = :n, #s = :p", ExpressionAttributeNames={"#s": "status"},
                          ExpressionAttributeValues={":n": None, ":p": "PLANNED"})
    target = demo_target(journey, slack_h)
    table.update_item(Key={"PK": pk, "SK": "META"}, UpdateExpression="SET meetupTargetEpoch = :t",
                      ExpressionAttributeValues={":t": target})
    journeys = table.query(KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("JOURNEY#"))["Items"]
    others = {i["memberId"]: int(i["scheduledArrive"]) for i in journeys
              if i.get("memberId") not in (None, member) and i.get("scheduledArrive") is not None}
    return {"journey": journey, "oldTarget": int(meta.get("meetupTargetEpoch") or 0), "newTarget": target,
            "deleted": deleted, "lateOthers": late_others(target, others)}


def monitor_runner(stack, region, api, group, token):
    import boto3                                          # only needed with --trigger-monitor
    cfn = boto3.client("cloudformation", region_name=region)
    outputs = cfn.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])
    arn = next((o["OutputValue"] for o in outputs if o["OutputKey"] == "MonitorStateMachineArn"), None)
    if not arn:
        sys.exit(f"stack {stack} has no MonitorStateMachineArn output")
    sfn = boto3.client("stepfunctions", region_name=region)

    def run(timeout_s=180):
        """Start one monitor execution; return its final status, or WAITING_FOR_ANSWER once an ACT run is paused at
        RequestConfirmation (the proposal is pending with its confirm id) instead of blocking for up to 30 min."""
        ex = sfn.start_execution(stateMachineArn=arn, input=json.dumps({"groupId": group}))
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            status = sfn.describe_execution(executionArn=ex["executionArn"])["status"]
            if status != "RUNNING":
                return status
            _, live = call(api, f"/groups/{group}/live", token)
            p = (live or {}).get("pendingProposal") or {}
            if p.get("status") == "PENDING" and p.get("confirmId"):
                return "WAITING_FOR_ANSWER"
            time.sleep(3)
        return "STILL_RUNNING"
    return run


# ------------------------------------------------------------------ main
def main(argv=None):
    ap = argparse.ArgumentParser(description="Replay the MOCK fog scenario against a deployed stack.")
    ap.add_argument("--api", required=True)
    ap.add_argument("--group", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--member", default=None, help="default: the scenario's member (rohan)")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--trigger-monitor", action="store_true")
    ap.add_argument("--stack", default=None)
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--demo-setup", action="store_true")
    ap.add_argument("--slack-h", type=float, default=DEFAULT_SLACK_H)
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--others-arrived", action="store_true",
                    help="DEMO SETTING: check in members who would arrive after the meetup as arrived (via the API)")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    if (args.trigger_monitor or args.demo_setup) and not args.stack:
        ap.error("--trigger-monitor and --demo-setup need --stack")
    if args.reset and not args.demo_setup:
        ap.error("--reset only works with --demo-setup")

    scenario = json.loads(SCENARIO.read_text(encoding="utf-8"))
    member = args.member or scenario["member"]
    print("All signals below are MOCK (scripted demo), sent with the current time as their timestamp.")

    if args.demo_setup:
        import boto3
        mode = fog_mode_of_stack(args.stack, args.region)
        if mode != "demo":
            sys.exit(f"stack {args.stack} runs FOG_MODE={mode!r}; redeploy with FogMode=demo for the scripted fog.")
        if args.reset and not args.yes:
            if input(f"Delete previous replay data of group {args.group} ({member}'s signals, alerts, proposals)? "
                     "[y/N] ").strip().lower() != "y":
                sys.exit("aborted")
        if args.reset:
            print(f"Stopped {stop_waiting_runs(args.stack, args.region, args.group)} waiting monitor run(s).")
        table = boto3.resource("dynamodb", region_name=args.region).Table(
            stack_resource(args.stack, "ConvergeTable", args.region))
        rep = demo_setup(table, args.group, member, args.slack_h, reset=args.reset)
        j = rep["journey"]
        print(f"\nDemo setup (FOG_MODE=demo): {member} on {j['optionId']}, departs {ist(j['depart'])}, "
              f"scheduled at Goa {ist(j['scheduledArrive'])}")
        route = fog_along_route(j, json.loads(HUBS.read_text(encoding="utf-8")), scenario.get("fogOverride") or {})
        for r in route:
            print(f"  passes {r['name']:<18} ~{ist(r['at'])}  scripted fog {r['fog']:.2f}")
        if not route:
            print("  WARNING: this route has no hubs in hubs.json -> no fog-ahead forecast; levels may stay low.")
        elif max(r["fog"] for r in route) < 0.5:
            print("  WARNING: the scripted fog misses this train; lock the 'safest' plan (night train) for the story.")
        if rep["lateOthers"] and args.others_arrived:
            done = mark_arrived(args.api, args.group, args.token, rep["lateOthers"])
            print(f"  DEMO SETTING: {', '.join(done)} checked in as arrived in Goa; {member} is the last one travelling.")
        elif rep["lateOthers"]:
            print(f"  WARNING: {', '.join(rep['lateOthers'])} reach Goa after (or <{OTHERS_MARGIN_H:g} h before) this meetup, "
                  f"so they, not {member}, become the worst member. Add --others-arrived to check them in as arrived.")
        print(f"  meetup target {ist(rep['oldTarget']) if rep['oldTarget'] else '-'}  ->  {ist(rep['newTarget'])} "
              f"(arrival + {args.slack_h:g} h, DEMO SETTING)"
              + (f"; cleared {rep['deleted']} old replay items" if args.reset else ""))
        print()

    run_monitor = monitor_runner(args.stack, args.region, args.api, args.group, args.token) \
        if args.trigger_monitor else None
    if not args.demo_setup:
        print("Reminder: the stack must run with FOG_MODE=demo so the scripted fog applies.\n")

    results = []
    for i, step in enumerate(scenario["steps"], 1):
        status, _ = call(args.api, f"/groups/{args.group}/journeys/{member}/signals", args.token, step["signal"])
        print(f"[{i}/{len(scenario['steps'])}] {step['label']} -> signal {status}")
        if run_monitor:
            print(f"      monitor run: {run_monitor()}")
            _, live = call(args.api, f"/groups/{args.group}/live", args.token)
            results.append(((live or {}).get("alert") or {}).get("level"))
        elif not args.auto:
            input("      Run the monitor (or wait for the next tick), then press Enter for the next step...")

    mismatches = 0
    if results:
        print("\nstep  expected   got")
        for step, got in zip(scenario["steps"], results):
            ok = got == step.get("expectLevel")
            mismatches += not ok
            print(f"  {scenario['steps'].index(step) + 1}   {step.get('expectLevel'):<9}  {got}  {'OK' if ok else 'MISMATCH'}")

    _, live = call(args.api, f"/groups/{args.group}/live", args.token)
    proposal = (live or {}).get("pendingProposal")
    print("\nPending proposal:", "none" if not proposal else f"{proposal.get('type')} for {proposal.get('member')}")
    for j, alt in enumerate((proposal or {}).get("alternatives") or []):
        concession = f", needs {alt['needsConcession']}" if alt.get("needsConcession") else ""
        print(f"  [{j}] {alt['kind']}: {alt['summary']} (on time {round(alt['pOnTime'] * 100)}%, "
              f"+INR {alt['extraCost']}{concession})")
    if proposal:
        print("Check the traveller's email for the Accept/Reject links (the monitor run is waiting for the answer).")
    return mismatches


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
