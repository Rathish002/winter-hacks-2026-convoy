"""Tests for engine.negotiate (A5, constraint pricing) - PROMPTS.md R1 spec item 3 and CONTRACTS.md "Offer"."""
import copy
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import engine

IST = timezone(timedelta(hours=5, minutes=30))
H = 3600
T0 = 1_797_000_000


# ------------------------------------------------------------------ helpers
def opt(oid, origin, mode, price, arrive_h, overnight=False, dur_h=10):
    arrive = T0 + arrive_h * H
    return {"optionId": oid, "origin": origin, "destination": "GOA", "mode": mode, "price": price,
            "depart": arrive - dur_h * H, "arrive": arrive, "duration": dur_h * H, "overnight": overnight,
            "risk": {"pCancel": 0.0, "mu": 1.0, "sigma": 0.3}}


def member(mid, origin, budget, modes, no_overnight=False, relaxable=()):
    return {"memberId": mid, "origin": origin, "budget": budget,
            "hard": {"modes": list(modes), "noOvernight": no_overnight},
            "soft": {"weights": {"cost": 50, "time": 30, "comfort": 20}}, "relaxable": list(relaxable)}


def keys(res):
    return [(o["member"], o["concession"]) for o in res["offers"]]


@pytest.fixture
def fixture_members(group_fixture):
    return {m["memberId"]: copy.deepcopy(m) for m in group_fixture["membersFull"]}


@pytest.fixture
def dec_options(options):
    lo = int(datetime(2026, 12, 22, tzinfo=IST).timestamp())
    hi = int(datetime(2026, 12, 25, tzinfo=IST).timestamp())
    return [o for o in options if lo <= o["arrive"] < hi and o.get("seatsLeft", 1) > 0]


# ------------------------------------------------------------------ spec tests (mock data)
def test_spec_sana_blocks_and_noovernight_unlocks(fixture_members, dec_options):
    assert engine.solve(fixture_members, dec_options, mc_runs=200)["blocked"] == ["sana"]
    res = engine.negotiate(fixture_members, dec_options)
    assert res["baseFeasible"] is False
    assert ("sana", "noOvernight") in keys(res)
    sana = next(o for o in res["offers"] if o["concession"] == "noOvernight")
    assert sana["gain"] == engine.UNLOCKS
    assert set(sana["plan"]["legs"]) == set(fixture_members)


def test_spec_runtime_under_20s(fixture_members, dec_options):
    t = time.perf_counter()
    engine.negotiate(fixture_members, dec_options, mc_runs=400)
    assert time.perf_counter() - t < 20


def test_offers_match_contract_and_are_json_safe(fixture_members, dec_options):
    res = engine.negotiate(fixture_members, dec_options)
    json.dumps(res, allow_nan=False)
    for o in res["offers"]:
        assert set(o) == {"member", "concession", "gain", "compensationPerOther", "plan"}
        assert o["gain"] == engine.UNLOCKS or (isinstance(o["gain"], float) and o["gain"] > 0)
        assert o["compensationPerOther"] is None or (isinstance(o["compensationPerOther"], int)
                                                     and o["compensationPerOther"] >= 0)


def test_members_not_mutated(fixture_members, dec_options):
    before = copy.deepcopy(fixture_members)
    engine.negotiate(fixture_members, dec_options)
    assert fixture_members == before


# ------------------------------------------------------------------ synthetic cases
def test_numeric_gain_when_base_is_feasible():
    # B's train arrives 10 h after A's flight; letting B fly closes the gap.
    members = {"a": member("a", "DEL", 9000, ["flight"]),
               "b": member("b", "BOM", 9000, ["train"], relaxable=["modes+flight"])}
    options = [opt("a1", "DEL", "flight", 5000, 20, dur_h=2), opt("b1", "BOM", "train", 1500, 30),
               opt("b2", "BOM", "flight", 4000, 21, dur_h=2)]
    res = engine.negotiate(members, options, mc_runs=100)
    assert res["baseFeasible"] is True
    assert keys(res) == [("b", "modes+flight")]
    assert isinstance(res["offers"][0]["gain"], float) and res["offers"][0]["gain"] > 0


def test_no_offer_when_concession_does_not_help():
    members = {"a": member("a", "DEL", 9000, ["train"]),
               "b": member("b", "BOM", 9000, ["train"], relaxable=["budget+15%"])}
    options = [opt("a1", "DEL", "train", 1000, 20), opt("b1", "BOM", "train", 1000, 20)]
    assert engine.negotiate(members, options, mc_runs=50)["offers"] == []


def test_compensation_vs_cheapest_original_option_split_across_others():
    # Base: C's only feasible option is the cheap day train arriving 20 h late, so C's reference price = 900.
    # Relaxing noOvernight lets C take the 1500 overnight train that lines up -> extra 600 / 2 others = 300.
    members = {"a": member("a", "DEL", 9000, ["train"]),
               "b": member("b", "MAA", 9000, ["train"]),
               "c": member("c", "HYD", 9000, ["train"], no_overnight=True, relaxable=["noOvernight"])}
    options = [opt("a1", "DEL", "train", 2000, 20), opt("b1", "MAA", "train", 2000, 20),
               opt("c1", "HYD", "train", 900, 40), opt("c2", "HYD", "train", 1500, 20, overnight=True)]
    res = engine.negotiate(members, options, mc_runs=50)
    assert keys(res) == [("c", "noOvernight")]
    assert res["offers"][0]["compensationPerOther"] == 300


def test_compensation_dropped_when_share_breaks_someone_elses_budget():
    members = {"a": member("a", "DEL", 2100, ["train"]),           # 2000 + 300 share > 2100
               "b": member("b", "MAA", 9000, ["train"]),
               "c": member("c", "HYD", 9000, ["train"], no_overnight=True, relaxable=["noOvernight"])}
    options = [opt("a1", "DEL", "train", 2000, 20), opt("b1", "MAA", "train", 2000, 20),
               opt("c1", "HYD", "train", 900, 40), opt("c2", "HYD", "train", 1500, 20, overnight=True)]
    res = engine.negotiate(members, options, mc_runs=50)
    assert keys(res) == [("c", "noOvernight")]
    assert res["offers"][0]["compensationPerOther"] is None


def test_compensation_uses_cheapest_overall_when_member_had_no_feasible_option():
    # B allows only trains but there are none from BOM -> reference = cheapest BOM option overall (3000).
    members = {"a": member("a", "DEL", 9000, ["flight"]),
               "b": member("b", "BOM", 9000, ["train"], relaxable=["modes+flight"])}
    options = [opt("a1", "DEL", "flight", 5000, 20, dur_h=2),
               opt("b1", "BOM", "flight", 3000, 40, dur_h=2), opt("b2", "BOM", "flight", 4000, 20, dur_h=2)]
    res = engine.negotiate(members, options, mc_runs=50)
    offer = res["offers"][0]
    assert (offer["gain"], offer["member"]) == (engine.UNLOCKS, "b")
    assert offer["compensationPerOther"] == offer["plan"]["legs"]["b"]["price"] - 3000


def test_duplicate_relaxable_entries_give_one_offer():
    members = {"a": member("a", "DEL", 9000, ["flight"]),
               "b": member("b", "BOM", 9000, ["train"], relaxable=["modes+flight", "modes+flight"])}
    options = [opt("a1", "DEL", "flight", 5000, 20, dur_h=2), opt("b2", "BOM", "flight", 4000, 21, dur_h=2)]
    assert keys(engine.negotiate(members, options, mc_runs=50)) == [("b", "modes+flight")]


def test_unknown_and_no_op_concessions_are_skipped():
    members = {"a": member("a", "DEL", 9000, ["flight"]),
               "b": member("b", "BOM", 9000, ["flight"], relaxable=["modes+flight", "teleport"])}
    options = [opt("a1", "DEL", "flight", 5000, 20, dur_h=2), opt("b1", "BOM", "flight", 4000, 30, dur_h=2)]
    assert engine.negotiate(members, options, mc_runs=50)["offers"] == []


def test_unlocking_offers_only_from_the_blocked_member_sorted_by_resulting_score():
    # x is blocked (only an overnight train, but noOvernight). Others' concessions can't unlock anything,
    # because only one constraint is relaxed at a time.
    members = {f"m{i}": member(f"m{i}", "DEL", 9000, ["train"], relaxable=["modes+flight", "modes+bus"])
               for i in range(4)}
    members["x"] = member("x", "BOM", 9000, ["train"], no_overnight=True,
                          relaxable=["noOvernight", "modes+flight", "modes+bus"])
    options = [opt("t", "DEL", "train", 1000, 30), opt("f", "DEL", "flight", 3000, 20, dur_h=2),
               opt("bus", "DEL", "bus", 800, 20), opt("x1", "BOM", "train", 1000, 20, overnight=True),
               opt("x2", "BOM", "flight", 3000, 20, dur_h=2), opt("x3", "BOM", "bus", 700, 20)]
    res = engine.negotiate(members, options, mc_runs=50)
    assert res["baseFeasible"] is False
    assert len(res["offers"]) == 3                                  # only x's concessions can unlock anything
    assert all(o["member"] == "x" and o["gain"] == engine.UNLOCKS for o in res["offers"])
    scores = [engine.plan_score(o["plan"]) for o in res["offers"]]
    assert scores == sorted(scores)
    assert len(set(keys(res))) == len(res["offers"])


def test_cap_at_five_offers_best_gain_first():
    # 7 members on a pricey train; each one alone switching to a cheaper flight (same arrival) lowers total cost.
    # Flight prices differ per member, so the 7 gains differ and only the best 5 survive.
    members = {f"m{i}": member(f"m{i}", f"O{i}", 9000, ["train"], relaxable=["modes+flight"]) for i in range(7)}
    options = [o for i in range(7) for o in (opt(f"t{i}", f"O{i}", "train", 6000, 20),
                                              opt(f"f{i}", f"O{i}", "flight", 1000 + 300 * i, 20, dur_h=2))]
    res = engine.negotiate(members, options, mc_runs=50)
    assert len(res["offers"]) == engine.MAX_OFFERS
    gains = [o["gain"] for o in res["offers"]]
    assert gains == sorted(gains, reverse=True)
    assert [o["member"] for o in res["offers"]] == ["m0", "m1", "m2", "m3", "m4"]   # cheapest flights win


def test_mode_relaxation_does_not_duplicate_or_restrict():
    m = member("a", "DEL", 9000, ["flight"])
    engine.RELAXATIONS["modes+flight"](m)
    assert m["hard"]["modes"] == ["flight"]
    m_all = member("b", "DEL", 9000, [])          # empty list = all modes allowed
    engine.RELAXATIONS["modes+flight"](m_all)
    assert m_all["hard"]["modes"] == []
