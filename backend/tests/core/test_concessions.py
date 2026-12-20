"""R9 deal finder (core/concessions.find_deals, CONTRACTS.md Offer + C3 fields). Small hand-built groups, MOCK options."""
import copy
import json
import time
from datetime import datetime, timedelta, timezone

import concessions
import engine

H = 3600
T0 = 1_797_000_000
IST = timezone(timedelta(hours=5, minutes=30))


def opt(oid, origin, mode, price, arrive_h, overnight=False, dur_h=10):
    arrive = T0 + arrive_h * H
    return {"optionId": oid, "origin": origin, "destination": "GOA", "mode": mode, "price": price,
            "depart": arrive - dur_h * H, "arrive": arrive, "duration": dur_h * H, "overnight": overnight,
            "risk": {"pCancel": 0.0, "mu": 1.0, "sigma": 0.3}}


def member(mid, origin, budget, modes, no_overnight=False, relaxable=(), earliest=None):
    hard = {"modes": list(modes), "noOvernight": no_overnight}
    if earliest is not None:
        hard["earliestDepart"] = earliest
    return {"memberId": mid, "origin": origin, "budget": budget, "hard": hard,
            "soft": {"weights": {"cost": 50, "time": 30, "comfort": 20}}, "relaxable": list(relaxable)}


def changes(offer):
    return [(c["member"], c["concession"]) for c in offer["concessions"]]


def test_undeclared_mode_is_tried_for_the_blocked_member():
    # Sana said trains only, no overnight; her only working option is an early-morning flight. She never said
    # "modes+flight" was relaxable, but the finder still tries it, and it's the smallest ask.
    members = {"a": member("a", "DEL", 9000, ["train"]),
               "s": member("s", "HYD", 6000, ["train"], no_overnight=True)}
    options = [opt("a1", "DEL", "train", 2000, 20), opt("s1", "HYD", "train", 900, 20, overnight=True),
               opt("s2", "HYD", "flight", 4300, 21, dur_h=2)]
    res = concessions.find_deals(members, options, mc_runs=50)
    assert res["baseFeasible"] is False
    first = res["offers"][0]
    assert changes(first) == [("s", "modes+flight")] and first["gain"] == engine.UNLOCKS
    assert first["plan"]["legs"]["s"]["optionId"] == "s2"
    assert ("s", "noOvernight") in [changes(o)[0] for o in res["offers"]]       # the overnight train is offered too, later


def test_budget_is_the_last_resort():
    # Two ways to unlock B: pay 15% more today, or leave a day earlier (same price). Dates must come first.
    early = T0 + 5 * H
    members = {"a": member("a", "DEL", 9000, ["train"]),
               "b": member("b", "BOM", 2000, ["train"], earliest=early)}
    options = [opt("a1", "DEL", "train", 2000, 20),
               opt("b1", "BOM", "train", 2200, 20),                                # today, over budget
               opt("b2", "BOM", "train", 1800, 21, dur_h=20)]                       # departs a day... before `early`
    res = concessions.find_deals(members, options, mc_runs=50)
    keys = [changes(o) for o in res["offers"]]
    assert keys[0] == [("b", "dates-1d")]
    assert [("b", "budget+15%")] in keys and keys.index([("b", "budget+15%")]) > 0


def test_declared_relaxations_are_cheaper_to_ask():
    members = {"a": member("a", "DEL", 9000, ["train"]),
               "s": member("s", "HYD", 6000, ["train"], no_overnight=True, relaxable=["noOvernight"])}
    options = [opt("a1", "DEL", "train", 2000, 20), opt("s1", "HYD", "train", 900, 20, overnight=True),
               opt("s2", "HYD", "flight", 4300, 21, dur_h=2)]
    first = concessions.find_deals(members, options, mc_runs=50)["offers"][0]
    assert changes(first) == [("s", "noOvernight")] and first["cost"] == 0.75   # 1.5 x 0.5 beats an undeclared flight (1.0)


def test_two_people_changing_a_little_is_found_when_no_single_change_works():
    # X needs a flight, Y needs overnight: both are blocked, so no single change works. The pair (1.0 + 1.5) is found.
    members = {"x": member("x", "DEL", 9000, ["train"]),
               "y": member("y", "MAA", 9000, ["train"], no_overnight=True)}
    options = [opt("x2", "DEL", "flight", 5000, 20, dur_h=2),                       # X has no train at all
               opt("y1", "MAA", "train", 1500, 20, overnight=True)]
    first = concessions.find_deals(members, options, mc_runs=50)["offers"][0]
    assert changes(first) == [("x", "modes+flight"), ("y", "noOvernight")] and first["cost"] == 2.5


def test_chip_in_is_reported_with_exact_amount_even_over_budget():
    # C pays 1500 instead of 900 -> extra 600, split 300 each; A's 2000 + 300 is 200 over A's 2100 budget.
    members = {"a": member("a", "DEL", 2100, ["train"]),
               "b": member("b", "MAA", 9000, ["train"]),
               "c": member("c", "HYD", 9000, ["train"], no_overnight=True, relaxable=["noOvernight"])}
    options = [opt("a1", "DEL", "train", 2000, 20), opt("b1", "MAA", "train", 2000, 20),
               opt("c1", "HYD", "train", 900, 40), opt("c2", "HYD", "train", 1500, 20, overnight=True)]
    first = concessions.find_deals(members, options, mc_runs=50)["offers"][0]
    assert changes(first) == [("c", "noOvernight")] and first["compensationPerOther"] == 300
    assert first["chipIn"] == [{"member": "a", "amountInr": 300, "overBudgetInr": 200},
                               {"member": "b", "amountInr": 300, "overBudgetInr": 0}]


def test_offers_match_contract_members_untouched_and_json_safe():
    members = {"a": member("a", "DEL", 9000, ["train"]),
               "s": member("s", "HYD", 6000, ["train"], no_overnight=True)}
    options = [opt("a1", "DEL", "train", 2000, 20), opt("s1", "HYD", "train", 900, 20, overnight=True)]
    before = copy.deepcopy(members)
    res = concessions.find_deals(members, options, mc_runs=50)
    assert members == before
    for o in res["offers"]:
        assert {"member", "concession", "gain", "compensationPerOther", "plan", "concessions", "cost", "chipIn"} == set(o)
        assert (o["member"], o["concession"]) == (o["concessions"][0]["member"], o["concessions"][0]["concession"])
        assert all(c["concession"] in concessions.WEIGHT for c in o["concessions"])
    json.dumps(res, allow_nan=False)
    assert len(res["offers"]) <= concessions.MAX_DEALS


def test_apply_shifts_dates_and_skips_no_ops():
    m = member("m", "DEL", 1000, [], earliest=T0)
    m["hard"]["latestArrive"] = T0 + 10 * H
    concessions.apply(m, "dates-2d")
    concessions.apply(m, "later+1d")
    assert m["hard"]["earliestDepart"] == T0 - 2 * concessions.DAY
    assert m["hard"]["latestArrive"] == T0 + 10 * H + concessions.DAY
    n = member("n", "DEL", 1000, [])
    concessions.apply(n, "dates-1d")
    concessions.apply(n, "modes+bus")                                             # [] already means every mode
    assert n == member("n", "DEL", 1000, [])


def test_fixture_group_is_fast_and_sana_overnight_comes_first(group_fixture, options):
    members = {m["memberId"]: copy.deepcopy(m) for m in group_fixture["membersFull"]}
    lo = int(datetime(2026, 12, 22, tzinfo=IST).timestamp())
    hi = int(datetime(2026, 12, 25, tzinfo=IST).timestamp())
    dec = [o for o in options if lo <= o["arrive"] < hi and o.get("seatsLeft", 1) > 0]
    t = time.perf_counter()
    res = concessions.find_deals(members, dec, mc_runs=200)
    assert time.perf_counter() - t < 30                                           # NegotiateFunction timeout is 120 s
    assert changes(res["offers"][0]) == [("sana", "noOvernight")]


def _rohan_case():
    # Rohan's trains arrive day 2 (h 40..44); he could leave 2 days earlier (arrive h 4). Sana's in-budget flight lands
    # h 2, a later one (h 42) costs 15% more; Arjun's only in-mode flight lands h 3, but a train arrives h 41.
    early = T0 - 10 * H
    members = {"rohan": member("rohan", "DEL", 3500, ["train"], earliest=early),
               "sana": member("sana", "HYD", 5000, ["flight"]),
               "arjun": member("arjun", "BOM", 4000, ["flight"])}
    options = [opt("r1", "DEL", "train", 1000, 40, dur_h=30), opt("r2", "DEL", "train", 1000, 4, dur_h=30),
               opt("s1", "HYD", "flight", 4700, 2, dur_h=2), opt("s2", "HYD", "flight", 5500, 42, dur_h=2),
               opt("a1", "BOM", "flight", 3900, 3, dur_h=2), opt("a2", "BOM", "train", 400, 41, dur_h=12)]
    return members, options


def test_align_moves_everyone_else_towards_the_anchor():
    members, options = _rohan_case()
    members["rohan"]["hard"]["earliestDepart"] = T0 + 0 * H             # r2 departs before this: only r1 (h 40) is left
    ch = concessions.align_changes(members, options, "rohan")
    assert sorted((c["member"], c["concession"]) for c in ch) == [("arjun", "modes+train"), ("sana", "budget+15%")]


def test_every_person_in_the_best_deal_has_a_fallback_without_them():
    members, options = _rohan_case()
    members["rohan"]["hard"]["earliestDepart"] = T0 + 0 * H
    res = concessions.find_deals(members, options, mc_runs=50)
    first = res["offers"][0]
    for mid in {c["member"] for c in first["concessions"]}:
        assert any(mid not in {c["member"] for c in o["concessions"]} for o in res["offers"][1:]), mid
    keys = [sorted(changes(o)) for o in res["offers"]]
    assert [("arjun", "modes+train"), ("sana", "budget+15%")] in keys               # "align with Rohan" is on the list


def test_three_different_dates_meet_in_the_middle():
    # A must arrive by h 10, B by h 34, C can't leave before h 60: no single person or pair can close the gap, but
    # everyone moving a little (A arrives up to 2 days later, B 1 day later, C leaves 2 days earlier) meets around h 52.
    members = {"a": member("a", "BOM", 9000, ["train"]), "b": member("b", "BLR", 9000, ["train"]),
               "c": member("c", "DEL", 9000, ["train"], earliest=T0 + 60 * H)}
    members["a"]["hard"]["latestArrive"] = T0 + 10 * H
    members["b"]["hard"]["latestArrive"] = T0 + 34 * H
    options = [opt("a1", "BOM", "train", 900, 8), opt("a2", "BOM", "train", 900, 52),
               opt("b1", "BLR", "train", 900, 30), opt("b2", "BLR", "train", 900, 53),
               opt("c1", "DEL", "train", 900, 51, dur_h=20), opt("c2", "DEL", "train", 900, 90, dur_h=20)]
    res = concessions.find_deals(members, options, mc_runs=50)
    assert res["offers"], "meet-in-the-middle deal expected"
    assert sorted(changes(res["offers"][0])) == [("a", "later+2d"), ("b", "later+1d"), ("c", "dates-2d")]
    trips = [tuple(sorted((m, l["optionId"]) for m, l in o["plan"]["legs"].items())) for o in res["offers"]]
    assert len(trips) == len(set(trips))                                             # no duplicate journeys


def test_fog_prone_leg_gets_a_later_meetup_instead_of_failing():
    # One leg has a ~3.4 h median delay: meeting 2 h after the last arrival fails the 50% bar, 4 h passes.
    members = {"a": member("a", "DEL", 9000, ["train"]), "b": member("b", "BOM", 9000, ["train"])}
    slow = opt("a1", "DEL", "train", 900, 20, dur_h=30)
    slow["risk"] = {"pCancel": 0.0, "mu": 5.33, "sigma": 0.5}
    res = engine.solve(members, [slow, opt("b1", "BOM", "train", 900, 20)], mc_runs=400)
    assert res["feasible"] is True
    plan = res["plans"][0]
    assert plan["target"] == plan["window"]["end"] + engine.MAX_MEETUP_BUFFER_MIN * 60
    assert plan["risk"]["pAllByTarget"] >= engine.MIN_P_ALL_BY_TARGET


def test_avoid_skips_only_that_mode_on_that_day():
    m = member("s", "HYD", 9000, ["flight", "bus"])
    bus_d1, bus_d2, fl_d1 = opt("b1", "HYD", "bus", 900, 20), opt("b2", "HYD", "bus", 900, 44), opt("f1", "HYD", "flight", 4000, 20, dur_h=2)
    m["hard"]["avoid"] = [{"mode": "bus", "date": engine._ist_day(bus_d1["depart"])}]
    ids = {o["optionId"] for o in engine.feasible_options(m, [bus_d1, bus_d2, fl_d1])}
    assert ids == {"b2", "f1"}                                      # the bus a day later and the flight that day stay open


def test_rank_days_prefers_fog_safe_and_holiday_days():
    import days
    from datetime import datetime
    d = lambda day, h: int(datetime(2026, 12, day, h, tzinfo=IST).timestamp())     # noqa: E731
    def o(oid, origin, arrive, price, mu=1.0):
        x = {"optionId": oid, "origin": origin, "destination": "GOA", "mode": "train", "price": price,
             "depart": arrive - 10 * H, "arrive": arrive, "duration": 10 * H, "overnight": False,
             "risk": {"pCancel": 0.0, "mu": mu, "sigma": 0.3}}
        return x
    members = {"a": member("a", "DEL", 9000, ["train"]), "b": member("b", "BOM", 9000, ["train"])}
    options = [o("a24", "DEL", d(24, 10), 1000, mu=6.5), o("b24", "BOM", d(24, 11), 1000),     # 24th: foggy -> fails
               o("a25", "DEL", d(25, 10), 1000), o("b25", "BOM", d(25, 11), 1000),             # Christmas, clear
               o("a27", "DEL", d(27, 10), 1000), o("b27", "BOM", d(27, 11), 1000)]             # clear, lower calendar
    rungs = days.rank_days(members, options, mc_runs=200)
    assert [r["date"] for r in rungs] == ["2026-12-25", "2026-12-27"]                    # foggy 24th never passes
    assert rungs[0]["tourism"] == 1.0 and rungs[0]["score"] > rungs[1]["score"]
