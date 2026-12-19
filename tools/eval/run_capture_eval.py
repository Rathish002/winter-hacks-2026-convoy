"""Capture eval against the DEPLOYED AgentFunction (real Bedrock model): sends each case's `text` from
backend/tests/agents/capture_cases.json and scores the answer against `expect`.

  python tools/eval/run_capture_eval.py --stack converge-rathish [--region ap-south-1] [--min 0.8]
  python tools/eval/run_capture_eval.py --function <AgentFunction name or ARN>

Scores per case: hard (exact), relaxable (same set), followUp (asked iff expected). A case passes when all three match.
A fallback answer counts as a failure (the model wasn't used). Uses a fresh groupId per run so the per-group call cap
(MAX_AGENT_CALLS_PER_GROUP) never turns answers into fallbacks. Costs ~10 small Bedrock calls per run.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import boto3

CASES = Path(__file__).resolve().parents[2] / "backend" / "tests" / "agents" / "capture_cases.json"


def agent_function(stack: str, region: str) -> str:
    cfn = boto3.client("cloudformation", region_name=region)
    res = cfn.describe_stack_resource(StackName=stack, LogicalResourceId="AgentFunction")
    return res["StackResourceDetail"]["PhysicalResourceId"]


def score(out: dict, expect: dict) -> dict:
    return {"hard": out.get("hard") == expect["hard"],
            "relaxable": set(out.get("relaxable") or []) == set(expect["relaxable"]),
            "followUp": (out.get("followUp") is not None) == expect["followUp"],
            "model": not out.get("usedFallback", True)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--stack", help="CloudFormation stack name, e.g. converge-rathish")
    src.add_argument("--function", help="AgentFunction name or ARN")
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--min", type=float, default=0.8, help="minimum pass rate (exit code 1 below it)")
    args = ap.parse_args(argv)

    fn = args.function or agent_function(args.stack, args.region)
    lam = boto3.client("lambda", region_name=args.region)
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    gid = f"eval-{int(time.time())}"
    passed = 0
    for c in cases:
        res = lam.invoke(FunctionName=fn, Payload=json.dumps({"mode": "capture", "groupId": gid, "text": c["text"],
                                                              "form": {}}).encode())
        out = json.loads(res["Payload"].read() or b"{}")
        s = score(out if isinstance(out, dict) else {}, c["expect"])
        ok = all(s.values())
        passed += ok
        misses = ", ".join(k for k, v in s.items() if not v)
        print(f"{'PASS' if ok else 'FAIL'}  {c['id']:<24} {'' if ok else 'missed: ' + misses}")
        if not ok:
            print(f"      got: {json.dumps({k: out.get(k) for k in ('hard', 'relaxable', 'followUp', 'usedFallback')})}")
    rate = passed / len(cases)
    print(f"\npass rate {passed}/{len(cases)} = {rate:.0%} (min {args.min:.0%})")
    return 0 if rate >= args.min else 1


if __name__ == "__main__":
    sys.exit(main())
