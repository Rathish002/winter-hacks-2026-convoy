"""Where journeys come from: REAL APIs first, the bundled dataset only as a fallback.

  flights : SerpApi Google Flights API (real schedules and fares) for each origin airport and IST day the group needs.
            Used when the key is configured (SSM SecureString named by FLIGHTS_API_KEY_PARAM) and the call returns
            flights; otherwise the dataset's MOCK flights for that origin and day are used instead.
  trains  : the dataset (data/options.json): REAL timetables from datameet/railways (2016-17 snapshot), estimated fares.
            India has no public train schedule / fare / running-status API.
  buses   : the dataset: MOCK (no public bus API).
Fog (Open-Meteo), GPS (the traveller's phone) and routes (datameet + OSRM) are real already; see fog.py.

Every option gets `source` (CONTRACTS.md §2, v2.4): "api" | "timetable" | "mock", so the UI can label it.
API answers are cached in S3 (cache/flights/<IATA>-<date>.json, FLIGHT_CACHE_S) and per container, and one run makes
at most MAX_CALLS_PER_RUN calls, to stay inside the API's monthly allowance. Any API failure -> fallback, never a crash.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import boto3

from converge_common import store

IST = timezone(timedelta(hours=5, minutes=30))
SERPAPI_URL = "https://serpapi.com/search.json"
GOA_AIRPORTS = "GOI,GOX"
ARRIVAL_POINT = {"GOI": "Goa Dabolim airport (GOI)", "GOX": "Goa Mopa airport (GOX)"}
FLIGHT_CACHE_S = 6 * 3600
MAX_CALLS_PER_RUN = 12
HTTP_TIMEOUT_S = 8

# Same delay model as the dataset (tools/mockdata BASE_RISK / risk_from_fog): early-morning flights from foggy cities
# carry the fog term. WeatherRisk later swaps the typical fog for the live route fog (fog.refog_risk).
FLIGHT_RISK = {"mu": 2.6, "sigma": 0.8, "pCancel": 0.01}
ORIGIN_FOG = {"DEL": 0.9, "CCU": 0.5, "BOM": 0.1, "BLR": 0.1, "HYD": 0.2, "MAA": 0.15,
              "BDQ": 0.5, "BBI": 0.5, "VGA": 0.1, "HBX": 0.1}
REAL_TRAIN_ID_PARTS = 5          # dataset trains from datameet: "<CITY>-train-<day>-<number>-<class>"

_key_cache: dict[str, str] = {}
_mem_cache: dict[str, tuple[float, list[dict]]] = {}


# ------------------------------------------------------------------ public
def options(origins: set[str] | None, lo: int, hi: int, *, by: str = "arrive", http_get=None,
            api_key: str | None = None) -> list[dict]:
    """Options from `origins` (None = every origin in the dataset) whose `by` time ("arrive" or "depart") is in
    [lo, hi], with seats. Real API flights replace the dataset's flights for each (origin, IST day) they cover."""
    dataset = [label(o) for o in store.load_options()
               if (origins is None or o["origin"] in origins) and lo <= o[by] <= hi and o.get("seatsLeft", 1) > 0]
    key = api_key if api_key is not None else _api_key()
    if not key:
        return dataset
    wanted = sorted(origins if origins is not None else {o["origin"] for o in dataset if o["mode"] == "flight"})
    calls = {"n": 0}
    covered, real = set(), []
    for origin in wanted:
        for day in _ist_days(lo - (6 * 3600 if by == "arrive" else 0), hi):
            got = flights(origin, day, key, http_get=http_get, calls=calls)
            if got:
                covered.add((origin, day))
                real += [o for o in got if lo <= o[by] <= hi]
    kept = [o for o in dataset if not (o["mode"] == "flight" and (o["origin"], _ist_day(o["depart"])) in covered)]
    return kept + real


def label(o: dict) -> dict:
    """Mark where a dataset option comes from (real datameet train timetable vs mock)."""
    if o.get("source"):
        return o
    real_train = o["mode"] == "train" and len(o["optionId"].split("-")) >= REAL_TRAIN_ID_PARTS
    return {**o, "source": "timetable" if real_train else "mock"}


def flights(origin: str, day: str, key: str, *, http_get=None, calls: dict | None = None) -> list[dict]:
    """Real flights origin -> Goa on IST day YYYY-MM-DD as Options ([] when the API has none or fails)."""
    ck = f"{origin}-{day}"
    hit = _mem_cache.get(ck)
    if hit and time.time() - hit[0] < FLIGHT_CACHE_S:
        return hit[1]
    cached = _s3_cache_get(ck)
    if cached is not None:
        _mem_cache[ck] = (time.time(), cached)
        return cached
    if calls is not None:
        if calls["n"] >= MAX_CALLS_PER_RUN:
            return []
        calls["n"] += 1
    try:
        body = (http_get or _http_json)(SERPAPI_URL + "?" + urllib.parse.urlencode({
            "engine": "google_flights", "departure_id": origin, "arrival_id": GOA_AIRPORTS, "outbound_date": day,
            "type": 2, "currency": "INR", "hl": "en", "gl": "in", "api_key": key}))
        got = parse_serpapi(body, origin)
    except Exception as exc:                                       # noqa: BLE001 - fall back to the dataset
        print(json.dumps({"msg": "flights API failed, using dataset", "origin": origin, "day": day,
                          "error": repr(exc)[:200]}))
        return []
    _mem_cache[ck] = (time.time(), got)
    _s3_cache_put(ck, got)
    return got


def parse_serpapi(body: dict, origin: str) -> list[dict]:
    """SerpApi google_flights answer -> Options. Each result is one itinerary (possibly with a connection);
    times are local airport times (all IST here)."""
    out = []
    for i, it in enumerate((body.get("best_flights") or []) + (body.get("other_flights") or [])):
        legs = it.get("flights") or []
        price = it.get("price")
        if not legs or not price:
            continue
        dep = _ist_epoch(legs[0]["departure_airport"]["time"])
        arr = _ist_epoch(legs[-1]["arrival_airport"]["time"])
        dest = legs[-1]["arrival_airport"].get("id", "GOI")
        number = "+".join(str(f.get("flight_number", "")).replace(" ", "") for f in legs) or str(i)
        out.append({
            "optionId": f"{origin}-flight-{_ist_day(dep)[8:]}-{number}",
            "origin": origin, "destination": "GOA", "mode": "flight",
            "depart": dep, "arrive": arr,
            "departLocal": datetime.fromtimestamp(dep, IST).isoformat(),
            "arriveLocal": datetime.fromtimestamp(arr, IST).isoformat(),
            "duration": arr - dep, "price": int(price), "overnight": _ist_day(dep) != _ist_day(arr),
            "arrivalPoint": ARRIVAL_POINT.get(dest, f"Goa airport ({dest})"),
            "seatsLeft": 9,                       # Google Flights shows bookable fares, not seat counts
            "risk": flight_risk(origin, dep), "source": "api",
        })
    return out


def flight_risk(origin: str, depart: int) -> dict:
    fog = ORIGIN_FOG.get(origin, 0.3)
    r = dict(FLIGHT_RISK)
    if 5 <= datetime.fromtimestamp(depart, IST).hour <= 10:
        r["mu"] += 1.2 * fog
        r["pCancel"] += 0.06 * fog
    return {**{k: round(v, 3) for k, v in r.items()}, "fogExposure": fog}


# ------------------------------------------------------------------ helpers
def _api_key() -> str:
    param = os.environ.get("FLIGHTS_API_KEY_PARAM", "")
    if not param:
        return ""
    if param not in _key_cache:
        try:
            res = boto3.client("ssm").get_parameter(Name=param, WithDecryption=True)
            _key_cache[param] = res["Parameter"]["Value"].strip()
        except Exception:                                          # noqa: BLE001 - no key yet -> dataset only
            _key_cache[param] = ""
    return _key_cache[param]


def _http_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as r:   # noqa: S310 - fixed https host
        return json.loads(r.read())


def _ist_epoch(local: str) -> int:
    return int(datetime.strptime(local, "%Y-%m-%d %H:%M").replace(tzinfo=IST).timestamp())


def _ist_day(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, IST).strftime("%Y-%m-%d")


def _ist_days(lo: int, hi: int) -> list[str]:
    days, t = [], datetime.fromtimestamp(lo, IST).replace(hour=0, minute=0, second=0)
    while int(t.timestamp()) <= hi:
        days.append(t.strftime("%Y-%m-%d"))
        t += timedelta(days=1)
    return days


def _s3_cache_get(ck: str) -> list[dict] | None:
    try:
        body = boto3.client("s3").get_object(Bucket=store.bucket(), Key=f"cache/flights/{ck}.json")["Body"].read()
        doc = json.loads(body)
        return doc["options"] if time.time() - doc["fetchedAt"] < FLIGHT_CACHE_S else None
    except Exception:                                              # noqa: BLE001 - no cache yet
        return None


def _s3_cache_put(ck: str, opts: list[dict]) -> None:
    try:
        boto3.client("s3").put_object(Bucket=store.bucket(), Key=f"cache/flights/{ck}.json",
                                      Body=json.dumps({"fetchedAt": int(time.time()), "options": opts}))
    except Exception:                                              # noqa: BLE001 - cache is optional
        pass
