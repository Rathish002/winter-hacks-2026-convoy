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
