"""Tests for engine.reroute_options and engine.score_alternative (v1.1, CONTRACTS.md §7.2) - YOU WRITE.
Scenario fixtures: tests/core/conftest.py (Rohan's Delhi train, Kota night fog, BDQ->GOA flights; all MOCK)."""
import json

import pytest

import engine

ALT_KEYS = {"kind", "via", "segments", "arriveEpoch", "extraCost", "pOnTime", "needsConcession", "newTargetEpoch",
            "score", "summary"}
SEG_KEYS = {"mode", "from", "to", "depart", "arrive", "price", "risk", "label"}


@pytest.fixture
def story(estimate_story, rohan_journey, del_train_hubs, fog_at_kota, story_times, fog_table):
    """Rohan near Kota, 3 h 10 min late, dense fog at Kota ahead -> the forecast the replanner starts from."""
    now = story_times["near_kota"]
    fc = engine.forecast_arrival(estimate_story, rohan_journey, del_train_hubs, fog_at_kota, now, fog_table)
    return now, fc


def alternatives(story, rohan_journey, del_train_hubs, bdq_flights, member, target_epoch, taxi_cfg, fog_table):
    now, fc = story
    return engine.reroute_options(rohan_journey, fc, del_train_hubs, bdq_flights, member, target_epoch, now,
                                  taxi_cfg, fog_table)


# ------------------------------------------------------------------ reroute_options
def test_alternatives_match_contract_shape(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member,
                                           target_epoch, taxi_cfg, fog_table):
    alts = alternatives(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch, taxi_cfg,
                        fog_table)
    json.dumps(alts, allow_nan=False)
    assert 2 <= len(alts) <= 4
    for a in alts:
        assert set(a) == ALT_KEYS
        assert a["kind"] in ("stay", "reroute", "planB", "shiftMeetup")
        assert 0 <= a["pOnTime"] <= 1 and isinstance(a["extraCost"], int) and a["extraCost"] >= 0
        assert isinstance(a["summary"], str) and a["summary"]
        for s in a["segments"]:
            assert set(s) == SEG_KEYS and s["mode"] in ("train", "flight", "bus", "taxi")
    assert [a["score"] for a in alts] == sorted(a["score"] for a in alts)          # best (lowest) first


def test_stay_and_shift_meetup_always_present(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member,
                                              target_epoch, taxi_cfg, fog_table):
    now, fc = story
    alts = alternatives(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch, taxi_cfg,
                        fog_table)
    by_kind = {a["kind"]: a for a in alts}
    stay, shift = by_kind["stay"], by_kind["shiftMeetup"]
    assert stay["segments"] == [] and stay["extraCost"] == 0 and stay["arriveEpoch"] == fc["etaEpoch"]
    assert shift["newTargetEpoch"] == fc["etaEpoch"] + 30 * 60
    assert stay["via"] is None and shift["via"] is None


def test_dense_fog_best_is_vadodara_flight_needing_ok_to_fly(story, rohan_journey, del_train_hubs, bdq_flights,
                                                             rohan_member, target_epoch, taxi_cfg, fog_table):
    """Spec: with dense fog ahead, the best alternative for rohan is a Vadodara flight with needsConcession
    "modes+flight". Expected pick: the 15:30 BDQ flight (08:30/10:50 unreachable, 18:40 sold out)."""
    best = alternatives(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch, taxi_cfg,
                        fog_table)[0]
    assert (best["kind"], best["via"], best["needsConcession"]) == ("reroute", "BRC", "modes+flight")
    train, flight = best["segments"]
    assert (train["mode"], train["to"]) == ("train", "BRC")
    assert (flight["mode"], flight["from"], flight["to"]) == ("flight", "BDQ", "GOA")
    assert flight["depart"] == next(o["depart"] for o in bdq_flights if o["optionId"].endswith("1530"))
    assert best["arriveEpoch"] == flight["arrive"]


def test_clear_weather_stay_ranks_first(estimate_small, rohan_journey, del_train_hubs, fog_at_clear, story_times,
                                        bdq_flights, rohan_member, target_epoch, taxi_cfg, fog_table):
    now = story_times["near_kota"]
    fc = engine.forecast_arrival(estimate_small, rohan_journey, del_train_hubs, fog_at_clear, now, fog_table)
    alts = engine.reroute_options(rohan_journey, fc, del_train_hubs, bdq_flights, rohan_member, target_epoch, now,
                                  taxi_cfg, fog_table)
    assert alts[0]["kind"] == "stay"


def test_unreachable_and_sold_out_flights_never_used(story, rohan_journey, del_train_hubs, bdq_flights,
                                                     rohan_member, target_epoch, taxi_cfg, fog_table):
    banned = {o["depart"] for o in bdq_flights if o["optionId"].endswith(("0830", "1050", "1840"))}
    for a in alternatives(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch, taxi_cfg,
                          fog_table):
        assert not any(s["mode"] == "flight" and s["depart"] in banned for s in a["segments"])


def test_non_relaxable_hard_constraints_never_broken(story, rohan_journey, del_train_hubs, bdq_flights,
                                                     rohan_member, target_epoch, taxi_cfg, fog_table):
    """Train-only Rohan who relaxes nothing: no flights, no taxis (road needs bus or modes+bus)."""
    strict = {**rohan_member, "relaxable": []}
    alts = alternatives(story, rohan_journey, del_train_hubs, bdq_flights, strict, target_epoch, taxi_cfg, fog_table)
    assert {a["kind"] for a in alts} <= {"stay", "shiftMeetup"}
    assert all(a["needsConcession"] is None for a in alts)


def test_taxi_only_with_road_allowed(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch,
                                     taxi_cfg, fog_table):
    for a in alternatives(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch, taxi_cfg,
                          fog_table):
        assert not any(s["mode"] == "taxi" for s in a["segments"])      # Rohan: no bus, no modes+bus


def test_over_budget_without_budget_relaxation_is_dropped(story, rohan_journey, del_train_hubs, bdq_flights,
                                                          rohan_member, target_epoch, taxi_cfg, fog_table):
    """Flights allowed outright but budget 3000 is hard (no budget+15%): every flight costs > 15% of budget."""
    m = {**rohan_member, "hard": {**rohan_member["hard"], "modes": ["train", "flight"]}, "relaxable": []}
    alts = alternatives(story, rohan_journey, del_train_hubs, bdq_flights, m, target_epoch, taxi_cfg, fog_table)
    assert all(a["extraCost"] <= 0.15 * m["budget"] for a in alts)


def test_does_not_mutate_inputs(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch,
                                taxi_cfg, fog_table):
    import copy
    before = copy.deepcopy((rohan_journey, del_train_hubs, bdq_flights, rohan_member, taxi_cfg))
    alternatives(story, rohan_journey, del_train_hubs, bdq_flights, rohan_member, target_epoch, taxi_cfg, fog_table)
    assert (rohan_journey, del_train_hubs, bdq_flights, rohan_member, taxi_cfg) == before


# ------------------------------------------------------------------ score_alternative
def alt(kind="stay", extra=0, p=0.9, arrive=0, segments=(), new_target=None):
    return {"kind": kind, "via": None, "segments": list(segments), "arriveEpoch": arrive, "extraCost": extra,
            "pOnTime": p, "needsConcession": None, "newTargetEpoch": new_target, "score": 0.0, "summary": "x"}


def seg(mode):
    return {"mode": mode, "from": "A", "to": "B", "depart": 0, "arrive": 1, "price": 0, "risk": {}, "label": "x"}


TARGET = 1_798_000_000


def test_score_is_a_finite_float(rohan_member):
    s = engine.score_alternative(alt(arrive=TARGET), rohan_member, TARGET)
    assert isinstance(s, float) and s == s and abs(s) != float("inf")


def test_score_prefers_cheaper(rohan_member):
    assert (engine.score_alternative(alt(extra=500, arrive=TARGET), rohan_member, TARGET)
            < engine.score_alternative(alt(extra=2500, arrive=TARGET), rohan_member, TARGET))


def test_score_prefers_more_reliable_and_less_late(rohan_member):
    s = lambda **kw: engine.score_alternative(alt(**kw), rohan_member, TARGET)  # noqa: E731
    assert s(p=0.95, arrive=TARGET) < s(p=0.5, arrive=TARGET)
    assert s(p=0.5, arrive=TARGET) < s(p=0.5, arrive=TARGET + 3 * 3600)


def test_score_penalises_changes_and_taxi(rohan_member):
    s = lambda segs: engine.score_alternative(alt(arrive=TARGET, segments=segs), rohan_member, TARGET)  # noqa: E731
    assert s([seg("train"), seg("flight")]) < s([seg("train"), seg("flight"), seg("bus")])
    assert s([seg("train"), seg("flight")]) < s([seg("train"), seg("taxi")])


def test_shift_meetup_carries_group_penalty(rohan_member):
    same = dict(extra=0, p=0.9, arrive=TARGET)
    assert (engine.score_alternative(alt(kind="stay", **same), rohan_member, TARGET)
            < engine.score_alternative(alt(kind="shiftMeetup", new_target=TARGET, **same), rohan_member, TARGET))


# ------------------------------------------------------------------ real-world timing rules
def _flight_at(bdq_flights, hh, mm):
    """Copy of the 15:30 BDQ flight moved to hh:mm the same day."""
    import copy
    base = next(o for o in bdq_flights if o["optionId"].endswith("1530"))
    f = copy.deepcopy(base)
    shift = ((hh * 60 + mm) - (15 * 60 + 30)) * 60
    f["depart"] += shift
    f["arrive"] += shift
    f["optionId"] = f"BDQ-flight-22-{hh:02d}{mm:02d}"
    return f


def test_flight_needs_ride_plus_two_hours_at_airport(story, rohan_journey, del_train_hubs, bdq_flights,
                                                     rohan_member, target_epoch, taxi_cfg, fog_table):
    """Train reaches Vadodara ~08:41; ride 120 min -> airport ~10:41; +120 min airport lead -> earliest ~12:41.
    An 11:30 flight passed the old '+ transfer + 40 min' rule but must now be excluded; 13:00 is fine."""
    now, fc = story
    brc_eta = engine._hub_etas(rohan_journey, fc, {h["code"]: h for h in del_train_hubs})["BRC"]
    too_soon, ok = _flight_at(bdq_flights, 11, 30), _flight_at(bdq_flights, 13, 0)
    assert too_soon["depart"] < brc_eta + (120 + engine.AIRPORT_LEAD_MIN) * 60 <= ok["depart"]
    alts = engine.reroute_options(rohan_journey, fc, del_train_hubs, [too_soon, ok], rohan_member, target_epoch,
                                  now, taxi_cfg, fog_table)
    departs = {s["depart"] for a in alts for s in a["segments"] if s["mode"] == "flight"}
    assert too_soon["depart"] not in departs and ok["depart"] in departs


def test_no_reroute_via_a_hub_whose_decision_deadline_has_passed(story, rohan_journey, del_train_hubs, bdq_flights,
                                                                 rohan_member, target_epoch, taxi_cfg, fog_table):
    """The traveller must decide and book BOOKING_LEAD_MIN before reaching the hub."""
    _, fc = story
    brc_eta = engine._hub_etas(rohan_journey, fc, {h["code"]: h for h in del_train_hubs})["BRC"]
    lead = engine.BOOKING_LEAD_MIN * 60

    def via_brc(now):
        alts = engine.reroute_options(rohan_journey, fc, del_train_hubs, bdq_flights, rohan_member, target_epoch,
                                      now, taxi_cfg, fog_table)
        return any(a["via"] == "BRC" for a in alts)

    assert via_brc(brc_eta - lead - 10 * 60) is True        # 40 min before Vadodara: still time to decide
    assert via_brc(brc_eta - lead + 10 * 60) is False       # 20 min before Vadodara: too late
