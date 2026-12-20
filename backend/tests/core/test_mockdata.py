"""Tests for tools/mockdata/make_mock_data.py (R5 / R5+): validation and demo guarantees of the MOCK dataset."""
import copy
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

IST = timezone(timedelta(hours=5, minutes=30))
GEN = Path(__file__).resolve().parents[3] / "tools" / "mockdata" / "make_mock_data.py"


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("make_mock_data_t", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def data(gen):
    return gen.generate()


def local(o, key="departLocal"):
    return datetime.fromisoformat(o[key])


def test_dataset_validates_and_is_deterministic(gen, data):
    gen.validate(data)
    assert gen.generate() == data
    assert gen.generate(seed=1) != data


def test_validate_catches_contract_errors(gen, data):
    for broken in ({"duration": 1}, {"origin": "XYZ"}, {"price": 0}, {"risk": {"mu": 1.0}}, {"arrive": 0}):
        bad = copy.deepcopy(data[:1])
        bad[0].update(broken)
        with pytest.raises(ValueError):
            gen.validate(bad)
    with pytest.raises(ValueError):
        gen.validate(copy.deepcopy(data[:1]) * 2)                # duplicate optionId


def test_hub_airport_flights_present_and_shaped(gen, data):
    hub = [o for o in data if o["origin"] in ("BDQ", "BBI", "VGA", "HBX")]
    assert {o["origin"] for o in hub} == {"BDQ", "BBI", "VGA", "HBX"}
    for o in hub:
        assert o["mode"] == "flight" and o["destination"] == "GOA"
        assert 70 * 60 <= o["duration"] <= 100 * 60
    per_day = {}
    for o in hub:
        per_day.setdefault((o["origin"], local(o).day), 0)
        per_day[(o["origin"], local(o).day)] += 1
    assert set(per_day.values()) <= {2, 3} and len(per_day) == 4 * 12          # 2-3 per day, 20-31 Dec


def test_bdq_demo_flights_bookable_in_the_afternoon(data):
    for day in (22, 23, 24):
        ok = [o for o in data if o["origin"] == "BDQ" and local(o).day == day and 14 <= local(o).hour < 20
              and o["seatsLeft"] > 0]
        assert len(ok) >= 2, day


def test_delhi_flight_and_train_arrive_each_day_22_to_24(data):
    for day in (22, 23, 24):
        arriving = {o["mode"] for o in data if o["origin"] == "DEL" and local(o, "arriveLocal").day == day}
        assert {"flight", "train"} <= arriving, day


def test_hyderabad_daytime_options_not_affordable_for_sana(data):
    day_hyd = [o for o in data if o["origin"] == "HYD" and o["mode"] in ("bus", "train") and not o["overnight"]]
    assert day_hyd                                                              # one exists...
    assert all(o["price"] > round(1600 * 1.15) for o in day_hyd)                # ...but not even with budget+15%


# ------------------------------------------------------------------ realistic dataset (v2): real trains + mock air/bus
@pytest.fixture(scope="module")
def real(gen):
    return gen.generate_realistic()


def test_realistic_dataset_validates_and_is_deterministic(gen, real):
    gen.validate(real)
    assert real == gen.generate_realistic()
    assert len(real) > 1500                                            # ~4x the v1 dataset
    assert {o["origin"] for o in real} >= {"DEL", "CCU", "BOM", "BLR", "HYD", "MAA", "BDQ"}


def test_realistic_trains_are_the_real_datameet_trains(gen, real):
    rail = {(t["city"], t["number"]): t for t in gen.json.loads(gen.RAIL_CACHE.read_text(encoding="utf-8"))["trains"]}
    assert ("DEL", "12780") in rail and rail[("DEL", "12780")]["fromCode"] == "NZM"       # Goa Express, Nizamuddin
    assert ("DEL", "12432") in rail and rail[("DEL", "12432")]["classes"] == ["3A", "2A"]  # Rajdhani: no sleeper
    goa = [o for o in real if o["optionId"].startswith("DEL-train-26-12780-")]
    assert {o["optionId"].rsplit("-", 1)[1] for o in goa} == {"SL", "3A", "2A"}
    t = rail[("DEL", "12780")]
    o = next(o for o in goa if o["optionId"].endswith("-3A"))
    assert local(o).strftime("%H:%M") == t["depart"] and o["duration"] == t["durationMin"] * 60
    assert o["arrivalPoint"] == "Vasco Da Gama station" and o["overnight"]
    sl, a3, a2 = (next(x for x in goa if x["optionId"].endswith(c))["price"] for c in ("-SL", "-3A", "-2A"))
    assert sl < a3 < a2 and 800 < sl < 1500 and 2000 < a3 < 3500                    # Delhi-Goa class fare bands


def test_realistic_weekly_train_runs_once_a_week(gen, real):
    weekly = [o for o in real if o["optionId"].split("-")[3] == "17316" and o["optionId"].endswith("-SL")]
    assert 1 <= len(weekly) <= 2                                       # 12 days -> one or two departures


def test_realistic_flights_and_buses(real):
    fl = [o for o in real if o["origin"] == "DEL" and o["mode"] == "flight" and local(o).day == 26]
    assert len(fl) == 9 and all(o["duration"] == 155 * 60 for o in fl)
    assert {o["arrivalPoint"] for o in fl} == {"Goa Dabolim airport (GOI)", "Goa Mopa airport (GOX)"}
    assert not [o for o in real if o["origin"] in ("DEL", "CCU") and o["mode"] == "bus"]   # no Delhi/Kolkata buses
    nights = [o for o in real if o["mode"] == "bus" and local(o).hour >= 17]
    assert nights and all(o["overnight"] for o in nights)
    assert {o["optionId"] for o in real if o["origin"] == "BDQ"} >= {"BDQ-flight-22-2"}       # reroute demo kept


def test_overnight_and_runs_on_helpers(gen):
    d = datetime(2026, 12, 21, 22, 0, tzinfo=IST)
    assert gen._overnight(d, 8 * 60) and not gen._overnight(d.replace(hour=8), 6 * 60)
    weekly = {"number": "17316", "runsPerWeek": 1}
    days = [x for x in range(20, 32) if gen._runs_on(weekly, datetime(2026, 12, x, tzinfo=IST))]
    assert len(days) in (1, 2) and all(b - a == 7 for a, b in zip(days, days[1:]))
