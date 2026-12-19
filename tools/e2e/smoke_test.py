"""End-to-end smoke test against a DEPLOYED stack (R5 item 4 + R5+ item 4). All data is MOCK.

  python tools/e2e/smoke_test.py --api <ApiUrl> --stack converge-rathish --email you@example.com [--region ap-south-1]

Flow (exits non-zero with a clear message at the first failure):
  1. create a group (dates from fixtures/group.json), submit the six members of `membersFull`
  2. plan -> poll until PLANS_READY; if infeasible: the member of offers[0] re-submits with that concession applied
     (voting offer:0 would LOCK the offer's plan at once; the story needs the 'safest' plan), then re-plan
  3. everyone votes the demo plan (`safest` if the traveller's route meets the scripted fog) -> LOCKED
  4. demo setup (stack must run FOG_MODE=demo): meetup = Rohan's scheduled arrival + 4 h, and members who land later
     (his night train arrives first) are checked in `arrived` through the API (both DEMO SETTINGS)
  5. replay fixtures/fog_scenario.json, one monitor run per step -> levels WATCH, WATCH, HEADS_UP, ACT
  6. ACT -> pending proposal with 1-2 alternatives -> respond accept, alternativeIndex 0
  7. the paused monitor run applies it -> Rohan's journey REPLANNED (reroute) or the meetup moved (shiftMeetup)
`--email` (plus-tagged per run) receives the organiser + Rohan SNS emails; confirm the one subscription email.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "shared" / "contracts" / "fixtures"
_spec = importlib.util.spec_from_file_location("simulate_fog", REPO / "tools" / "simulator" / "simulate_fog.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)


class SmokeFailure(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise SmokeFailure(msg)


def step(msg):
    print(f"\n== {msg}")


class Api:
    def __init__(self, base, token=None):
        self.base, self.token = base.rstrip("/"), token

    def __call__(self, method, path, body=None, ok=(200, 201, 202)):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-Invite-Token"] = self.token
        req = urllib.request.Request(self.base + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
                    status = r.status
                break
            except urllib.error.HTTPError as e:  # the API answered: no retry
                raw, status = e.read(), e.code
                break
            except (urllib.error.URLError, ConnectionError) as e:  # network blip (e.g. WinError 10054)
                if attempt == 3:
                    raise
                print(f"   network error ({e}); retrying in {2 ** attempt} s")
                time.sleep(2 ** attempt)
        data = json.loads(raw) if raw else None
        check(status in ok, f"{method} {path} -> {status}: {data}")
        return data


def iso(epoch):
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()


def plus_address(email, tag):
    """you@x.com -> you+tag@x.com (Gmail delivers it to you@x.com). Used for a fresh SNS address
    per smoke-test run."""
    local, _, domain = email.partition("@")
    return f"{local}+{tag}@{domain}" if domain else email


def member_body(m, email=None):
    body = {"name": m["name"], "origin": m["origin"], "budget": m["budget"],
            "modes": m["hard"].get("modes"), "noOvernight": m["hard"].get("noOvernight", False),
            "weights": (m.get("soft") or {}).get("weights"), "relaxable": m.get("relaxable") or []}
    if email:
        body["email"] = email
    return {k: v for k, v in body.items() if v is not None}


def apply_concession(body: dict, concession: str) -> dict:
    """The member accepts a concession by editing their preferences (same effect as engine.RELAXATIONS)."""
    b = dict(body)
    if concession == "noOvernight":
        b["noOvernight"] = False
    elif concession == "budget+15%":
        b["budget"] = round(b["budget"] * 1.15)
    elif concession.startswith("modes+"):
        b["modes"] = sorted(set(b.get("modes") or []) | {concession[6:]})
    b["relaxable"] = [r for r in b.get("relaxable") or [] if r != concession]
    return b


def wait_plans(api, gid, timeout_s=300):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        res = api("GET", f"/groups/{gid}/plans")
        if res["status"] == "PLANS_READY":
            return res["planSet"]
        check(res["status"] != "PLANNING_FAILED", f"planning failed: {res.get('lastError')}")
        time.sleep(5)
    raise SmokeFailure(f"planning did not finish in {timeout_s} s")


def pick_demo_plan(plans, traveller):
    """Prefer 'safest'; take the first plan whose traveller leg passes the scripted fog."""
    hubs = json.loads(sim.HUBS.read_text(encoding="utf-8"))
    override = json.loads(sim.SCENARIO.read_text(encoding="utf-8")).get("fogOverride") or {}
    for p in sorted(plans, key=lambda p: p["label"] != "safest"):
        if traveller in p["legs"] and sim.demo_fit(p["legs"][traveller], hubs, override):
            return p["label"]
    return None


def vote_all(api, gid, member_ids, choice):
    res = None
    for m in member_ids:
        res = api("POST", f"/groups/{gid}/votes", {"memberId": m, "choice": choice})
    return res


def run(args) -> None:
    group_fx = json.loads((FIXTURES / "group.json").read_text(encoding="utf-8"))
    g = group_fx["group"]
    api = Api(args.api)
    # One address for organiser AND traveller exercises the SNS filter merge (fix #10); a fresh
    # plus-tag per run keeps old test groups out of this run's filter. Gmail delivers it to your inbox.
    email = plus_address(args.email, "converge" + secrets.token_hex(2))

    step("1. create group + six members (MOCK people from fixtures/group.json)")
    created = api("POST", "/groups", {"name": "Smoke test NYE Goa", "arriveFrom": iso(g["arriveFromEpoch"]),
                                      "arriveTo": iso(g["arriveToEpoch"]), "organiserEmail": email,
                                      "organiserName": "Smoke Organiser", "frontendUrl": args.frontend})
    gid = created["groupId"]
    api.token = created["inviteToken"]
    print(f"   group {gid}  token {created['inviteToken']}")
    ids, bodies = [], {}
    for m in group_fx["membersFull"]:
        body = member_body(m, email if m["memberId"] == args.traveller else None)
        res = api("POST", f"/groups/{gid}/members", body)
        ids.append(res["memberId"])
        bodies[res["memberId"]] = body
        check(res["status"] == "SUBMITTED", f"member {m['name']} is {res['status']} (followUp: {res.get('followUp')})")
    print(f"   members {ids}")

    step("2. plan")
    api("POST", f"/groups/{gid}/plan", {})
    ps = wait_plans(api, gid)
    if not ps["feasible"]:
        check(ps.get("offers"), "infeasible and no concession offers")
        who, what = ps["offers"][0]["member"], ps["offers"][0]["concession"]
        print(f"   infeasible (blocked {ps['blocked']}); {who} accepts '{what}' and re-submits, then we re-plan")
        api("POST", f"/groups/{gid}/members", {**apply_concession(bodies[who], what), "memberId": who})
        api("POST", f"/groups/{gid}/plan", {})
        ps = wait_plans(api, gid)
    labels = [p["label"] for p in ps["plans"]]
    print(f"   plans {labels}; explanation: {ps.get('explanation', '')[:100]}...")
    choice = pick_demo_plan(ps["plans"], args.traveller)
    check(choice, f"no plan puts {args.traveller} on a route through the scripted fog")

    step(f"3. everyone votes {choice} -> lock")
    res = vote_all(api, gid, ids, choice)
    check(res.get("locked") and res.get("winner") == choice, f"not locked: {res}")
    live = api("GET", f"/groups/{gid}/live")
    check(len(live["journeys"]) == len(ids), f"expected {len(ids)} journeys, got {len(live['journeys'])}")
    print(f"   LOCKED, {len(live['journeys'])} journeys, status {live['status']}")

    step("4. demo setup (FOG_MODE=demo, meetup = arrival + slack)")
    import boto3
    mode = sim.fog_mode_of_stack(args.stack, args.region)
    check(mode == "demo", f"stack {args.stack} runs FOG_MODE={mode!r}; deploy with FogMode=demo for the fog story")
    table = boto3.resource("dynamodb", region_name=args.region).Table(
        sim.stack_resource(args.stack, "ConvergeTable", args.region))
    rep = sim.demo_setup(table, gid, args.traveller, args.slack_h)
    if rep["lateOthers"]:   # the fogged night train lands hours before the others -> they'd be the worst member
        done = sim.mark_arrived(args.api, gid, api.token, rep["lateOthers"])
        check(done == rep["lateOthers"], f"could not check in {rep['lateOthers']} as arrived (got {done})")
        print(f"   DEMO SETTING: {', '.join(done)} checked in as arrived; {args.traveller} is the last one travelling")
    print(f"   {args.traveller} on {rep['journey']['optionId']}; meetup -> {sim.ist(rep['newTarget'])} (DEMO SETTING)")

    step("5. fog replay, one monitor run per step")
    scenario = json.loads(sim.SCENARIO.read_text(encoding="utf-8"))
    run_monitor = sim.monitor_runner(args.stack, args.region, args.api, gid, api.token)
    levels = []
    for i, s in enumerate(scenario["steps"], 1):
        api("POST", f"/groups/{gid}/journeys/{args.traveller}/signals", s["signal"])
        status = run_monitor()
        check(status in ("SUCCEEDED", "WAITING_FOR_ANSWER"), f"monitor run after step {i} ended {status}")
        level = api("GET", f"/groups/{gid}/live")["alert"]["level"]
        levels.append(level)
        print(f"   [{i}] {s['label']:<45} -> {level:<8} (expected {s['expectLevel']}) [{status}]")
    check(levels[-1] == "ACT", f"levels {levels}: the story did not reach ACT")
    if levels != [s["expectLevel"] for s in scenario["steps"]]:
        print("   NOTE: intermediate levels differ from the script; the story still reached ACT")

    step("6. proposal -> accept alternative 0")
    live = api("GET", f"/groups/{gid}/live")
    p = live.get("pendingProposal")
    check(p, "ACT but no pending proposal")
    alts = p.get("alternatives") or []
    check(1 <= len(alts) <= 2, f"expected 1-2 alternatives, got {len(alts)}")
    for j, a in enumerate(alts):
        print(f"   [{j}] {a['kind']}: {a['summary']} ({round(a['pOnTime'] * 100)}% on time, +INR {a['extraCost']})")
    msg = p.get("message") or {}
    check(msg.get("text") and msg.get("travellerText"), f"proposal message incomplete: {list(msg)}")
    target_before = live["meetupTargetEpoch"]
    api("POST", f"/groups/{gid}/proposals/{p['proposalId']}/respond",
        {"memberId": args.traveller, "accept": True, "alternativeIndex": 0})

    step("7. the paused monitor run applies it")
    deadline = time.time() + 120
    while time.time() < deadline:
        live = api("GET", f"/groups/{gid}/live")
        j = next(x for x in live["journeys"] if x["memberId"] == args.traveller)
        if alts[0]["kind"] in ("reroute", "planB") and j["status"] == "REPLANNED":
            print(f"   {args.traveller}: REPLANNED -> {j['mode']} {j['optionId']}, arrives {sim.ist(j['scheduledArrive'])}")
            return
        if alts[0]["kind"] == "shiftMeetup" and live["meetupTargetEpoch"] != target_before:
            print(f"   meetup moved to {sim.ist(live['meetupTargetEpoch'])}")
            return
        time.sleep(4)
    raise SmokeFailure(f"accepted {alts[0]['kind']} was not applied within 120 s")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Converge end-to-end smoke test (MOCK data) against a deployed stack.")
    ap.add_argument("--api", required=True, help="stack output ApiUrl")
    ap.add_argument("--stack", required=True, help="e.g. converge-rathish (needs FogMode=demo)")
    ap.add_argument("--email", required=True, help="receives organiser + traveller emails")
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--traveller", default="rohan")
    ap.add_argument("--slack-h", type=float, default=sim.DEFAULT_SLACK_H)
    ap.add_argument("--frontend", default="http://localhost:5173")
    args = ap.parse_args(argv)
    t0 = time.time()
    try:
        run(args)
    except SmokeFailure as e:
        print(f"\nSMOKE TEST FAILED: {e}")
        return 1
    print(f"\nSMOKE TEST PASSED in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
