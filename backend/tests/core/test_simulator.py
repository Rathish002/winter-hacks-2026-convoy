"""tools/simulator/simulate_fog.py demo helpers (MOCK demo tooling): scripted fog along the route, demo meetup target,
and demo_setup against moto DynamoDB. The level calibration itself is test_travel.test_fog_scenario_replay_burst."""
import importlib.util
import json
from pathlib import Path

import pytest

from converge_common import models, store

REPO = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("simulate_fog", REPO / "tools" / "simulator" / "simulate_fog.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)
GID = "a1b2c3d4"


@pytest.fixture
def scenario():
    return json.loads(sim.SCENARIO.read_text(encoding="utf-8"))


def test_scripted_fog_hits_the_safest_night_train(hubs_doc, scenario, rohan_journey):
    """The story's train (plans_ready 'safest', DEL-train-21-4) passes Kota inside the 00:00-09:30 dense-fog window."""
    route = sim.fog_along_route({**rohan_journey, "origin": "DEL", "mode": "train"}, hubs_doc, scenario["fogOverride"])
    kota = next(r for r in route if r["hub"] == "KOTA")
    assert kota["fog"] == 0.95 and [r["hub"] for r in route][0] == "KOTA"


def test_scripted_fog_misses_the_tightest_afternoon_train(hubs_doc, scenario):
    plans = json.loads((REPO / "shared/contracts/fixtures/plans_ready.json").read_text(encoding="utf-8"))["planSet"]
    leg = next(p for p in plans["plans"] if p["label"] == "tightest")["legs"]["rohan"]
    j = {"origin": "DEL", "mode": "train", "depart": leg["depart"], "scheduledArrive": leg["arrive"]}
    route = sim.fog_along_route(j, hubs_doc, scenario["fogOverride"])
    assert next(r for r in route if r["hub"] == "KOTA")["fog"] == 0.0           # the setup warns about this
    assert sim.fog_along_route({**j, "origin": "BLR", "mode": "bus"}, hubs_doc, scenario["fogOverride"]) == []


def test_demo_fog_wraps_midnight():
    ov = {"X": [{"fromLocal": "22:00", "toLocal": "06:00", "fog": 0.8}]}
    from datetime import datetime
    at = lambda h: int(datetime(2026, 12, 22, h, tzinfo=sim.IST).timestamp())    # noqa: E731
    assert [sim.demo_fog(ov, "X", at(h)) for h in (23, 3, 12)] == [0.8, 0.8, 0.0]


def test_demo_setup_sets_target_and_resets(ddb_table, rohan_journey):
    store.put(GID, models.SK.META, {"meetupTargetEpoch": 1, "status": "TRAVELLING"})
    store.put(GID, models.SK.journey("rohan"), {**rohan_journey, "memberId": "rohan", "status": "TRAVELLING",
                                                "estimator": {"delayMean": 600, "delayVar": 1, "t": 5}})
    store.put(GID, models.SK.journey("arjun"), {"memberId": "arjun", "status": "TRAVELLING"})
    for sk in ("SIGNAL#rohan#1#ab12", "SIGNAL#arjun#1#cd34", "ALERT", "ASSESS#1", "PROPOSAL#1", "CONFIRM#abc"):
        store.put(GID, sk, {"x": 1})
    rep = sim.demo_setup(ddb_table, GID, "rohan", 3, reset=True)
    assert rep["newTarget"] == rohan_journey["scheduledArrive"] + 3 * 3600 and rep["oldTarget"] == 1
    assert store.get(GID, models.SK.META)["meetupTargetEpoch"] == rep["newTarget"]
    from boto3.dynamodb.conditions import Key
    left = {i["SK"] for i in ddb_table.query(KeyConditionExpression=Key("PK").eq(store.pk(GID)))["Items"]}
    assert "SIGNAL#arjun#1#cd34" in left and not left & {"SIGNAL#rohan#1#ab12", "ALERT", "ASSESS#1", "PROPOSAL#1",
                                                          "CONFIRM#abc"}
    rohan = store.get(GID, models.SK.journey("rohan"))
    assert (rohan["status"], rohan["estimator"]) == ("PLANNED", None) and rep["deleted"] == 5
    assert store.get(GID, models.SK.journey("arjun"))["status"] == "TRAVELLING"   # others untouched


def test_demo_setup_without_reset_keeps_data(ddb_table, rohan_journey):
    store.put(GID, models.SK.META, {"meetupTargetEpoch": 1})
    store.put(GID, models.SK.journey("rohan"), {**rohan_journey, "memberId": "rohan", "status": "TRAVELLING"})
    store.put(GID, "ALERT", {"level": "ACT"})
    sim.demo_setup(ddb_table, GID, "rohan", 2.5)
    assert store.get(GID, "ALERT")["level"] == "ACT"
    assert store.get(GID, models.SK.META)["meetupTargetEpoch"] == rohan_journey["scheduledArrive"] + 9000
    with pytest.raises(SystemExit):
        sim.demo_setup(ddb_table, "nogroup", "rohan", 3)


def test_demo_fit_uses_option_arrive_and_needs_scripted_fog(hubs_doc, scenario):
    plans = json.loads((REPO / "shared/contracts/fixtures/plans_ready.json").read_text(encoding="utf-8"))["planSet"]
    legs = {p["label"]: p["legs"]["rohan"] for p in plans["plans"]}
    assert sim.demo_fit(legs["safest"], hubs_doc, scenario["fogOverride"]) is True      # Option shape (arrive)
    assert sim.demo_fit(legs["tightest"], hubs_doc, scenario["fogOverride"]) is False   # daytime train, no fog
    assert sim.demo_fit({**legs["safest"], "origin": "BLR", "mode": "bus"}, hubs_doc, scenario["fogOverride"]) is False


def test_late_others_flags_members_landing_after_the_demo_meetup():
    """First live E2E run: Rohan's night train lands 01:06, Sana's bus 08:30 -> Sana hijacked the story."""
    target = 1_000_000
    others = {"sana": target + 5 * 3600, "meera": target - 3 * 3600, "dev": target - 1 * 3600}
    assert sim.late_others(target, others) == ["dev", "sana"]           # dev is < 2 h before the meetup
