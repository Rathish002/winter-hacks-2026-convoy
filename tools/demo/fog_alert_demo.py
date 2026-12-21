"""DEMO: Rohan's train is caught in thick fog at Kota with more fog ahead -> WATCH -> HEADS-UP -> ACT -> Plan B.

Works at any time of day. The scheduler (or "Start execution" in the console) runs the monitor; the alert comes
from the real estimate/forecast code. DEMO SETTINGS and MOCK data (say so on screen):
  setup  "fast forward": shifts every locked journey in the room by the same amount so that, on paper, Rohan's train
         passed Kota <--kota-late> minutes ago (everyone still arrives together). Writes 3 on-time GPS fixes from the
         last 2.5 h (his phone was sharing earlier), clears old alerts and sets the meetup to arrival + --slack-h.
         Needs tools/demo/fog_scenario_kota_now.json in S3 (Kota fog 0.9, Panvel 0.6, all day) and FogMode=demo.
         Next monitor run -> WATCH (pMiss ~0.27): he was on time and nothing is known since.
  LIVE   Rohan, in Chrome Sensors, sets the location to KOTA (25.18, 75.83) with Share location on. The app sends the
         fix; it is behind his timetable -> next run -> HEADS-UP (pMiss ~0.47-0.58 if sent within ~25 min of setup).
  LIVE   Rohan taps "Board shows +2 h" -> next run -> ACT (pMiss ~0.64): the run pauses at RequestConfirmation,
         Rohan gets an email, Plan B = get off at Panvel and fly (calibrated).
  kota / board   the same two signals from the script, if the browser is not available. --run-monitor starts a
         monitor run after the step and prints the level (and Plan B on ACT).

KEY-PRESS MODE (default, --step live): press a key -> fast forward + Rohan's GPS at Kota + monitor run -> HEADS-UP
(pMiss ~0.47); press a key -> the board shows +3 h + monitor run -> ACT (pMiss ~0.80) with Plan B. Calibrated locally.

Usage (repo root, AWS credentials for the stack):
  python tools/demo/fog_alert_demo.py --stack converge-rathish --group <groupId> --name Rohan
  python tools/demo/fog_alert_demo.py --stack converge-rathish --group <groupId> --name Rohan --step setup
  [--step kota|board] [--run-monitor] [--upload-fog]
Calibrated by running the real estimate/forecast/alert code locally: --slack-h 2.4 --kota-late 75.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "simulator"))
sys.path.insert(0, str(REPO / "backend" / "layers" / "common"))
import simulate_fog as sim  # noqa: E402
from converge_common import models  # noqa: E402

FOG_FILE = REPO / "tools" / "demo" / "fog_scenario_kota_now.json"
HUBS = REPO / "shared" / "contracts" / "hubs.json"
FOG_HUB = "KOTA"
HISTORY = [(150, 0), (120, 0), (95, 5)]   # (minutes ago, minutes late): on time before the fog belt


def route(journey: dict, hubs_doc: dict) -> tuple[list[tuple[float, float, float]], dict]:
    """[(lat, lon, progress)] origin -> hubs -> Goa (same line the estimator projects GPS onto) and the fog hub."""
    hubs = sorted(hubs_doc["routes"][f"{journey['origin']}-{journey['mode']}"], key=lambda h: h["progress"])
    city = models.CITIES[journey["origin"]]
    dest = hubs_doc.get("destination") or {"lat": 15.27, "lon": 73.96}
    line = [(city["lat"], city["lon"], 0.0)] + [(h["lat"], h["lon"], float(h["progress"])) for h in hubs] \
        + [(dest["lat"], dest["lon"], 1.0)]
    return line, next(h for h in hubs if h["code"] == FOG_HUB)


def point_at(line, progress: float) -> tuple[float, float]:
    for (a1, o1, p1), (a2, o2, p2) in zip(line, line[1:]):
        if p1 <= progress <= p2:
            f = (progress - p1) / (p2 - p1) if p2 > p1 else 0.0
            return round(a1 + f * (a2 - a1), 4), round(o1 + f * (o2 - o1), 4)
    raise ValueError(f"progress {progress} is off the route")


def gps_fix(journey: dict, line, ts: int, late_min: int) -> dict:
    """Where the train is at `ts` if it runs `late_min` behind its (shifted) timetable."""
    dur = journey["scheduledArrive"] - journey["depart"]
    lat, lon = point_at(line, (ts - late_min * 60 - journey["depart"]) / dur)
    return {"type": "gps", "ts": ts, "source": "gps", "lat": lat, "lon": lon}


class Demo:
    def __init__(self, args):
        import boto3
        from boto3.dynamodb.conditions import Key
        self.a, self.Key = args, Key
        self.table = boto3.resource("dynamodb", region_name=args.region).Table(
            sim.stack_resource(args.stack, "ConvergeTable", args.region))
        self.pk = f"GROUP#{args.group}"
        self.hubs_doc = json.loads(HUBS.read_text(encoding="utf-8"))
        items = self.items()
        names = {i["SK"].split("#", 1)[1]: i.get("name", "") for i in items if i["SK"].startswith("MEMBER#")}
        match = [m for m, n in names.items() if n.strip().lower() == args.name.strip().lower()]
        if len(match) != 1:
            sys.exit(f"expected one member named {args.name!r}, found {match or 'none'} among {sorted(names.values())}")
        self.member = match[0]

    def items(self, prefix: str = "") -> list[dict]:
        cond = self.Key("PK").eq(self.pk) & self.Key("SK").begins_with(prefix) if prefix else self.Key("PK").eq(self.pk)
        return [sim._from_ddb(i) for i in self.table.query(KeyConditionExpression=cond)["Items"]]

    def journey(self) -> dict:
        return sim._from_ddb(self.table.get_item(Key={"PK": self.pk, "SK": f"JOURNEY#{self.member}"})["Item"])

    # ---------------------------------------------------------------- step 1
    def setup(self):
        a = self.a
        mode = sim.fog_mode_of_stack(a.stack, a.region)
        if mode != "demo":
            sys.exit(f"stack runs FOG_MODE={mode!r}: redeploy with FogMode=demo first")
        if a.upload_fog:
            import boto3
            bucket = sim.stack_resource(a.stack, "DataBucket", a.region)
            boto3.client("s3", region_name=a.region).upload_file(str(FOG_FILE), bucket, "data/fog_scenario.json")
            print(f"uploaded {FOG_FILE.name} -> s3://{bucket}/data/fog_scenario.json "
                  "(warm Lambdas keep the old file for a few minutes; a deploy refreshes them)")
        stopped = sim.stop_waiting_runs(a.stack, a.region, a.group)
        j = self.journey()
        if j.get("status") == "REPLANNED" or j.get("mode") != "train":     # a previous run chose the flight: rewind
            locked = sim._from_ddb(self.table.get_item(Key={"PK": self.pk, "SK": "LOCKED_PLAN"}).get("Item") or {})
            leg = ((locked.get("plan") or {}).get("legs") or {}).get(self.member)
            if not leg:
                sys.exit("no locked train leg to rewind to")
            self.table.update_item(
                Key={"PK": self.pk, "SK": f"JOURNEY#{self.member}"},
                UpdateExpression="SET optionId = :o, origin = :g, #m = :m, depart = :d, scheduledArrive = :a, "
                                 "arrivalPoint = :p, #s = :s, estimator = :n",
                ExpressionAttributeNames={"#m": "mode", "#s": "status"},
                ExpressionAttributeValues={":o": leg["optionId"], ":g": leg["origin"], ":m": leg["mode"],
                                           ":d": int(leg["depart"]), ":a": int(leg["arrive"]),
                                           ":p": leg.get("arrivalPoint"), ":s": "PLANNED", ":n": None})
            print(f"  rewound {a.name} to the locked {leg['mode']} {leg['optionId']} (a previous demo chose Plan B)")
            j = self.journey()
        line, hub = route(j, self.hubs_doc)
        dur = j["scheduledArrive"] - j["depart"]
        now = int(time.time())
        shift = (now - a.kota_late * 60 - int(hub["progress"] * dur)) - int(j["depart"])
        for it in self.items("JOURNEY#"):
            if it.get("depart") is None or it.get("scheduledArrive") is None:
                continue
            self.table.update_item(
                Key={"PK": self.pk, "SK": it["SK"]},
                UpdateExpression="SET depart = :d, scheduledArrive = :a, estimator = :n",
                ExpressionAttributeValues={":d": int(it["depart"]) + shift, ":a": int(it["scheduledArrive"]) + shift,
                                           ":n": None})
        # DEMO SETTING: Rohan said in the interview he'd fly / stretch his budget in an emergency. Plan B drops every
        # over-budget alternative unless "budget+15%" is relaxable, so make sure the profile carries it.
        mem = self.table.get_item(Key={"PK": self.pk, "SK": f"MEMBER#{self.member}"}).get("Item") or {}
        relax = sorted(set(mem.get("relaxable") or []) | {"budget+15%", "modes+flight", "modes+bus"})
        # ...and being there on time (villa keys) matters more to him than cost: Plan B ranks the flight first.
        soft = {**(mem.get("soft") or {}), "weights": {"cost": 20, "time": 70, "comfort": 10}}
        self.table.update_item(Key={"PK": self.pk, "SK": f"MEMBER#{self.member}"},
                               UpdateExpression="SET relaxable = :r, soft = :s",
                               ExpressionAttributeValues={":r": relax, ":s": soft})
        print(f"  {a.name} may stretch the budget / fly in an emergency, on time matters most: relaxable = {relax}")
        rep = sim.demo_setup(self.table, a.group, self.member, a.slack_h, reset=True)
        j = rep["journey"]
        print(f"DEMO SETTING: all journeys shifted by {shift / 3600:+.1f} h; stopped {stopped} waiting run(s); "
              f"deleted {rep['deleted']} old items")
        print(f"  {a.name} on {j['optionId']}: departed {sim.ist(j['depart'])}, scheduled at Kota "
              f"{sim.ist(j['depart'] + hub['progress'] * dur)}, at Goa {sim.ist(j['scheduledArrive'])}")
        print(f"  meetup target {sim.ist(rep['newTarget'])}" + (f"; still late: {rep['lateOthers']}"
                                                                 if rep["lateOthers"] else ""))
        line, hub = route(j, self.hubs_doc)
        now = int(time.time())
        print("Earlier GPS fixes, on time (MOCK, past timestamps):")
        self.put_signals([gps_fix(j, line, now - ago * 60, late) for ago, late in HISTORY])
        if getattr(a, "step", "") != "setup":
            return
        print(f"\nLIVE next: in Rohan's Sensors set Location -> Other: lat {hub['lat']}, lon {hub['lon']} (Kota), "
              "Share location ON.\nWithin ~25 min. Then tap 'Board shows +2 h'. One monitor run after each.")

    # ---------------------------------------------------------------- steps 2 and 3
    def put_signals(self, sigs: list[dict]):
        for s in sigs:
            self.table.put_item(Item={"PK": self.pk, "SK": models.SK.signal(self.member, s["ts"], uuid.uuid4().hex[:4]),
                                      **json.loads(json.dumps(s), parse_float=Decimal),
                                      "ttl": int(time.time()) + models.TTL_DAYS["SIGNAL"] * 86400})
            print(f"  GPS {sim.ist(s['ts'])}: {s['lat']}, {s['lon']}")

    def kota(self):
        j = self.journey()
        line, hub = route(j, self.hubs_doc)
        print(f"{self.a.name} is at Kota in thick fog, behind his timetable (MOCK GPS, now):")
        self.put_signals([{"type": "gps", "ts": int(time.time()), "source": "gps", "lat": hub["lat"], "lon": hub["lon"]}])
        if self.a.run_monitor:
            self.run_monitor()

    def board(self, delay_s: int = 7200):
        print(f"{self.a.name}'s station board shows +{delay_s // 3600} h (MOCK official signal, now):")
        ts = int(time.time())
        self.table.put_item(Item={"PK": self.pk, "SK": models.SK.signal(self.member, ts, uuid.uuid4().hex[:4]),
                                  "type": "official", "ts": ts, "source": "official", "delaySec": delay_s,
                                  "ttl": ts + models.TTL_DAYS["SIGNAL"] * 86400})
        if self.a.run_monitor:
            self.run_monitor()

    def live(self):
        """Two key presses: (1) fast forward to Kota in fog -> HEADS-UP, (2) the board shows +3 h -> ACT + Plan B.
        Setup and the Kota fix happen together, so no monitor run sees the in-between state."""
        wait_key(f"\nPress any key: {self.a.name} reaches Kota in thick fog (fast forward)...")
        self.setup()
        self.kota()
        self.run_monitor()
        wait_key("\nPress any key: the station board at Kota shows +3 h (fog getting worse)...")
        self.board(3 * 3600)
        self.run_monitor()

    def run_monitor(self, timeout_s: int = 180, tries: int = 4):
        """Start a monitor run; if a scheduled run holds the lock at that moment, wait and start another."""
        for _ in range(tries):
            if self._run_monitor_once(timeout_s):
                return
            print("  a scheduled run was busy, trying again in 10 s...")
            time.sleep(10)

    def _run_monitor_once(self, timeout_s: int) -> bool:
        import boto3
        a = self.a
        out = boto3.client("cloudformation", region_name=a.region).describe_stacks(StackName=a.stack)["Stacks"][0]
        arn = next(o["OutputValue"] for o in out["Outputs"] if o["OutputKey"] == "MonitorStateMachineArn")
        sfn = boto3.client("stepfunctions", region_name=a.region)
        started = int(time.time())
        ex = sfn.start_execution(stateMachineArn=arn, input=json.dumps({"groupId": a.group}))
        print(f"  monitor run started: {ex['executionArn'].rsplit(':', 1)[-1]} (watch it in the Step Functions console)")
        status, deadline, desc = "RUNNING", time.time() + timeout_s, {}
        while time.time() < deadline:
            desc = sfn.describe_execution(executionArn=ex["executionArn"])
            status = desc["status"]
            pending = [p for p in self.items("PROPOSAL#")
                       if p.get("status") == "PENDING" and p.get("confirmId") and int(p["createdAt"]) >= started]
            if status != "RUNNING" or pending:
                break
            time.sleep(3)
        if status == "SUCCEEDED" and not json.loads(desc.get("output") or "{}").get("lock", {}).get("acquired", True):
            return False
        alert = next(iter(self.items("ALERT")), {})
        assess = max(self.items("ASSESS#"), key=lambda i: int(i["SK"].split("#")[1]), default={})
        pm = (assess.get("perMember") or {}).get(self.member, {})
        print(f"  -> {alert.get('level', '?')}  pMiss {pm.get('pMiss')}  forecast +{pm.get('forecastDelayMin')} min "
              f"(run {status if not pending else 'PAUSED at RequestConfirmation, email sent'})")
        for p in pending[:1]:
            for i, alt in enumerate(p.get("alternatives") or []):
                print(f"     option {i + 1}: {alt['summary']} ({round(alt['pOnTime'] * 100)}% on time)")
        return True


def wait_key(prompt: str) -> None:
    print(prompt, end="", flush=True)
    try:
        import msvcrt                                    # Windows: any single key, no Enter needed
        msvcrt.getch()
        print()
    except ImportError:
        input()


def main():
    sys.stdout.reconfigure(errors="replace")             # Windows console: a "₹" must not crash the demo
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stack", required=True)
    ap.add_argument("--group", required=True)
    ap.add_argument("--name", default="Rohan")
    ap.add_argument("--step", choices=("live", "setup", "kota", "board"), default="live")
    ap.add_argument("--slack-h", type=float, default=2.4)
    ap.add_argument("--kota-late", type=int, default=75, help="on paper, Rohan passed Kota this many minutes ago")
    ap.add_argument("--run-monitor", action="store_true", help="start a monitor run after the step and print the level")
    ap.add_argument("--upload-fog", action="store_true")
    ap.add_argument("--region", default="ap-south-1")
    args = ap.parse_args()
    d = Demo(args)
    {"live": d.live, "setup": d.setup, "kota": d.kota, "board": d.board}[args.step]()
    if args.step == "setup" and args.run_monitor:
        d.run_monitor()

if __name__ == "__main__":
    main()
