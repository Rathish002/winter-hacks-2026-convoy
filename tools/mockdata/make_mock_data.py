"""Generate a realistic MOCK dataset of journeys to Goa for Dec 20-31 (CONTRACTS.md §2 Option, §7.1 hub airports).

The schedules, prices and delay parameters are synthetic but shaped on real patterns:
flights are fast and pricey, Konkan-route trains are cheap and long, overnight buses are cheapest,
and journeys starting in North India (Delhi) carry the highest winter fog risk.
v1.1 adds MOCK flights to Goa from the hub airports in shared/contracts/hubs.json (BDQ, BBI, VGA, HBX; BOM already
has flights) so a traveller can get off a late train at a hub and fly. Say in the writeup that this dataset is mocked.

Usage:
  python tools/mockdata/make_mock_data.py                       # writes tools/mockdata/data/options.json
  python tools/mockdata/make_mock_data.py --out /tmp/o.json --seed 2026
  python tools/mockdata/make_mock_data.py --out -               # JSON to stdout
Every run validates the dataset against the Option contract and exits non-zero if it is invalid.
"""
import argparse
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = REPO / "shared" / "contracts"
DEFAULT_OUT = REPO / "tools" / "mockdata" / "data" / "options.json"
DEFAULT_SEED = 2026
IST = timezone(timedelta(hours=5, minutes=30))
DAYS = range(20, 32)

# origin: (fog exposure 0..1, [(mode, depart_hours, duration_h, base_price, overnight)])
ROUTES = {
    "DEL": (0.9, [("flight", 6.5, 2.6, 6800, False), ("flight", 11.0, 2.6, 7400, False), ("flight", 18.2, 2.6, 8100, False),
                  ("train", 10.9, 26.5, 2400, True), ("train", 21.3, 27.8, 1900, True)]),
    "CCU": (0.5, [("flight", 7.4, 2.8, 7600, False), ("flight", 15.1, 2.8, 6900, False),
                  ("train", 13.2, 38.0, 2100, True)]),
    "BOM": (0.1, [("flight", 7.0, 1.3, 4200, False), ("flight", 17.5, 1.3, 4900, False),
                  ("train", 5.3, 9.5, 900, False), ("train", 23.0, 11.0, 750, True), ("bus", 21.0, 12.0, 1300, True)]),
    "BLR": (0.1, [("flight", 8.2, 1.2, 4600, False), ("flight", 19.0, 1.2, 5200, False),
                  ("train", 20.5, 12.5, 850, True), ("bus", 21.5, 10.5, 1200, True), ("bus", 9.0, 11.0, 1100, False)]),
    "HYD": (0.2, [("flight", 9.1, 1.4, 4800, False), ("flight", 16.4, 1.4, 5600, False),
                  ("train", 18.0, 16.5, 950, True), ("bus", 19.5, 13.0, 1400, True)]),
    "MAA": (0.15, [("flight", 7.8, 1.6, 5100, False), ("flight", 14.6, 1.6, 5900, False),
                   ("train", 14.5, 19.0, 1100, True), ("bus", 17.0, 16.0, 1600, True)]),
}

# Hyderabad daytime bus, deliberately NOT affordable under INR 1,600 (or 1,840 = budget+15%): Sana (noOvernight,
# budget 1,600) stays blocked, so "accept one overnight journey" is the only unlocking offer (reproducible demo).
HYD_DAY_BUS = ("bus", 7.0, 12.5, 2300, False)

# Hub-airport flights to Goa: airport -> [(depart "HH:MM" IST, duration minutes, base price)].
# 1h10-1h40, INR 4,000-7,500 base. BDQ has two afternoon/evening departures every day (15:30, 18:40) for the
# Vadodara reroute demo.
HUB_FLIGHTS = {
    "BDQ": [("09:40", 80, 5200), ("15:30", 80, 5400), ("18:40", 75, 4900)],
    "BBI": [("08:30", 95, 6400), ("16:10", 95, 5900)],
    "VGA": [("10:10", 90, 5600), ("17:25", 90, 5100)],
    "HBX": [("11:00", 70, 4300), ("19:10", 70, 4700)],
}
ZONE_FOG = {"high": 0.9, "medium": 0.5, "low": 0.1}

BASE_RISK = {  # lognormal on minutes of delay; pCancel per journey
    "flight": {"mu": 2.6, "sigma": 0.8, "pCancel": 0.01},
    "train": {"mu": 3.4, "sigma": 0.9, "pCancel": 0.01},
    "bus": {"mu": 3.0, "sigma": 0.7, "pCancel": 0.005},
}
ARRIVAL_POINT = {"flight": "GOI/GOX airport", "train": "Madgaon station", "bus": "Panaji bus stand"}


def peak_multiplier(day: datetime) -> float:
    # Prices climb towards Christmas and New Year's Eve.
    return {24: 1.35, 25: 1.2, 30: 1.45, 31: 1.6}.get(day.day, 1.0 + 0.03 * max(0, day.day - 20))


def risk_from_fog(fog: float, mode: str, depart_hour: float) -> dict:
    r = dict(BASE_RISK[mode])
    early = 5 <= depart_hour % 24 <= 10
    if mode == "train":
        r["mu"] += 1.8 * fog
        r["pCancel"] += 0.04 * fog
    if mode == "flight" and early:
        r["mu"] += 1.2 * fog
        r["pCancel"] += 0.06 * fog
    if mode == "bus":
        r["mu"] += 0.6 * fog
    r["fogExposure"] = fog
    return {k: round(v, 3) for k, v in r.items()}


def risk_for(origin: str, mode: str, depart_hour: float) -> dict:
    return risk_from_fog(ROUTES[origin][0], mode, depart_hour)


def _option(option_id, origin, mode, depart, dur_h, price, overnight, seats, risk) -> dict:
    arrive = depart + timedelta(hours=dur_h)
    return {
        "optionId": option_id, "origin": origin, "destination": "GOA", "mode": mode,
        "depart": int(depart.timestamp()), "arrive": int(arrive.timestamp()),
        "departLocal": depart.isoformat(), "arriveLocal": arrive.isoformat(),
        "duration": int(arrive.timestamp()) - int(depart.timestamp()), "price": int(price), "overnight": overnight,
        "arrivalPoint": ARRIVAL_POINT[mode], "seatsLeft": seats, "risk": risk,
    }


def load_hubs() -> dict:
    return json.loads((CONTRACTS / "hubs.json").read_text(encoding="utf-8"))


def generate(seed: int = DEFAULT_SEED) -> list[dict]:
    rng = random.Random(seed)                    # city routes: same draws, same data as v1 for the same seed
    out = []
    for d in DAYS:
        day = datetime(2026, 12, d, tzinfo=IST)
        for origin, (_, legs) in ROUTES.items():
            for i, (mode, dep_h, dur_h, price, overnight) in enumerate(legs):
                p = round(price * peak_multiplier(day) * rng.uniform(0.92, 1.1), -1)
                out.append(_option(f"{origin}-{mode}-{d}-{i}", origin, mode, day + timedelta(hours=dep_h), dur_h, p,
                                   overnight, rng.randint(0, 40), risk_for(origin, mode, dep_h)))

    extra = random.Random(seed + 1)              # v1.1 additions: separate RNG so the city data above is unchanged
    hub_zone = {h["airport"]: h["fogZone"] for route in load_hubs()["routes"].values() for h in route if h["airport"]}
    for d in DAYS:
        day = datetime(2026, 12, d, tzinfo=IST)
        mode, dep_h, dur_h, price, overnight = HYD_DAY_BUS
        p = round(price * peak_multiplier(day) * extra.uniform(0.95, 1.1), -1)
        out.append(_option(f"HYD-bus-{d}-{len(ROUTES['HYD'][1])}", "HYD", mode, day + timedelta(hours=dep_h), dur_h,
                           p, overnight, extra.randint(0, 40), risk_for("HYD", mode, dep_h)))
        for airport, flights in HUB_FLIGHTS.items():
            fog = ZONE_FOG[hub_zone.get(airport, "low")]
            for i, (hhmm, dur_min, price) in enumerate(flights):
                dep_h = int(hhmm[:2]) + int(hhmm[3:]) / 60
                dur_h = dur_min / 60
                p = round(price * peak_multiplier(day) * extra.uniform(0.92, 1.1), -1)
                seats = extra.randint(3, 40) if 14 <= dep_h <= 20 else extra.randint(0, 40)   # demo flights bookable
                out.append(_option(f"{airport}-flight-{d}-{i}", airport, "flight", day + timedelta(hours=dep_h),
                                   dur_h, p, False, seats, risk_from_fog(fog, "flight", dep_h)))
    return out


def validate(options: list[dict]) -> None:
    """Check every option against CONTRACTS.md §2 Option (+ §7.1 hub airports as origin). Raises ValueError."""
    cities = set(json.loads((CONTRACTS / "cities.json").read_text(encoding="utf-8")))
    airports = {h["airport"] for route in load_hubs()["routes"].values() for h in route if h["airport"]}
    int_fields = ("depart", "arrive", "duration", "price", "seatsLeft")
    str_fields = ("optionId", "origin", "destination", "mode", "departLocal", "arriveLocal", "arrivalPoint")
    errors, ids = [], set()
    for o in options:
        oid = o.get("optionId", "?")
        missing = [k for k in int_fields + str_fields + ("overnight", "risk") if k not in o]
        if missing:
            errors.append(f"{oid}: missing {missing}")
            continue
        if oid in ids:
            errors.append(f"{oid}: duplicate optionId")
        ids.add(oid)
        for k in int_fields:
            if isinstance(o[k], bool) or not isinstance(o[k], int):
                errors.append(f"{oid}: {k} must be an integer")
        for k in str_fields:
            if not isinstance(o[k], str) or not o[k]:
                errors.append(f"{oid}: {k} must be a non-empty string")
        if not isinstance(o["overnight"], bool):
            errors.append(f"{oid}: overnight must be a boolean")
        if o["origin"] not in cities | airports:
            errors.append(f"{oid}: origin {o['origin']!r} is neither a CityCode nor a hub airport")
        if o["destination"] != "GOA":
            errors.append(f"{oid}: destination must be GOA")
        if o["mode"] not in ("flight", "train", "bus"):
            errors.append(f"{oid}: unknown mode {o['mode']!r}")
        if o["arrive"] <= o["depart"]:
            errors.append(f"{oid}: arrive must be after depart")
        if o["duration"] != o["arrive"] - o["depart"]:
            errors.append(f"{oid}: duration != arrive - depart")
        if o["price"] <= 0 or o["seatsLeft"] < 0:
            errors.append(f"{oid}: price must be > 0 and seatsLeft >= 0")
        r = o["risk"] if isinstance(o["risk"], dict) else {}
        for k in ("mu", "sigma", "pCancel", "fogExposure"):
            if not isinstance(r.get(k), (int, float)) or isinstance(r.get(k), bool):
                errors.append(f"{oid}: risk.{k} must be a number")
        if isinstance(r.get("pCancel"), (int, float)) and not 0 <= r["pCancel"] <= 1:
            errors.append(f"{oid}: risk.pCancel must be within 0..1")
        if isinstance(r.get("sigma"), (int, float)) and r["sigma"] <= 0:
            errors.append(f"{oid}: risk.sigma must be > 0")
    if errors:
        raise ValueError(f"{len(errors)} invalid option(s):\n  " + "\n  ".join(errors[:20]))


def main(argv=None):
    """argv=None keeps the v1 behaviour for imports and tests (generate, validate, JSON to stdout)."""
    if argv is None:
        options = generate()
        validate(options)
        print(json.dumps(options, indent=1))
        return options
    ap = argparse.ArgumentParser(description="Generate the MOCK options dataset (validated).")
    ap.add_argument("--out", default=None,
                    help=f"output file, or '-' for stdout (default: {DEFAULT_OUT.relative_to(REPO)}, "
                         "or stdout when stdout is redirected, so 'make_mock_data.py > file' keeps working)")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = ap.parse_args(argv)
    if args.out is None:
        args.out = str(DEFAULT_OUT) if sys.stdout.isatty() else "-"
    options = generate(args.seed)
    try:
        validate(options)
    except ValueError as e:
        sys.exit(f"validation failed: {e}")
    text = json.dumps(options, indent=1)
    if args.out == "-":
        print(text)
    else:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {len(options)} options to {args.out}", file=sys.stderr)
    return options


if __name__ == "__main__":
    main(sys.argv[1:])
