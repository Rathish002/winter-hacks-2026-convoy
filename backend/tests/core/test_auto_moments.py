"""Automatic moments (CONTRACTS.md §9.2): what counts as notable, templated text, one moment per member per event."""
from __future__ import annotations

import auto_moments as am
from converge_common import models, store

NAMES = {"KOTA": "Kota", "BRC": "Vadodara", "PNVL": "Panvel", "GOA": "Goa"}
GID = "automoments1"


def cur(**kw):
    base = {"arrived": False, "status": "TRAVELLING", "optionId": "DEL-train-1", "mode": "train", "origin": "DEL",
            "depart": 1797868080, "delayMin": 0, "nextHub": "KOTA", "fogHub": "KOTA", "fog": "clear"}
    return {**base, **kw}


def kinds(events):
    return [e["event"] for e in events]


def test_first_look_is_quiet_unless_delayed_or_dense():
    events, state = am.detect("Rohan", None, cur(), NAMES)
    assert events == [] and state["nextHub"] == "KOTA" and state["delayMin"] == 0
    events, _ = am.detect("Rohan", None, cur(delayMin=40, fog="dense"), NAMES)
    assert kinds(events) == ["delay", "fog"]
    assert events[0]["text"] == "Rohan is now 40 min behind (+40 min)"
    assert events[1]["text"] == "Dense fog ahead near Kota"


def test_passed_hub_with_delay_phrase():
    prev = {"delayMin": 40, "nextHub": "KOTA", "fogHub": "KOTA", "fog": "dense"}
    events, state = am.detect("Rohan", prev, cur(delayMin=45, nextHub="BRC", fogHub="BRC", fog="clear"), NAMES)
    assert kinds(events) == ["hub"]
    assert events[0]["text"] == "Rohan passed Kota, 45 min behind" and events[0]["key"] == "hub:KOTA"
    assert state["delayMin"] == 40                    # +5 min is not a delay moment, so the baseline stays


def test_delay_needs_15_min_change_and_reports_recovery():
    prev = {"delayMin": 40, "nextHub": "BRC", "fogHub": "BRC", "fog": "clear"}
    assert am.detect("Rohan", prev, cur(delayMin=54, nextHub="BRC", fogHub="BRC"), NAMES)[0] == []
    events, state = am.detect("Rohan", prev, cur(delayMin=95, nextHub="BRC", fogHub="BRC"), NAMES)
    assert events[0]["text"] == "Rohan is now 1 h 35 min behind (+55 min)" and state["delayMin"] == 95
    events, _ = am.detect("Rohan", prev, cur(delayMin=20, nextHub="BRC", fogHub="BRC"), NAMES)
    assert events[0]["text"] == "Rohan made up 20 min, now 20 min behind"
    events, _ = am.detect("Rohan", prev, cur(delayMin=2, nextHub="BRC", fogHub="BRC"), NAMES)
    assert events[0]["text"] == "Rohan is back on time"


def test_fog_band_change_at_same_hub():
    prev = {"delayMin": 0, "nextHub": "PNVL", "fogHub": "PNVL", "fog": "dense"}
    events, _ = am.detect("Rohan", prev, cur(nextHub="PNVL", fogHub="PNVL", fog="moderate"), NAMES)
    assert [e["text"] for e in events] == ["Fog clearing near Panvel"] and events[0]["key"] == "fog:PNVL:moderate"
    prev["fog"] = "clear"
    events, _ = am.detect("Rohan", prev, cur(nextHub="PNVL", fogHub="PNVL", fog="moderate"), NAMES)
    assert [e["text"] for e in events] == ["Fog building near Panvel"]


def test_reroute_and_arrived():
    prev = {"delayMin": 300, "nextHub": "BRC", "fogHub": "BRC", "fog": "dense", "optionId": "DEL-train-1"}
    events, _ = am.detect("Rohan", prev, cur(status="REPLANNED", optionId="BDQ-flight-7", mode="flight",
                                              origin="BRC", depart=1797933600, delayMin=300, nextHub=None,
                                              fogHub=None, fog=None), NAMES)
    assert kinds(events) == ["reroute", "hub"]
    assert events[0]["text"] == "Rohan switched to the 15:30 flight from Vadodara"
    events, _ = am.detect("Rohan", prev, cur(arrived=True), NAMES)
    assert events == [{"event": "arrived", "key": "arrived", "text": "Rohan arrived in Goa 🎉", "stop": "Goa"}]


def test_record_posts_each_event_once(ddb_table):
    ev = [{"event": "hub", "key": "hub:KOTA", "text": "Rohan passed Kota, on time", "stop": "Kota"}]
    assert am.record(GID, "rohan", "Rohan", ev, 1797900000) == 1
    assert am.record(GID, "rohan", "Rohan", ev, 1797900900) == 0          # retried / overlapping monitor run
    assert am.record(GID, "sana", "Sana", ev, 1797900900) == 1            # dedupe is per member
    rows = store.query(GID, "MOMENT#")
    assert len(rows) == 2 and {r["source"] for r in rows} == {"converge"}
    assert rows[0]["stop"] == "Kota" and rows[0]["event"] == "hub"


def test_post_auto_moments_never_raises(ddb_table, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("ddb down")
    monkeypatch.setattr(store, "members", boom)
    assert am.post_auto_moments(GID, {"rohan": {"arrived": True}}, {}, {}, None, 1797900000) == 0


def test_post_auto_moments_end_to_end(ddb_table):
    store.put(GID, models.SK.member("rohan"), {"memberId": "rohan", "name": "Rohan", "status": "SUBMITTED"})
    hubs = {"routes": {"DEL-train": [{"code": "KOTA", "name": "Kota Jn"}, {"code": "BRC", "name": "Vadodara Jn"}]}}
    journeys = {"rohan": {"memberId": "rohan", "status": "TRAVELLING", "optionId": "o1", "mode": "train",
                          "origin": "DEL", "depart": 0}}
    est = {"rohan": {"arrived": False, "delayMin": 10}}
    per1 = {"rohan": {"nextHub": "KOTA", "fogAhead": [{"hub": "KOTA", "fog": 0.9, "at": 0, "source": "demo"}]}}
    assert am.post_auto_moments(GID, est, per1, journeys, hubs, 1000) == 1                  # dense fog at Kota
    per2 = {"rohan": {"nextHub": "BRC", "fogAhead": [{"hub": "BRC", "fog": 0.1, "at": 0, "source": "demo"}]}}
    assert am.post_auto_moments(GID, {"rohan": {"arrived": False, "delayMin": 40}}, per2, journeys, hubs, 2000) == 2
    texts = sorted(m["text"] for m in store.query(GID, "MOMENT#"))
    assert texts == ["Dense fog ahead near Kota", "Rohan is now 40 min behind (+40 min)", "Rohan passed Kota, 40 min behind"]
