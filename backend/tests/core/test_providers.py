"""providers.py: real flights API first, dataset fallback (no network: http_get and the S3 cache are stubbed)."""
from datetime import datetime, timedelta, timezone

import pytest

import providers

IST = timezone(timedelta(hours=5, minutes=30))


def ep(day: int, hh: int, mm: int = 0) -> int:
    return int(datetime(2026, 12, day, hh, mm, tzinfo=IST).timestamp())


DATASET = [
    {"optionId": "DEL-flight-22-0", "origin": "DEL", "mode": "flight", "depart": ep(22, 6), "arrive": ep(22, 8, 40),
     "price": 5200, "seatsLeft": 20},
    {"optionId": "DEL-train-21-12450-SL", "origin": "DEL", "mode": "train", "depart": ep(21, 7), "arrive": ep(22, 9),
     "price": 900, "seatsLeft": 20},
    {"optionId": "BOM-bus-21-0", "origin": "BOM", "mode": "bus", "depart": ep(21, 21), "arrive": ep(22, 9),
     "price": 1300, "seatsLeft": 20},
    {"optionId": "BOM-flight-22-0", "origin": "BOM", "mode": "flight", "depart": ep(22, 7), "arrive": ep(22, 8, 20),
     "price": 4200, "seatsLeft": 20},
]

SERP = {"best_flights": [{"price": 6123, "flights": [{
    "departure_airport": {"id": "DEL", "time": "2026-12-22 06:10"},
    "arrival_airport": {"id": "GOX", "time": "2026-12-22 08:45"}, "flight_number": "6E 2134"}]}],
    "other_flights": [{"price": 7400, "flights": [
        {"departure_airport": {"id": "DEL", "time": "2026-12-22 13:00"},
         "arrival_airport": {"id": "BOM", "time": "2026-12-22 15:10"}, "flight_number": "AI 805"},
        {"departure_airport": {"id": "BOM", "time": "2026-12-22 16:30"},
         "arrival_airport": {"id": "GOI", "time": "2026-12-22 17:40"}, "flight_number": "AI 663"}]},
        {"flights": []}]}


@pytest.fixture(autouse=True)
def no_aws(monkeypatch):
    monkeypatch.setattr(providers.store, "load_options", lambda: DATASET)
    monkeypatch.setattr(providers, "_s3_cache_get", lambda ck: None)
    monkeypatch.setattr(providers, "_s3_cache_put", lambda ck, opts: None)
    providers._mem_cache.clear()


def test_parse_serpapi_builds_real_options():
    got = providers.parse_serpapi(SERP, "DEL")
    assert [o["optionId"] for o in got] == ["DEL-flight-22-6E2134", "DEL-flight-22-AI805+AI663"]
    first = got[0]
    assert (first["depart"], first["arrive"], first["price"], first["source"]) == (ep(22, 6, 10), ep(22, 8, 45), 6123, "api")
    assert first["arrivalPoint"] == "Goa Mopa airport (GOX)" and first["risk"]["fogExposure"] == 0.9
    assert first["risk"]["mu"] > providers.FLIGHT_RISK["mu"]          # early flight from foggy Delhi
    assert got[1]["risk"]["mu"] == providers.FLIGHT_RISK["mu"]        # afternoon: no fog term


def test_no_key_uses_dataset_with_labels():
    got = providers.options({"DEL", "BOM"}, ep(22, 0), ep(22, 23), api_key="")
    by_id = {o["optionId"]: o["source"] for o in got}
    assert by_id == {"DEL-flight-22-0": "mock", "DEL-train-21-12450-SL": "timetable", "BOM-bus-21-0": "mock",
                     "BOM-flight-22-0": "mock"}


def test_api_flights_replace_dataset_flights_for_that_origin_and_day():
    def http_get(url):
        return SERP if "departure_id=DEL" in url else {}                # BOM: API has nothing -> keep mock
    got = providers.options({"DEL", "BOM"}, ep(22, 0), ep(22, 23), api_key="k", http_get=http_get)
    ids = {o["optionId"] for o in got}
    assert "DEL-flight-22-0" not in ids and "DEL-flight-22-6E2134" in ids
    assert "BOM-flight-22-0" in ids and "DEL-train-21-12450-SL" in ids


def test_api_failure_falls_back_to_dataset():
    def boom(url):
        raise TimeoutError("api down")
    got = providers.options({"DEL"}, ep(22, 0), ep(22, 23), api_key="k", http_get=boom)
    assert {o["optionId"] for o in got} == {"DEL-flight-22-0", "DEL-train-21-12450-SL"}


def test_call_budget_per_run(monkeypatch):
    monkeypatch.setattr(providers, "MAX_CALLS_PER_RUN", 1)
    calls = []

    def http_get(url):
        calls.append(url)
        return SERP
    providers.options({"DEL", "BOM"}, ep(22, 0), ep(23, 23), api_key="k", http_get=http_get)
    assert len(calls) == 1
