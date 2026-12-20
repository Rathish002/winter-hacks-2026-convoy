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


# ================================================================== realistic dataset (v2)
# Trains: REAL Indian Railways trains to Goa (numbers, names, stations, departure/arrival times, day offsets, route
# distance) from datameet/railways (CC0, https://github.com/datameet/railways, a public snapshot from ~2016-17, so
# timings may have changed). What datameet does NOT have and we ESTIMATE: running days (daily unless the name says
# weekly/bi-weekly), fares (distance-based class fares shaped on Indian Railways' published structure) and seats.
# Flights and buses: MOCK but realistic (real Goa airports GOI/GOX, typical durations, schedule banks, fare levels).
RAIL_CACHE = REPO / "tools" / "mockdata" / "data" / "rail_goa.json"
DATAMEET_RAW = "https://raw.githubusercontent.com/datameet/railways/master/"
GOA_STATIONS = ("MAO", "VSG", "KRMI", "THVM", "PERN", "CNO", "SVM")      # preferred arrival stop first
CITY_STATIONS = {
    "DEL": ("NDLS", "NZM", "DLI", "DEE", "DSA", "ANVT", "DEC"),
    "CCU": ("HWH", "SDAH", "KOAA", "SHM", "SRC"),
    "BOM": ("CSTM", "CSMT", "LTT", "BCT", "DR", "TNA", "PNVL", "BDTS", "DDR"),
    "BLR": ("SBC", "YPR", "KSR", "BNC", "BNCE", "KJM", "BAND", "YNK"),
    "HYD": ("SC", "HYB", "KCG", "LPI", "BMT"),
    "MAA": ("MAS", "MS", "MSB", "TBM", "PER", "MMC"),
}
# Fare per class: (fixed charges INR, INR per km) - shaped on Indian Railways base fare + reservation + superfast
# charges; premium trains (Rajdhani/Duronto) include catering. ESTIMATES, not official fares.
CLASS_FARE = {"SL": (140, 0.44), "3A": (380, 1.08), "2A": (560, 1.56), "CC": (120, 0.78)}
PREMIUM_TYPES = ("Raj", "Dur")


def _haversine_km(a, b) -> float:
    import math
    (lon1, lat1), (lon2, lat2) = a, b
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def _minutes(hhmmss: str) -> int | None:
    try:
        h, m = hhmmss.split(":")[:2]
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def extract_goa_trains(sched: list[dict], trains: dict, coords: dict) -> list[dict]:
    """Real trains that stop in one of our 6 cities and later in Goa -> compact records (one per train and city)."""
    from collections import defaultdict
    by_train = defaultdict(list)
    for s in sched:
        by_train[s["train_number"]].append(s)
    out, seen = [], set()
    for number, stops in sorted(by_train.items()):
        base = number.split("-")[0]                                    # "12780-Slip" -> "12780"
        stops.sort(key=lambda s: s["id"])
        codes = [s["station_code"] for s in stops]
        for city, stations in CITY_STATIONS.items():
            if (base, city) in seen:
                continue
            oi = next((i for i, c in enumerate(codes) if c in stations and _minutes(stops[i]["departure"]) is not None
                       and stops[i].get("day")), None)
            if oi is None:
                continue
            goa = [i for i, c in enumerate(codes) if i > oi and c in GOA_STATIONS and _minutes(stops[i]["arrival"]) is not None]
            if not goa:
                continue
            gi = min(goa, key=lambda i: (GOA_STATIONS.index(codes[i]), i))
            o, g = stops[oi], stops[gi]
            dur = (int(g["day"]) - int(o["day"])) * 1440 + _minutes(g["arrival"]) - _minutes(o["departure"])
            if dur <= 0:
                continue
            km = sum(_haversine_km(coords[codes[i]], coords[codes[i + 1]]) for i in range(oi, gi)
                     if codes[i] in coords and codes[i + 1] in coords) * 1.1
            props = trains.get(number) or trains.get(base) or {}
            classes = [c for c, flag in (("SL", "sleeper"), ("3A", "third_ac"), ("2A", "second_ac"), ("CC", "chair_car"))
                       if props.get(flag)] or ["SL", "3A"]
            name = stops[0]["train_name"].replace(" Slip", "").replace("Slip2", "").strip()
            runs = 1 if "weekly" in name.lower() and "bi" not in name.lower() else 2 if "bi-weekly" in name.lower() or \
                "biweekly" in name.lower() else 3 if "tri" in name.lower().split() else 7
            out.append({"number": base, "name": name, "type": props.get("type", ""), "city": city,
                        "fromCode": o["station_code"], "fromName": o["station_name"].title(),
                        "depart": o["departure"][:5], "toCode": g["station_code"], "toName": g["station_name"].title(),
                        "durationMin": dur, "distanceKm": int(round(km)), "classes": classes, "runsPerWeek": runs})
            seen.add((base, city))
    return out


def fetch_rail(out: Path = RAIL_CACHE) -> list[dict]:
    """Download datameet/railways (~100 MB, CC0) and write the small Goa extract that generate_realistic() reads."""
    import urllib.request
    print(f"downloading {DATAMEET_RAW} (schedules.json is ~82 MB)...", file=sys.stderr)
    get = lambda f: json.loads(urllib.request.urlopen(DATAMEET_RAW + f, timeout=300).read())   # noqa: E731
    sched = get("schedules.json")
    trains = {f["properties"]["number"]: f["properties"] for f in get("trains.json")["features"]}
    coords = {f["properties"]["code"]: f["geometry"]["coordinates"] for f in get("stations.json")["features"]
              if f.get("geometry")}
    records = extract_goa_trains(sched, trains, coords)
    out.write_text(json.dumps({"_source": "datameet/railways (CC0) https://github.com/datameet/railways - real train "
                                          "numbers, stations and times (public snapshot ~2016-17). Running days, fares "
                                          "and seats are ESTIMATED by make_mock_data.py.",
                               "_fetched": datetime.now(IST).date().isoformat(), "trains": records}, indent=1),
                   encoding="utf-8")
    print(f"wrote {len(records)} real train records to {out}", file=sys.stderr)
    return records


def train_fare(cls: str, km: int, train_type: str) -> int:
    fixed, per_km = CLASS_FARE[cls]
    fare = fixed + per_km * km
    if train_type in PREMIUM_TYPES:
        fare *= 1.3
    return int(round(fare, -1))


def _runs_on(train: dict, day: datetime) -> bool:
    n = train["runsPerWeek"]
    if n >= 7:
        return True
    start = int(train["number"]) % 7                                   # deterministic, ESTIMATED weekdays
    return day.weekday() in {(start + k * (7 // n)) % 7 for k in range(n)}


def _overnight(depart: datetime, minutes: int) -> bool:
    t, end = depart, depart + timedelta(minutes=minutes)
    while t < end:
        if 0 <= t.hour < 5:
            return True
        t += timedelta(minutes=30)
    return False


# Realistic MOCK flights: origin -> (block minutes, base fare INR, departure times IST). Arrival airport alternates
# between Goa Dabolim (GOI) and Mopa (GOX).
REAL_FLIGHTS = {
    "DEL": (155, 6300, ["05:40", "06:55", "08:20", "10:05", "12:30", "14:45", "16:50", "18:25", "20:10"]),
    "CCU": (170, 7100, ["06:10", "09:35", "14:20", "19:05"]),
    "BOM": (75, 3700, ["05:55", "07:10", "08:45", "10:30", "12:15", "14:05", "15:50", "17:35", "19:20", "21:40"]),
    "BLR": (75, 4000, ["06:05", "07:40", "09:50", "12:10", "15:25", "17:45", "19:55", "22:05"]),
    "HYD": (85, 4300, ["06:30", "09:15", "12:40", "15:55", "18:20", "21:10"]),
    "MAA": (95, 4600, ["06:20", "09:45", "13:30", "17:05", "20:35"]),
}
# Realistic MOCK buses (private AC sleeper / seater + state transport): origin -> [(depart, minutes, base fare, arrival)].
REAL_BUSES = {
    "BOM": [("06:30", 690, 1150, "Mapusa bus stand"), ("17:30", 750, 1450, "Panaji (Kadamba) bus stand"),
            ("19:00", 720, 1650, "Mapusa bus stand"), ("20:15", 735, 1900, "Panaji (Kadamba) bus stand"),
            ("21:00", 720, 1350, "Margao bus stand"), ("22:30", 690, 2200, "Panaji (Kadamba) bus stand")],
    "BLR": [("08:00", 660, 1050, "Margao bus stand"), ("19:30", 630, 1350, "Panaji (Kadamba) bus stand"),
            ("20:45", 615, 1700, "Margao bus stand"), ("21:30", 600, 2100, "Panaji (Kadamba) bus stand"),
            ("22:15", 630, 1250, "Mapusa bus stand")],
    "HYD": [("17:45", 810, 1550, "Panaji (Kadamba) bus stand"), ("19:15", 780, 1850, "Margao bus stand"),
            ("20:30", 795, 2300, "Panaji (Kadamba) bus stand")],
    "MAA": [("15:30", 1020, 1950, "Panaji (Kadamba) bus stand"), ("17:00", 990, 2400, "Margao bus stand")],
}


def _hours(hhmm: str) -> float:
    return int(hhmm[:2]) + int(hhmm[3:5]) / 60


def generate_realistic(seed: int = DEFAULT_SEED, rail: list[dict] | None = None) -> list[dict]:
    """REAL trains (datameet extract) + realistic MOCK flights and buses + the v1.1 hub-airport flights, Dec 20-31."""
    if rail is None:
        rail = json.loads(RAIL_CACHE.read_text(encoding="utf-8"))["trains"]
    rng = random.Random(seed)
    out = []
    for d in DAYS:
        day = datetime(2026, 12, d, tzinfo=IST)
        peak = peak_multiplier(day)
        holiday = d in (24, 25, 30, 31)
        for t in rail:
            if not _runs_on(t, day):
                continue
            dep = day + timedelta(hours=_hours(t["depart"]))
            fog = ROUTES[t["city"]][0]
            risk = risk_from_fog(fog, "train", _hours(t["depart"]))
            risk["mu"] = round(risk["mu"] + 0.25 * t["durationMin"] / 1440, 3)        # longer journeys run later
            for cls in t["classes"]:
                seats = 0 if rng.random() < (0.35 if holiday else 0.15) else rng.randint(1, 60)   # 0 = waitlisted
                o = _option(f"{t['city']}-train-{d}-{t['number']}-{cls}", t["city"], "train", dep,
                            t["durationMin"] / 60, train_fare(cls, t["distanceKm"], t["type"]),
                            _overnight(dep, t["durationMin"]), seats, risk)
                o["arrivalPoint"] = f"{t['toName']} station"
                out.append(o)
        for origin, (minutes, base, times) in REAL_FLIGHTS.items():
            for i, hhmm in enumerate(times):
                h = _hours(hhmm)
                tod = 0.85 if h < 7 else 1.15 if 17 <= h <= 21 else 1.0
                price = round(base * peak * tod * rng.uniform(0.88, 1.18), -1)
                o = _option(f"{origin}-flight-{d}-{i}", origin, "flight", day + timedelta(hours=h), minutes / 60, price,
                            False, rng.randint(0, 9) if holiday else rng.randint(2, 60), risk_for(origin, "flight", h))
                o["arrivalPoint"] = "Goa Dabolim airport (GOI)" if i % 2 == 0 else "Goa Mopa airport (GOX)"
                out.append(o)
        for origin, buses in REAL_BUSES.items():
            for i, (hhmm, minutes, base, arrival) in enumerate(buses):
                dep = day + timedelta(hours=_hours(hhmm))
                price = round(base * (1 + (peak - 1) * 0.7) * rng.uniform(0.9, 1.15), -1)
                o = _option(f"{origin}-bus-{d}-{i}", origin, "bus", dep, minutes / 60, price, _overnight(dep, minutes),
                            rng.randint(0, 30), risk_for(origin, "bus", _hours(hhmm)))
                o["arrivalPoint"] = arrival
                out.append(o)
    hub = random.Random(seed + 1)                                  # same hub-airport flights as v1.1 (reroute demo)
    hub_zone = {h["airport"]: h["fogZone"] for route in load_hubs()["routes"].values() for h in route if h["airport"]}
    for d in DAYS:
        day = datetime(2026, 12, d, tzinfo=IST)
        for airport, flights in HUB_FLIGHTS.items():
            for i, (hhmm, dur_min, price) in enumerate(flights):
                dep_h = _hours(hhmm)
                p = round(price * peak_multiplier(day) * hub.uniform(0.92, 1.1), -1)
                out.append(_option(f"{airport}-flight-{d}-{i}", airport, "flight", day + timedelta(hours=dep_h),
                                   dur_min / 60, p, False, hub.randint(3, 40), risk_from_fog(ZONE_FOG[hub_zone.get(airport, "low")], "flight", dep_h)))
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
    ap.add_argument("--realistic", action="store_true",
                    help="REAL trains (datameet extract in data/rail_goa.json) + realistic mock flights/buses")
    ap.add_argument("--fetch-rail", action="store_true",
                    help="re-download datameet/railways (~100 MB) and rebuild data/rail_goa.json first")
    args = ap.parse_args(argv)
    if args.out is None:
        args.out = str(DEFAULT_OUT) if sys.stdout.isatty() else "-"
    if args.fetch_rail:
        fetch_rail()
    options = generate_realistic(args.seed) if args.realistic or args.fetch_rail else generate(args.seed)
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
