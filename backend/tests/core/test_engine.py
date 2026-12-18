"""R1 spec tests not covered elsewhere: dominance_prune, compute_backups, is_plausible_measurement, solve labels,
JSON safety and performance (PROMPTS.md R1 items 1, 2, 4, 5, 8). Mock data: tools/mockdata via the `options` fixture."""
import copy
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import engine

IST = timezone(timedelta(hours=5, minutes=30))
H = 3600
T0 = 1_797_000_000


def opt(oid, origin="DEL", mode="train", price=1000, arrive_h=20, overnight=False, mu=3.0, p_cancel=0.01,
        fog=0.5, seats=10):
    arrive = T0 + int(arrive_h * H)
    return {"optionId": oid, "origin": origin, "destination": "GOA", "mode": mode, "price": price,
            "depart": arrive - 10 * H, "arrive": arrive, "duration": 10 * H, "overnight": overnight,
            "seatsLeft": seats, "risk": {"mu": mu, "sigma": 0.5, "pCancel": p_cancel, "fogExposure": fog}}


@pytest.fixture
def members(group_fixture):
    return {m["memberId"]: copy.deepcopy(m) for m in group_fixture["membersFull"]}


@pytest.fixture
def dec_options(options):
    lo = int(datetime(2026, 12, 22, tzinfo=IST).timestamp())
    hi = int(datetime(2026, 12, 25, tzinfo=IST).timestamp())
    return [o for o in options if lo <= o["arrive"] < hi and o.get("seatsLeft", 1) > 0]


# ------------------------------------------------------------------ dominance_prune
def test_dominated_option_is_dropped():
    good = opt("good", price=900, arrive_h=19.5, mode="flight")
    bad = opt("bad", price=1000, arrive_h=20, mode="train")
    assert [o["optionId"] for o in engine.dominance_prune([bad, good])] == ["good"]


def test_trade_offs_survive():
    cheap_late = opt("cheap", price=800, arrive_h=20)
    pricey_early = opt("pricey", price=2000, arrive_h=19)
    assert len(engine.dominance_prune([cheap_late, pricey_early])) == 2


def test_overnight_is_worse_and_slack_limits_earlier_arrival():
    day = opt("day", price=1000, arrive_h=20)
    night = opt("night", price=1000, arrive_h=20, overnight=True)
    assert [o["optionId"] for o in engine.dominance_prune([night, day])] == ["day"]
    much_earlier = opt("early", price=500, arrive_h=17)          # 3 h earlier: outside DOMINANCE_SLACK_MIN
    assert len(engine.dominance_prune([much_earlier, day])) == 2


def test_other_origins_never_dominate_and_duplicates_collapse():
    a, b = opt("a", origin="DEL", price=500), opt("b", origin="BOM", price=2000)
    assert len(engine.dominance_prune([a, b])) == 2
    assert [o["optionId"] for o in engine.dominance_prune([opt("x"), opt("y")])] == ["x"]


def test_prune_keeps_solve_feasible_and_never_empties(members, dec_options):
    for m in members.values():
        feas = engine.feasible_options(m, dec_options)
        assert bool(engine.dominance_prune(feas)) == bool(feas)


# ------------------------------------------------------------------ solve (spec)
def test_solve_labels_and_safest_has_highest_on_time(members, dec_options):
    members["sana"]["hard"]["noOvernight"] = False
    res = engine.solve(members, dec_options, mc_runs=500)
    labels = [p["label"] for p in res["plans"]]
    assert labels == ["tightest", "cheapest", "safest", "fairest"]
    safest = next(p for p in res["plans"] if p["label"] == "safest")
    assert safest["risk"]["pAllByTarget"] == max(p["risk"]["pAllByTarget"] for p in res["plans"])
    json.dumps(res, allow_nan=False)


def test_solve_and_negotiate_json_safe_when_infeasible(members, dec_options):
    res = engine.solve(members, dec_options, mc_runs=200)
    assert res == {"feasible": False, "blocked": ["sana"], "plans": []}
    json.dumps(engine.negotiate(members, dec_options), allow_nan=False)


def test_solve_under_3s_with_2000_runs(members, dec_options):
    members["sana"]["hard"]["noOvernight"] = False
    t = time.perf_counter()
    engine.solve(members, dec_options, mc_runs=2000)
    assert time.perf_counter() - t < 3


# ------------------------------------------------------------------ compute_backups
def test_backups_for_fixture_plan_are_valid(members, dec_options):
    """Spec: a DEL backup for the Delhi train leg. On the mock data the only less-risky DEL options near Rohan's
    train are flights (~INR 8,700+) and his budget is 3,000: that would need TWO concessions (flight + much more
    budget), so the fixture Rohan correctly gets none. With a budget that covers a flight, he gets the DEL flight
    with needsConcession "modes+flight"."""
    members["sana"]["hard"]["noOvernight"] = False
    plan = next(p for p in engine.solve(members, dec_options, mc_runs=200)["plans"] if p["label"] == "safest")
    assert "rohan" not in engine.compute_backups(plan, members, dec_options)
    members["rohan"]["budget"] = 10000
    backups = engine.compute_backups(plan, members, dec_options)
    assert backups["rohan"]["origin"] == "DEL" and backups["rohan"]["needsConcession"] == "modes+flight"
    json.dumps(backups, allow_nan=False)
    for p, b in backups.items():
        leg = plan["legs"][p]
        assert b["origin"] == leg["origin"] and b["optionId"] != leg["optionId"] and b["seatsLeft"] > 0
        assert abs(b["arrive"] - leg["arrive"]) <= 8 * H
        assert b["risk"]["mu"] < leg["risk"]["mu"] or b["risk"]["pCancel"] < leg["risk"]["pCancel"]
        c = b.get("needsConcession")
        assert c is None or c in members[p]["relaxable"]
        if c is None:
            assert engine.feasible_options(members[p], [b])


def test_backup_prefers_no_concession_then_lowest_mu_then_price():
    m = {"memberId": "r", "origin": "DEL", "budget": 5000, "hard": {"modes": ["train"]},
         "relaxable": ["modes+flight"]}
    leg = opt("leg", mu=5.0, fog=0.9)
    plan = {"legs": {"r": leg}}
    flight = opt("fl", mode="flight", mu=2.0)                   # safest, but needs modes+flight
    train_a = opt("ta", mu=4.0, price=1500)
    train_b = opt("tb", mu=4.0, price=1200)
    assert engine.compute_backups(plan, {"r": m}, [leg, flight, train_a, train_b])["r"]["optionId"] == "tb"
    only_flight = engine.compute_backups(plan, {"r": m}, [leg, flight])["r"]
    assert (only_flight["optionId"], only_flight["needsConcession"]) == ("fl", "modes+flight")


def test_no_backup_when_leg_is_safe_or_nothing_qualifies():
    m = {"memberId": "r", "origin": "DEL", "budget": 5000, "hard": {"modes": ["train"]}, "relaxable": []}
    safe = opt("safe", fog=0.1, p_cancel=0.01)
    assert engine.compute_backups({"legs": {"r": safe}}, {"r": m}, [safe, opt("x", mu=1.0)]) == {}
    risky = opt("risky", mu=5.0, fog=0.9)
    candidates = [opt("sold", mu=1.0, seats=0), opt("far", mu=1.0, arrive_h=40), opt("worse", mu=6.0, p_cancel=0.2),
                  opt("fl", mode="flight", mu=1.0)]           # flight not allowed and not relaxable
    assert engine.compute_backups({"legs": {"r": risky}}, {"r": m}, [risky] + candidates) == {}


# ------------------------------------------------------------------ is_plausible_measurement
STATE = {"delayMean": 40 * 60, "delayVar": (10 * 60) ** 2, "t": T0}


@pytest.mark.parametrize("delay", [-1, 48 * H + 1, float("nan"), float("inf"), None])
def test_rejects_impossible_values(delay):
    assert engine.is_plausible_measurement(STATE, delay, T0 + H) is False


def test_rate_limits_per_30_minutes():
    half_hour = T0 + 30 * 60
    slack = 30 * 60
    assert engine.is_plausible_measurement(STATE, 40 * 60 + 90 * 60 + slack, half_hour)          # at the limit
    assert not engine.is_plausible_measurement(STATE, 40 * 60 + 90 * 60 + slack + 60, half_hour)
    assert engine.is_plausible_measurement(STATE, 40 * 60 - 30 * 60 - 10 * 60, half_hour)        # -40 ok (slack)
    assert not engine.is_plausible_measurement(STATE, 0, T0 + 5 * 60)                            # -40 in 5 min


def test_slack_grows_with_estimate_uncertainty():
    unsure = {**STATE, "delayVar": (40 * 60) ** 2}                                               # sd 40 -> slack 80
    assert engine.is_plausible_measurement(unsure, 40 * 60 + 75 * 60, T0)
    assert not engine.is_plausible_measurement(STATE, 40 * 60 + 75 * 60, T0)


def test_long_silence_allows_big_jump():
    assert engine.is_plausible_measurement(STATE, 290 * 60, T0 + 3 * H)     # +250 min after 3 h: plausible
