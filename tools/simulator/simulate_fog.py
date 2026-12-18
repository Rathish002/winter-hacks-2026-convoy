"""Demo replay: Rohan's Delhi train goes quiet in fog, then reports a big delay (MOCK signals).

Replays the steps of shared/contracts/fixtures/fog_scenario.json as signals to the API so the MonitorWorkflow
escalates WATCH -> HEADS_UP -> ACT, then prints the pending proposal's alternatives (CONTRACTS.md §7.3).
The stack must run with FOG_MODE=demo for the scripted fog (fogOverride in fog_scenario.json) to apply.

Usage:
  python tools/simulator/simulate_fog.py --api URL --group ID --token T [--member rohan]
         [--auto] [--trigger-monitor --stack converge-demo [--region ap-south-1]]
  --trigger-monitor  after each step, start a MonitorStateMachine execution (ARN from the stack outputs), wait for it
                     and compare the /live alert level with the step's expectLevel.
  --auto             do not pause between steps (otherwise press Enter after running the monitor yourself).
"""
import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

SCENARIO = Path(__file__).resolve().parents[2] / "shared" / "contracts" / "fixtures" / "fog_scenario.json"


def call(api, path, token, body=None):
    req = urllib.request.Request(f"{api.rstrip('/')}{path}", method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-Invite-Token": token})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return r.status, (json.loads(raw) if raw else None)


def monitor_runner(stack, region):
    import boto3                                          # only needed with --trigger-monitor
    cfn = boto3.client("cloudformation", region_name=region)
    outputs = cfn.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])
    arn = next((o["OutputValue"] for o in outputs if o["OutputKey"] == "MonitorStateMachineArn"), None)
    if not arn:
        sys.exit(f"stack {stack} has no MonitorStateMachineArn output")
    sfn = boto3.client("stepfunctions", region_name=region)

    def run(group_id):
        ex = sfn.start_execution(stateMachineArn=arn, input=json.dumps({"groupId": group_id}))
        while True:
            status = sfn.describe_execution(executionArn=ex["executionArn"])["status"]
            if status != "RUNNING":
                return status
            time.sleep(2)
    return run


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
    args = ap.parse_args(argv)
    if args.trigger_monitor and not args.stack:
        ap.error("--trigger-monitor needs --stack")

    scenario = json.loads(SCENARIO.read_text(encoding="utf-8"))
    member = args.member or scenario["member"]
    run_monitor = monitor_runner(args.stack, args.region) if args.trigger_monitor else None
    print("Reminder: deploy the stack with FOG_MODE=demo (samconfig 'demo' env) so the scripted fog applies.")
    print("All signals below are MOCK (scripted demo), sent with the current time as their timestamp.\n")

    mismatches = 0
    for i, step in enumerate(scenario["steps"], 1):
        status, _ = call(args.api, f"/groups/{args.group}/journeys/{member}/signals", args.token, step["signal"])
        print(f"[{i}/{len(scenario['steps'])}] {step['label']} -> signal {status}")
        if run_monitor:
            print(f"      monitor run: {run_monitor(args.group)}")
            _, live = call(args.api, f"/groups/{args.group}/live", args.token)
            level = (live or {}).get("alert", {}).get("level")
            ok = level == step.get("expectLevel")
            mismatches += not ok
            print(f"      alert level {level} (expected {step.get('expectLevel')}) {'OK' if ok else 'MISMATCH'}")
        elif not args.auto:
            input("      Run the monitor (or wait for the next tick), then press Enter for the next step...")

    _, live = call(args.api, f"/groups/{args.group}/live", args.token)
    proposal = (live or {}).get("pendingProposal")
    print("\nPending proposal:", "none" if not proposal else f"{proposal.get('type')} for {proposal.get('member')}")
    for j, alt in enumerate((proposal or {}).get("alternatives") or []):
        concession = f", needs {alt['needsConcession']}" if alt.get("needsConcession") else ""
        print(f"  [{j}] {alt['kind']}: {alt['summary']} (on time {round(alt['pOnTime'] * 100)}%, "
              f"+INR {alt['extraCost']}{concession})")
    return mismatches


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
