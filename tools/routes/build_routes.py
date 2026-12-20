"""Build data/routes.json: the stops each journey passes on its way to Goa, from public data (live mode).

  trains  : REAL stations and timetable from datameet/railways (CC0): every station between the train's city stop and
            its Goa stop, sampled so stops are >= MIN_GAP of the journey apart. progress = scheduled minutes from
            departure / total minutes, so it follows the real timetable (slow ghats, long halts).
  buses   : REAL road route from the OSRM routing API (OpenStreetMap data, ODbL) city -> Panaji, sampled every
            1/BUS_SAMPLES of the road distance; each point is named after the nearest datameet station.
  flights : the departure airport (fog there at take-off is what delays a flight); Goa is the destination.

Every stop gets the fields engine.forecast_arrival / reroute_options read (hubs.json shape, CONTRACTS.md §7.1):
code, name, lat, lon, progress, airport, metarIcao, roadKmToGoa, transferMinToAirport, fogZone.
fogZone is a HEURISTIC from latitude (the Indo-Gangetic plain fog belt): >= 24 N high, 20-24 N medium, else low;
it is only used when no live fog is available.

Route keys: "train:<number>:<CITY>" (the same train boarded in another city passes other stops), "bus:<CITY>",
"flight:<CITY>". Demo mode ignores this file and uses hubs.json.

Usage:  python tools/routes/build_routes.py            (downloads datameet ~100 MB once into tools/routes/.cache)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = HERE / ".cache"
RAIL = REPO / "tools" / "mockdata" / "data" / "rail_goa.json"
OUT = REPO / "tools" / "mockdata" / "data" / "routes.json"
DATAMEET_RAW = "https://raw.githubusercontent.com/datameet/railways/master/"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving/"
USER_AGENT = "converge-hackathon-route-builder"
IST = timezone(timedelta(hours=5, minutes=30))

MIN_GAP = 0.07            # keep a train stop only if it is >= 7% of the journey after the previous kept stop
MAX_STOPS = 14
MAJOR_STATION_TRAINS = 40 # a station where >= this many trains HALT counts as a town (used to name bus points)
BUS_SAMPLES = 8           # bus route points at 1/8, 2/8, ... 7/8 of the road distance
NAME_RADIUS_KM = 60       # a bus point takes the name of the nearest station within this distance
AIRPORT_RADIUS_KM = 40    # a stop "has" an airport within this distance (used for get-off-and-fly reroutes)
ROAD_FACTOR = 1.25        # straight line -> road km

CITY = {   # origin coordinates (city centre / main station) and the city's airport
    "DEL": (28.64, 77.22, "DEL"), "CCU": (22.58, 88.34, "CCU"), "BOM": (18.94, 72.84, "BOM"),
    "BLR": (12.98, 77.57, "BLR"), "HYD": (17.43, 78.50, "HYD"), "MAA": (13.08, 80.28, "MAA"),
}
GOA_TRAIN = (15.27, 73.96)     # Madgaon
GOA_BUS = (15.49, 73.83)       # Panaji (Kadamba) bus stand
GOA_AIR = (15.38, 73.83)       # Dabolim (GOI)

# IATA -> (ICAO, lat, lon). Approximate coordinates of Indian airports near the Goa routes; ICAO codes are used for
# METAR (aviationweather.gov). Small airports may publish no METAR: the monitor then falls back to Open-Meteo.
AIRPORTS = {
    "DEL": ("VIDP", 28.556, 77.100), "JAI": ("VIJP", 26.824, 75.812), "AMD": ("VAAH", 23.077, 72.635),
    "BDQ": ("VABO", 22.336, 73.226), "STV": ("VASU", 21.114, 72.742), "BOM": ("VABB", 19.089, 72.868),
    "PNQ": ("VAPO", 18.582, 73.920), "KLH": ("VAKP", 16.665, 74.289), "IXG": ("VOBM", 15.859, 74.618),
    "HBX": ("VOHB", 15.362, 75.085), "BLR": ("VOBL", 13.199, 77.706), "HYD": ("VOHS", 17.240, 78.429),
    "MAA": ("VOMM", 12.990, 80.169), "CCU": ("VECC", 22.654, 88.447), "NAG": ("VANP", 21.092, 79.047),
    "BHO": ("VABP", 23.287, 77.337), "IDR": ("VAID", 22.722, 75.801), "RPR": ("VERP", 21.180, 81.739),
    "BBI": ("VEBS", 20.244, 85.818), "IXR": ("VERC", 23.314, 85.321), "GWL": ("VIGR", 26.293, 78.228),
    "AGR": ("VIAG", 27.156, 77.961), "UDR": ("VAUD", 24.618, 73.896), "MYQ": ("VOMY", 12.230, 76.656),
    "IXE": ("VOML", 12.961, 74.890), "VGA": ("VOBZ", 16.530, 80.797), "VTZ": ("VOVZ", 17.721, 83.224),
    "TIR": ("VOTP", 13.632, 79.543), "SAG": ("VASD", 19.688, 74.378), "GOI": ("VOGO", 15.381, 73.831),
}


# ------------------------------------------------------------------------------------------------ pure helpers
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def fog_zone(lat: float) -> str:
    return "high" if lat >= 24 else "medium" if lat >= 20 else "low"


def nearest_airport(lat: float, lon: float, radius_km: float = AIRPORT_RADIUS_KM) -> tuple[str, str, float] | None:
    """(IATA, ICAO, km) of the closest airport within radius, ignoring Goa itself."""
    best = None
    for iata, (icao, alat, alon) in AIRPORTS.items():
        if iata == "GOI":
            continue
        d = haversine_km(lat, lon, alat, alon)
        if d <= radius_km and (best is None or d < best[2]):
            best = (iata, icao, d)
    return best


def make_stop(code: str, name: str, lat: float, lon: float, progress: float) -> dict:
    ap = nearest_airport(lat, lon)
    return {"code": code, "name": name, "lat": round(lat, 4), "lon": round(lon, 4), "progress": round(progress, 3),
            "airport": ap[0] if ap else None, "metarIcao": ap[1] if ap else None,
            "roadKmToGoa": int(round(haversine_km(lat, lon, *GOA_TRAIN) * ROAD_FACTOR)),
            "transferMinToAirport": int(60 + ap[2] * 2) if ap else None, "fogZone": fog_zone(lat)}


def _minutes(hhmmss) -> int | None:
    try:
        h, m = str(hhmmss).split(":")[:2]
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def is_halt(row: dict) -> bool:
    """datameet lists timing points the train runs through with arrival == departure (or None); a halt differs."""
    a, d = row.get("arrival"), row.get("departure")
    return bool(a) and bool(d) and a != "None" and d != "None" and a != d


def train_stops(stops: list[dict], coords: dict, from_code: str, to_code: str, duration_min: int) -> list[dict]:
    """datameet schedule rows of one train (sorted) -> its real halts between the city stop and the Goa stop,
    sampled so consecutive stops are >= MIN_GAP of the journey apart."""
    codes = [s["station_code"] for s in stops]
    if from_code not in codes or to_code not in codes:
        return []
    oi, gi = codes.index(from_code), max(i for i, c in enumerate(codes) if c == to_code)
    o = stops[oi]
    middle = [s for s in stops[oi + 1:gi] if is_halt(s)]
    t0 = int(o.get("day") or 1) * 1440 + (_minutes(o.get("departure")) or 0)
    out, last = [], 0.0
    for s in middle:
        t = _minutes(s.get("arrival")) or _minutes(s.get("departure"))
        if t is None or s["station_code"] not in coords:
            continue
        progress = (int(s.get("day") or 1) * 1440 + t - t0) / duration_min
        if not 0 < progress < 0.97 or progress - last < MIN_GAP:
            continue
        lon, lat = coords[s["station_code"]]
        name = str(s.get("station_name") or s["station_code"]).title().removesuffix(" Jn").removesuffix(" Junction")
        out.append(make_stop(s["station_code"], name, lat, lon, progress))
        last = progress
    if len(out) > MAX_STOPS:                                     # thin evenly, keep the order
        step = len(out) / MAX_STOPS
        out = [out[int(i * step)] for i in range(MAX_STOPS)]
    return out


def sample_line(coords_lonlat: list[list[float]], n: int) -> list[tuple[float, float, float]]:
    """Points at 1/n .. (n-1)/n of a polyline's length -> [(lat, lon, fraction)]."""
    seg = [haversine_km(a[1], a[0], b[1], b[0]) for a, b in zip(coords_lonlat, coords_lonlat[1:])]
    total = sum(seg)
    if total <= 0:
        return []
    out, acc, i = [], 0.0, 0
    for k in range(1, n):
        target = total * k / n
        while i < len(seg) - 1 and acc + seg[i] < target:
            acc += seg[i]
            i += 1
        f = (target - acc) / seg[i] if seg[i] else 0.0
        a, b = coords_lonlat[i], coords_lonlat[i + 1]
        out.append((a[1] + (b[1] - a[1]) * f, a[0] + (b[0] - a[0]) * f, k / n))
    return out


def name_point(lat: float, lon: float, stations: list[tuple[str, str, float, float]]) -> tuple[str, str]:
    best = min(stations, key=lambda s: haversine_km(lat, lon, s[2], s[3]), default=None)
    if best and haversine_km(lat, lon, best[2], best[3]) <= NAME_RADIUS_KM:
        return best[0], best[1]
    return f"PT{lat:.1f}_{lon:.1f}", f"Highway near {lat:.1f}°N {lon:.1f}°E"


def bus_stops(geometry: list[list[float]], stations) -> list[dict]:
    out, seen = [], set()
    for lat, lon, frac in sample_line(geometry, BUS_SAMPLES):
        code, name = name_point(lat, lon, stations)
        if code in seen:
            continue
        seen.add(code)
        out.append(make_stop(code, name, lat, lon, frac))
    return out


def flight_stops(city: str) -> list[dict]:
    iata = CITY[city][2]
    icao, lat, lon = AIRPORTS[iata]
    stop = make_stop(iata, f"{iata} airport", lat, lon, 0.02)
    stop.update({"airport": iata, "metarIcao": icao, "transferMinToAirport": 0})
    return [stop]


# ------------------------------------------------------------------------------------------------ network
def _get_json(url: str, timeout: int = 300):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def datameet(name: str):
    CACHE.mkdir(exist_ok=True)
    path = CACHE / name
    if not path.exists():
        print(f"downloading {DATAMEET_RAW}{name} ...", file=sys.stderr)
        path.write_bytes(urllib.request.urlopen(DATAMEET_RAW + name, timeout=600).read())
    return json.loads(path.read_text(encoding="utf-8"))


def osrm_route(a: tuple[float, float], b: tuple[float, float]) -> list[list[float]]:
    url = f"{OSRM_URL}{a[1]},{a[0]};{b[1]},{b[0]}?overview=full&geometries=geojson"
    body = _get_json(url, timeout=60)
    return body["routes"][0]["geometry"]["coordinates"]


def build() -> dict:
    from collections import defaultdict
    rail = json.loads(RAIL.read_text(encoding="utf-8"))["trains"]
    sched = datameet("schedules.json")
    from collections import Counter
    halts = Counter(s["station_code"] for s in sched if is_halt(s))
    major = {c for c, n in halts.items() if n >= MAJOR_STATION_TRAINS}
    stations_geo = datameet("stations.json")["features"]
    coords = {f["properties"]["code"]: f["geometry"]["coordinates"] for f in stations_geo if f.get("geometry")}
    gazetteer = [(f["properties"]["code"], str(f["properties"].get("name") or f["properties"]["code"]).title()
                  .removesuffix(" Jn").removesuffix(" Junction"),
                  f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0])
                 for f in stations_geo if f.get("geometry") and f["properties"]["code"] in major]
    by_train = defaultdict(list)
    for s in sched:
        by_train[s["train_number"].split("-")[0]].append(s)
    for rows in by_train.values():
        rows.sort(key=lambda s: s["id"])

    routes: dict[str, list[dict]] = {}
    for t in rail:
        stops = train_stops(by_train.get(t["number"], []), coords, t["fromCode"], t["toCode"], t["durationMin"])
        if stops:
            routes[f"train:{t['number']}:{t['city']}"] = stops
    for city, (lat, lon, _) in CITY.items():
        try:
            routes[f"bus:{city}"] = bus_stops(osrm_route((lat, lon), GOA_BUS), gazetteer)
            time.sleep(1.1)                                   # OSRM demo server: be polite, ~1 request / s
        except Exception as exc:                              # noqa: BLE001 - no bus route -> monitor drift fallback
            print(f"OSRM failed for {city}: {exc!r}", file=sys.stderr)
        routes[f"flight:{city}"] = flight_stops(city)
    return {"_source": "Stops along each route. Trains: datameet/railways (CC0) real stations and timetable. Buses: "
                       "OSRM road route (OpenStreetMap contributors, ODbL), points named after the nearest station. "
                       "Flights: departure airport. fogZone is a latitude heuristic. Built by tools/routes/build_routes.py.",
            "_built": datetime.now(IST).date().isoformat(), "routes": routes}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    doc = build()
    args.out.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    n = {k: sum(1 for r in doc["routes"] if r.startswith(k)) for k in ("train:", "bus:", "flight:")}
    print(f"wrote {args.out} ({n})", file=sys.stderr)


if __name__ == "__main__":
    main()
