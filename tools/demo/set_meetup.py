"""DEMO SETTING for the live recording: set a room's meetup target to <traveller's scheduled arrival + slack>.

Why: the planner adds a 4 h buffer when fog makes the normal 2 h one unlikely, and with 4 h of slack a few hours of
delay never reaches ACT. The simulator's --demo-setup does the same for v1 groups; rooms have no invite token, so this
helper writes META.meetupTargetEpoch straight to DynamoDB (it reuses simulate_fog.demo_setup). Say on screen that the
meetup time is a demo setting.

Usage (repo root):
  python tools/demo/set_meetup.py --stack converge-rathish --group <groupId> --name Rohan [--slack-h 2] [--reset]
  --reset  also deletes this traveller's previous signals/alerts/proposals and resets the estimate (fresh start)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "simulator"))
import simulate_fog as sim  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stack", required=True)
    ap.add_argument("--group", required=True)
    ap.add_argument("--name", required=True, help="traveller's display name, e.g. Rohan")
    ap.add_argument("--slack-h", type=float, default=2.0)
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()

    import boto3
    from boto3.dynamodb.conditions import Key
    table = boto3.resource("dynamodb", region_name=args.region).Table(
        sim.stack_resource(args.stack, "ConvergeTable", args.region))
    items = table.query(KeyConditionExpression=Key("PK").eq(f"GROUP#{args.group}"))["Items"]
    members = {i["SK"].split("#", 1)[1]: i.get("name", "") for i in items if i["SK"].startswith("MEMBER#")}
    match = [m for m, n in members.items() if n.strip().lower() == args.name.strip().lower()]
    if len(match) != 1:
        sys.exit(f"expected one member named {args.name!r}, found {match or 'none'} among {sorted(members.values())}")
    rep = sim.demo_setup(table, args.group, match[0], args.slack_h, reset=args.reset)
    j = rep["journey"]
    print(f"{args.name} ({match[0]}) on {j['optionId']}: departs {sim.ist(j['depart'])}, "
          f"scheduled at Goa {sim.ist(j['scheduledArrive'])}")
    print(f"Meetup target {sim.ist(rep['oldTarget'])} -> {sim.ist(rep['newTarget'])} (DEMO SETTING)"
          + (f"; deleted {rep['deleted']} old items" if args.reset else ""))


if __name__ == "__main__":
    main()
