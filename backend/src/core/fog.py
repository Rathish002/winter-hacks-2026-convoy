"""R3+: where the monitor's fog numbers come from (CONTRACTS.md §7.6).

`make_fog_at(mode, hubs, now)` returns the `fog_at(hub_code, epoch) -> (fog 0..1, source)` callable that
`engine.forecast_arrival` / `engine.reroute_options` take. The engine never does I/O; this module does.

  demo : `fogOverride` windows from S3 `data/fog_scenario.json` (IST, repeated every day)       -> source "demo"
  live : (a) METAR (aviationweather.gov) for epochs within 2 h of now at hubs with `metarIcao`   -> "metar"
         (b) Open-Meteo hourly visibility, all hubs of the route in ONE batched call             -> "forecast"
         (c) `fogNightBaseline` from hubs.json (fogZone factor x IST hour factor)                -> "baseline"
Network calls are lazy (made on the first fog_at call that needs them), time out after 4 s, and any failure falls
through to the next source. API results are cached in DynamoDB item `FOGCACHE#<yyyymmddhh>` (TTL 2 h) so the
15-minute monitor runs of many groups share one fetch per hour.
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import boto3

from converge_common import models, store

IST = timezone(timedelta(hours=5, minutes=30))
HOUR = 3600
METAR_HORIZON_S = 2 * HOUR
HTTP_TIMEOUT_S = 4
CACHE_TTL_S = 2 * HOUR
METAR_URL = "https://aviationweather.gov/api/site/metar"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
STATUTE_MILE_M = 1609.344

_hubs_cache: tuple[str, dict] | None = None        # (bucket, hubs.json)
_scenario_cache: tuple[str, dict] | None = None    # (bucket, fog_scenario.json)
_routes_cache: tuple[str, dict | None] | None = None   # (bucket, routes.json or None when it is missing)


# ---------------------------------------------------------------------------------------------------------------
# hubs.json / fog_scenario.json from S3 (cached per container, keyed by bucket so tests can switch buckets)
# ---------------------------------------------------------------------------------------------------------------
def _s3_json(key: str) -> dict:
    body = boto3.client("s3").get_object(Bucket=store.bucket(), Key=key)["Body"].read()
    return json.loads(body)


def load_hubs() -> dict:
    global _hubs_cache
    b = store.bucket()
    if _hubs_cache is None or _hubs_cache[0] != b:
        _hubs_cache = (b, _s3_json("data/hubs.json"))
    return _hubs_cache[1]


def load_scenario() -> dict:
    global _scenario_cache
    b = store.bucket()
    if _scenario_cache is None or _scenario_cache[0] != b:
        _scenario_cache = (b, _s3_json("data/fog_scenario.json"))
    return _scenario_cache[1]


def route_key(journey: dict) -> str:
    return f"{journey.get('origin')}-{journey.get('mode')}"


def route_hubs(hubs_doc: dict, journey: dict) -> list[dict]:
    """Ordered hubs of the journey's route; [] when the route is not mapped (caller uses the no-hubs fallback)."""
    return list((hubs_doc.get("routes") or {}).get(route_key(journey)) or [])


def load_routes() -> dict | None:
    """S3 data/routes.json (built by tools/routes/build_routes.py from datameet timetables + OSRM roads), or None."""
    global _routes_cache
    b = store.bucket()
    if _routes_cache is None or _routes_cache[0] != b:
        try:
            _routes_cache = (b, _s3_json("data/routes.json"))
        except Exception:                               # noqa: BLE001 - not uploaded -> hubs.json routes
            _routes_cache = (b, None)
    return _routes_cache[1]


def live_route_key(journey: dict) -> str:
    """routes.json key: real trains by number + boarding city (optionId "<CITY>-train-<day>-<number>-<class>"),
    buses and flights by city."""
    mode, origin = journey.get("mode"), journey.get("origin")
    parts = str(journey.get("optionId") or "").split("-")
    if mode == "train" and len(parts) >= 4 and parts[3].isdigit():
        return f"train:{parts[3]}:{origin}"
    return f"{mode}:{origin}"


def journey_hubs(journey: dict, hubs_doc: dict | None, mode: str, routes_doc: dict | None = None) -> list[dict]:
    """The stops to forecast fog at. live: the real route from routes.json when it has this journey;
    demo (or no real route): the hand-made hubs.json routes, so the scripted demo story stays the same."""
    if mode == "live":
        routes = routes_doc if routes_doc is not None else load_routes()
        real = ((routes or {}).get("routes") or {}).get(live_route_key(journey))
        if real:
            return list(real)
    return route_hubs(hubs_doc or {}, journey)


def openmeteo_series(points: list[dict], days: int = 16, http_get=None, batch: int = 50) -> dict:
    """Hourly visibility for many points, batched Open-Meteo calls: {code: {hour epoch (str): visibility m}}.
    points: [{"code", "lat", "lon"}]. A failed batch is simply missing (callers fall back to the baseline)."""
    get = http_get or _http_json
    out: dict = {}
    unique = list({p["code"]: p for p in points}.values())
    for i in range(0, len(unique), batch):
        chunk = unique[i:i + batch]
        url = (f"{OPEN_METEO_URL}?latitude={','.join(str(p['lat']) for p in chunk)}"
               f"&longitude={','.join(str(p['lon']) for p in chunk)}"
               f"&hourly=visibility&forecast_days={days}&timezone=Asia%2FKolkata&timeformat=unixtime")
        try:
            body = get(url)
            results = body if isinstance(body, list) else [body]
            for p, res in zip(chunk, results):
                hourly = res.get("hourly") or {}
                series = {str(int(t)): v for t, v in zip(hourly.get("time") or [], hourly.get("visibility") or [])
                          if v is not None}
                if series:
                    out[p["code"]] = series
        except Exception:                               # noqa: BLE001
            continue
    return out


# The mock risk contains a typical-fog term (tools/mockdata risk_from_fog: mu += k x fog, pCancel += c x fog; flights
# only when departing 05-10 IST). refog_risk swaps that typical fog for another value with the same coefficients:
# planning swaps in the live route fog; the monitor swaps in 0 when its forecast adds the fog ahead itself.
FOG_COEF = {"train": (1.8, 0.04), "flight": (1.2, 0.06), "bus": (0.6, 0.0)}
EARLY_FLIGHT_HOURS = range(5, 11)
MIN_P_CANCEL = 0.001


def refog_risk(risk: dict, mode: str, depart_epoch: int, new_fog: float) -> dict:
    r = dict(risk)
    k_mu, k_pc = FOG_COEF.get(mode, (0.0, 0.0))
    if mode == "flight" and _ist_minutes(depart_epoch) // 60 not in EARLY_FLIGHT_HOURS:
        k_mu = k_pc = 0.0
    delta = new_fog - float(r.get("fogExposure", 0.0))
    r["mu"] = round(r["mu"] + k_mu * delta, 3)
    r["pCancel"] = round(min(max(r["pCancel"] + k_pc * delta, MIN_P_CANCEL), 0.5), 4)
    r["fogExposure"] = round(new_fog, 3)
    return r


def visibility_at(series: dict, epoch: int) -> float | None:
    """Value of the hourly slot containing epoch (slots start at IST full hours)."""
    return next((v for t, v in series.items() if int(t) <= epoch < int(t) + HOUR), None)


# ---------------------------------------------------------------------------------------------------------------
# small pure helpers
# ---------------------------------------------------------------------------------------------------------------
def _ist_minutes(epoch: int) -> int:
    t = datetime.fromtimestamp(epoch, IST)
    return t.hour * 60 + t.minute


def _hhmm_to_min(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _in_window(minute: int, start: int, end: int) -> bool:
    """[start, end) in minutes of the IST day; a window like 22:00-06:00 wraps past midnight."""
    return start <= minute < end if start <= end else (minute >= start or minute < end)


def baseline_fog(hub: dict | None, epoch: int, baseline: dict) -> float:
    """fogNightBaseline: fogZoneFactor[hub.fogZone] x hourFactor[IST hour bucket like "2-9"]."""
    zone = (baseline.get("fogZoneFactor") or {}).get((hub or {}).get("fogZone", "medium"), 0.5)
    hour = datetime.fromtimestamp(epoch, IST).hour
    for rng, factor in (baseline.get("hourFactor") or {}).items():
        lo, _, hi = rng.partition("-")
        if int(lo) <= hour <= int(hi or lo):
            return round(zone * float(factor), 3)
    return 0.0


def parse_metar_visibility_m(visib) -> float | None:
    """aviationweather.gov `format=json` returns a list of reports; the field is `visib`, in STATUTE MILES,
    either a number (e.g. 0.25, 3) or a string such as "10+" (>= 10 mi) or "1/2". Converted to metres here.
    (Field and units taken from the aviationweather.gov Data API docs; re-check against one live response
    after deploy, because the format is not covered by our tests' network-free fakes.)"""
    if visib is None:
        return None
    try:
        if isinstance(visib, str):
            s = visib.strip().rstrip("+")
            if " " in s:                                    # "1 1/2"
                whole, frac = s.split(" ", 1)
                n, d = frac.split("/")
                miles = float(whole) + float(n) / float(d)
            elif "/" in s:
                n, d = s.split("/")
                miles = float(n) / float(d)
            else:
                miles = float(s)
        else:
            miles = float(visib)
    except (ValueError, ZeroDivisionError):
        return None
    return miles * STATUTE_MILE_M


def _http_json(url: str):
    with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as r:
        return json.load(r)


# ---------------------------------------------------------------------------------------------------------------
# DynamoDB cache: one item per hour, {"metar": {icao: vis_m}, "openmeteo": {hub: {hourEpoch: vis_m}}}
# Not a group item, so it uses its own partition key instead of store.pk().
# ---------------------------------------------------------------------------------------------------------------
def _cache_key(now: int) -> dict:
    return {"PK": "FOGCACHE#" + datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d%H"), "SK": "FOGCACHE"}


def _cache_read(now: int) -> dict:
    try:
        item = store.table().get_item(Key=_cache_key(now)).get("Item")
        return store.from_ddb(item) if item else {}
    except Exception:                                   # noqa: BLE001 - cache is best-effort
        return {}


def _cache_merge(now: int, section: str, values: dict) -> None:
    if not values:
        return
    try:
        cur = _cache_read(now)
        merged = {**(cur.get(section) or {}), **values}
        store.table().put_item(Item={**_cache_key(now), **cur, **store.to_ddb({section: merged}),
                                     "ttl": now + CACHE_TTL_S})
    except Exception:                                   # noqa: BLE001
        pass


# ---------------------------------------------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------------------------------------------
def _demo_fog_at(scenario: dict, hubs: list[dict], baseline: dict):
    override = scenario.get("fogOverride") or {}
    by_code = {h["code"]: h for h in hubs}

    def fog_at(code: str, epoch: int):
        if code not in override:                       # hub not in the scenario: behave like "no forecast"
            return baseline_fog(by_code.get(code), epoch, baseline), "baseline"
        minute = _ist_minutes(epoch)
        for w in override[code]:
            if _in_window(minute, _hhmm_to_min(w["fromLocal"]), _hhmm_to_min(w["toLocal"])):
                return float(w["fog"]), "demo"
        return 0.0, "demo"                             # listed hub, outside every window: clear

    return fog_at


class _LiveFog:
    """Callable fog_at for FOG_MODE=live. Fetches lazily, once per source per instance (= per Lambda run)."""

    def __init__(self, hubs: list[dict], now: int, baseline: dict, http_get=_http_json):
        self.hubs = {h["code"]: h for h in hubs}
        self.now, self.baseline, self.http_get = now, baseline, http_get
        self._metar: dict | None = None                 # icao -> visibility m
        self._om: dict | None = None                    # hub code -> {hour epoch (str): visibility m}

    # -- (a) METAR -------------------------------------------------------------------------------------------
    def metar(self) -> dict:
        if self._metar is None:
            icaos = sorted({h["metarIcao"] for h in self.hubs.values() if h.get("metarIcao")})
            cached = _cache_read(self.now).get("metar") or {}
            missing = [i for i in icaos if i not in cached]
            fetched: dict = {}
            if missing:
                try:
                    reports = self.http_get(f"{METAR_URL}?ids={','.join(missing)}&format=json")
                    for rep in reports or []:
                        vis = parse_metar_visibility_m(rep.get("visib"))
                        if rep.get("icaoId") and vis is not None:
                            fetched.setdefault(rep["icaoId"], vis)   # newest report first in the response
                except Exception:                       # noqa: BLE001 - fall through to Open-Meteo
                    pass
                _cache_merge(self.now, "metar", fetched)
            self._metar = {**cached, **fetched}
        return self._metar

    # -- (b) Open-Meteo --------------------------------------------------------------------------------------
    def openmeteo(self) -> dict:
        if self._om is None:
            cached = _cache_read(self.now).get("openmeteo") or {}
            missing = [h for c, h in self.hubs.items() if c not in cached]
            fetched: dict = {}
            if missing:
                url = (f"{OPEN_METEO_URL}?latitude={','.join(str(h['lat']) for h in missing)}"
                       f"&longitude={','.join(str(h['lon']) for h in missing)}"
                       f"&hourly=visibility&forecast_days=3&timezone=Asia%2FKolkata&timeformat=unixtime")
                try:
                    body = self.http_get(url)
                    results = body if isinstance(body, list) else [body]   # 1 location -> object, n -> list
                    for hub, res in zip(missing, results):
                        hourly = res.get("hourly") or {}
                        series = {str(int(t)): v for t, v in zip(hourly.get("time") or [], hourly.get("visibility") or [])
                                  if v is not None}
                        if series:
                            fetched[hub["code"]] = series
                except Exception:                       # noqa: BLE001 - fall through to baseline
                    pass
                _cache_merge(self.now, "openmeteo", fetched)
            self._om = {**cached, **fetched}
        return self._om

    def __call__(self, code: str, epoch: int):
        hub = self.hubs.get(code)
        if hub is None:
            return baseline_fog(None, epoch, self.baseline), "baseline"
        if hub.get("metarIcao") and abs(epoch - self.now) <= METAR_HORIZON_S:
            vis = self.metar().get(hub["metarIcao"])
            if vis is not None:
                return round(models.fog_level_from_visibility(vis), 3), "metar"
        series = self.openmeteo().get(code) or {}
        # hour slots start at IST full hours (= :30 UTC), so look for the slot containing epoch, not a rounded key
        vis = next((v for t, v in series.items() if int(t) <= epoch < int(t) + HOUR), None)
        if vis is not None:
            return round(models.fog_level_from_visibility(vis), 3), "forecast"
        return baseline_fog(hub, epoch, self.baseline), "baseline"


def make_fog_at(mode: str, hubs: list[dict], now: int | None = None, baseline: dict | None = None, http_get=None):
    """Build fog_at for one monitor run. `baseline` defaults to hubs.json fogNightBaseline; `http_get` is injectable
    for tests (no network in CI). Demo mode falls back to live if fog_scenario.json cannot be read."""
    now = int(now if now is not None else time.time())
    if baseline is None:
        try:
            baseline = load_hubs().get("fogNightBaseline") or {}
        except Exception:                               # noqa: BLE001
            baseline = {}
    if mode == "demo":
        try:
            return _demo_fog_at(load_scenario(), hubs, baseline)
        except Exception:                               # noqa: BLE001 - no scenario uploaded -> live sources
            pass
    return _LiveFog(hubs, now, baseline, http_get or _http_json)
