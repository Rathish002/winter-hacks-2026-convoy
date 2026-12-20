"""Real route stops (routes.json) and live fog along the route (planning + monitor). No network: http is injected."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import fog as fog_mod
import planning_steps as ps
import travel_steps as ts

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("build_routes", REPO / "tools" / "routes" / "build_routes.py")
br = importlib.util.module_from_spec(spec)
spec.loader.exec_module(br)

KOTA = {"code": "KOTA", "name": "Kota", "lat": 25.18, "lon": 75.83, "progress": 0.2, "fogZone": "high",
        "airport": None, "metarIcao": None, "roadKmToGoa": 1250, "transferMinToAirport": None}
BRC = {**KOTA, "code": "BRC", "name": "Vadodara", "lat": 22.31, "lon": 73.18, "progress": 0.5, "fogZone": "medium"}
ROUTES = {"routes": {"train:12432:DEL": [KOTA, BRC], "bus:DEL": [BRC]}}
HUBS_DOC = {"routes": {"DEL-train": [{**KOTA, "code": "MOCKHUB"}]}, "destination": {"code": "GOA", "lat": 15.27,
                                                                                   "lon": 73.96},
            "fogNightBaseline": {"hourFactor": {"0-23": 0.0}, "fogZoneFactor": {"high": 0.9, "medium": 0.5, "low": 0.1}}}
T0 = 1797868800                                   # 21 Dec 2026 21:30 IST (an IST full hour)


def option(**kw):
    base = {"optionId": "DEL-train-21-12432-3A", "origin": "DEL", "mode": "train", "depart": T0,
            "arrive": T0 + 10 * 3600, "risk": {"mu": 3.4, "sigma": 0.9, "pCancel": 0.02, "fogExposure": 0.5}}
    return {**base, **kw}


# ------------------------------------------------------------------ choosing the stops
def test_live_route_key():
    assert fog_mod.live_route_key(option()) == "train:12432:DEL"
    assert fog_mod.live_route_key(option(optionId="DEL-bus-21-0", mode="bus")) == "bus:DEL"
    assert fog_mod.live_route_key({"optionId": "flight:BRC:1797", "mode": "flight", "origin": "BRC"}) == "flight:BRC"


def test_journey_hubs_live_real_route_demo_mock_and_fallback():
    assert [h["code"] for h in fog_mod.journey_hubs(option(), HUBS_DOC, "live", ROUTES)] == ["KOTA", "BRC"]
    assert [h["code"] for h in fog_mod.journey_hubs(option(), HUBS_DOC, "demo", ROUTES)] == ["MOCKHUB"]
    other = option(optionId="DEL-train-21-99999-SL")                  # not in routes.json -> hubs.json
    assert [h["code"] for h in fog_mod.journey_hubs(other, HUBS_DOC, "live", ROUTES)] == ["MOCKHUB"]


# ------------------------------------------------------------------ planning: fog along the route
def test_route_points_epochs_and_weights():
    pts = ps.route_points(option(), [BRC, KOTA], HUBS_DOC["destination"])
    assert [p["code"] for p, _, _ in pts] == ["KOTA", "BRC", "GOA"]
    assert [e for _, e, _ in pts] == [T0 + 2 * 3600, T0 + 5 * 3600, T0 + 10 * 3600]
    assert [round(w, 2) for _, _, w in pts] == [0.2, 0.3, 0.5]


def test_route_fog_live_and_baseline_mix():
    pts = ps.route_points(option(), [KOTA, BRC], HUBS_DOC["destination"])
    series = {"KOTA": ps._hour_index({str(T0 + 2 * 3600): 200.0}),         # dense at Kota when passed
              "BRC": ps._hour_index({str(T0 + 5 * 3600): 2000.0})}         # clear at Vadodara
    fog, live = ps.route_fog(pts, series, HUBS_DOC["fogNightBaseline"])    # Goa: baseline 0 (hourFactor 0)
    assert live == 2 and fog == pytest.approx(0.2)                          # 0.2 x 1.0 + 0.3 x 0 + 0.5 x 0


def test_refog_risk_swaps_typical_for_live_fog():
    r = ps.refog_risk(option()["risk"], "train", T0, 1.0)
    assert r["mu"] == pytest.approx(3.4 + 1.8 * 0.5) and r["pCancel"] == pytest.approx(0.04)
    assert r["fogExposure"] == 1.0
    clear = ps.refog_risk(option()["risk"], "train", T0, 0.0)
    assert clear["mu"] == pytest.approx(3.4 - 0.9) and clear["pCancel"] == 0.001      # floor
    evening = T0                                                                       # 21:30 IST flight
    r = ps.refog_risk({"mu": 2.6, "sigma": 0.8, "pCancel": 0.01, "fogExposure": 0.9}, "flight", evening, 0.0)
    assert r["mu"] == 2.6 and r["fogExposure"] == 0.0                   # generator adds fog to early flights only
    morning = T0 + 12 * 3600                                                           # 09:30 IST: early
    assert ps.refog_risk({"mu": 2.6, "sigma": 0.8, "pCancel": 0.01, "fogExposure": 0.9}, "flight", morning,
                         0.0)["mu"] == pytest.approx(2.6 - 1.2 * 0.9)


def test_apply_route_fog_batches_one_call_and_updates_options():
    calls = []

    def http_get(url):
        calls.append(url)
        n = url.split("latitude=")[1].split("&")[0].count(",") + 1
        return [{"hourly": {"time": [T0 + h * 3600 for h in range(12)], "visibility": [150.0] * 12}}] * n

    opts = [option(), option(optionId="DEL-train-22-12432-SL", depart=T0 + 3600, arrive=T0 + 11 * 3600)]
    stats = ps.apply_route_fog(opts, HUBS_DOC, ROUTES, http_get=http_get)
    assert len(calls) == 1 and stats == {"withRoute": 2, "livePoints": 6}
    assert opts[0]["risk"]["fogExposure"] == 1.0 and opts[0]["risk"]["mu"] > 3.4


def test_openmeteo_series_batches_and_skips_failures():
    calls = []

    def http_get(url):
        calls.append(url)
        if len(calls) == 2:
            raise TimeoutError("open-meteo slow")
        return {"hourly": {"time": [T0], "visibility": [900.0]}}

    pts = [{"code": c, "lat": 1, "lon": 2} for c in ("A", "B", "C")]
    out = fog_mod.openmeteo_series(pts, http_get=http_get, batch=2)
    assert len(calls) == 2 and set(out) == {"A"}               # batch 1 (A,B): one result object -> A only


# ------------------------------------------------------------------ monitor: fogAhead carries names + positions
def test_forecast_journey_uses_real_route_and_names_points(monkeypatch):
    monkeypatch.setattr(ts, "fog_mode", lambda: "live")
    monkeypatch.setattr(fog_mod, "load_routes", lambda: ROUTES)
    monkeypatch.setattr(fog_mod, "_http_json", lambda url: (_ for _ in ()).throw(TimeoutError("offline")))
    monkeypatch.setattr(fog_mod, "_cache_read", lambda now: {})
    monkeypatch.setattr(fog_mod, "_cache_merge", lambda *a: None)
    hubs_doc = {**HUBS_DOC, "fogDelayTable": [{"minFog": 0.0, "label": "clear", "minPerScheduledHour": 0,
                                               "sdPerScheduledHour": 1}]}
    journey = {**option(), "memberId": "rohan", "scheduledArrive": T0 + 10 * 3600}
    fc = ts.forecast_journey(journey, {"delayMean": 0.0, "delayVar": 0.0, "t": T0}, hubs_doc, T0)
    assert [(p["hub"], p["name"]) for p in fc["fogAhead"]] == [("KOTA", "Kota"), ("BRC", "Vadodara")]
    assert fc["fogAhead"][0]["lat"] == 25.18 and fc["nextHub"] == "KOTA"


# ------------------------------------------------------------------ tools/routes/build_routes.py (pure parts)
def test_builder_keeps_real_halts_spaced_apart():
    rows = [
        {"station_code": "NDLS", "station_name": "NEW DELHI", "arrival": "None", "departure": "16:00:00", "day": 1},
        {"station_code": "PASS", "station_name": "PASSING CABIN", "arrival": "16:30:00", "departure": "16:30:00",
         "day": 1},
        {"station_code": "KOTA", "station_name": "KOTA JN", "arrival": "21:00:00", "departure": "21:05:00", "day": 1},
        {"station_code": "NEAR", "station_name": "NEAR KOTA", "arrival": "21:30:00", "departure": "21:32:00",
         "day": 1},
        {"station_code": "BRC", "station_name": "VADODARA JN", "arrival": "03:00:00", "departure": "03:10:00",
         "day": 2},
        {"station_code": "MAO", "station_name": "MADGAON", "arrival": "16:00:00", "departure": "None", "day": 2},
    ]
    coords = {c: [75.0, 25.0] for c in ("NDLS", "PASS", "KOTA", "NEAR", "BRC", "MAO")}
    stops = br.train_stops(rows, coords, "NDLS", "MAO", 24 * 60)
    assert [(s["code"], s["name"]) for s in stops] == [("KOTA", "Kota"), ("BRC", "Vadodara")]   # no pass-through,
    assert stops[0]["progress"] == pytest.approx(5 / 24, abs=0.001)                             # NEAR too close
    assert stops[0]["fogZone"] == "high"


def test_builder_geometry_helpers():
    line = [[73.0, 20.0], [73.0, 21.0]]                          # lon, lat: due north, ~111 km
    pts = br.sample_line(line, 4)
    assert [round(lat, 2) for lat, _, _ in pts] == [20.25, 20.5, 20.75] and [f for *_, f in pts] == [0.25, 0.5, 0.75]
    assert br.fog_zone(28.6) == "high" and br.fog_zone(22.3) == "medium" and br.fog_zone(15.0) == "low"
    assert br.nearest_airport(22.31, 73.18)[0] == "BDQ" and br.nearest_airport(15.27, 73.96) is None
    assert br.flight_stops("DEL")[0]["metarIcao"] == "VIDP"


# ------------------------------------------------------------------ audit fixes (20 Dec): prior, flights, GPS
TABLE = [{"minFog": 0.8, "label": "dense", "minPerScheduledHour": 30, "sdPerScheduledHour": 15},
         {"minFog": 0.4, "label": "moderate", "minPerScheduledHour": 12, "sdPerScheduledHour": 8},
         {"minFog": 0.0, "label": "clear", "minPerScheduledHour": -3, "sdPerScheduledHour": 4}]


def test_prior_is_fog_free_when_the_forecast_adds_fog_ahead():
    import engine
    risk = {"mu": 5.287, "sigma": 0.9, "pCancel": 0.046, "fogExposure": 0.9}   # mock Delhi train in fog season
    j = {**option(risk=risk), "scheduledArrive": T0 + 10 * 3600}
    assert ts.prior_risk(j, risk, []) == risk                                   # drift fallback keeps it
    st = ts.baseline_estimator(ts.prior_risk(j, risk, [KOTA, BRC]), T0)
    fc = engine.forecast_arrival(st, j, [KOTA, BRC], lambda c, t: (0.0, "forecast"), T0, TABLE)
    target = j["scheduledArrive"] + 2 * 3600
    assert fc["forecastDelayMin"] < 90                                          # was ~280 (fog counted twice)
    assert engine.alert_level(ts.p_miss(fc["etaEpoch"], fc["forecastSdMin"] * 60, target), None) == "WATCH"


def test_flight_fog_counts_at_the_departure_airport_only():
    airport = {**KOTA, "code": "DEL", "name": "DEL airport", "progress": 0.02}
    j = {**option(mode="flight", optionId="DEL-flight-21-0"), "scheduledArrive": T0 + 2 * 3600}
    st = {"delayMean": 600.0, "delayVar": 600.0 ** 2, "t": T0}
    dense = ts.flight_forecast(st, j, [airport], lambda c, t: (0.9, "metar"), T0)
    clear = ts.flight_forecast(st, j, [airport], lambda c, t: (0.1, "metar"), T0)
    assert dense["forecastDelayMin"] == 100 and clear["forecastDelayMin"] == 10
    assert dense["fogAhead"][0]["at"] == T0 + 600 and dense["fogAhead"][0]["name"] == "DEL airport"
    airborne = ts.flight_forecast(st, j, [airport], lambda c, t: (0.9, "metar"), T0 + 3600)
    assert airborne["forecastDelayMin"] == 10 and airborne["fogAhead"] == []


def test_gps_fix_becomes_a_delay_measurement():
    j = {**option(), "scheduledArrive": T0 + 10 * 3600}
    line = ts.route_polyline(j, [KOTA, BRC], HUBS_DOC["destination"])
    at_kota = T0 + 2 * 3600                                                     # Kota is progress 0.2 of 10 h
    assert ts.gps_delay(line, j, KOTA["lat"], KOTA["lon"], at_kota + 45 * 60) == pytest.approx(45 * 60)
    assert ts.gps_delay(line, j, 12.97, 77.59, at_kota) is None                # off the route
    assert ts.gps_delay(line, j, KOTA["lat"], KOTA["lon"], T0 - 60) is None    # before departure
    assert ts.gps_delay(line, j, BRC["lat"], BRC["lon"], at_kota) is None      # 3 h early: projection is wrong
    st, rejected = ts.apply_signals({"delayMean": 0.0, "delayVar": (20 * 60) ** 2, "t": at_kota},
                                    [{"type": "gps", "ts": at_kota + 45 * 60, "lat": KOTA["lat"], "lon": KOTA["lon"]}],
                                    0.2, True, gps_to_delay=lambda la, lo, t: ts.gps_delay(line, j, la, lo, t))
    assert rejected == 0 and st["delayMean"] > 30 * 60 and st["stalenessMin"] == 0
