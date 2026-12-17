"""Smoke test: the engine finds a feasible plan for the contract fixture group on mock data."""
import copy
from datetime import datetime, timedelta, timezone

import engine
from converge_common import models

IST = timezone(timedelta(hours=5, minutes=30))


def test_solve_fixture_group_is_feasible(options, group_fixture):
    members = {m["memberId"]: copy.deepcopy(m) for m in group_fixture["membersFull"]}
    members["sana"]["hard"]["noOvernight"] = False

    lo = int(datetime(2026, 12, 22, tzinfo=IST).timestamp())
    hi = int(datetime(2026, 12, 25, tzinfo=IST).timestamp())   # arriving 22-24 Dec IST inclusive
    opts = [o for o in options if lo <= o["arrive"] < hi and o.get("seatsLeft", 1) > 0]
    assert opts, "mock dataset has no options arriving 22-24 Dec"

    res = engine.solve(members, opts, mc_runs=200)

    assert res["feasible"] is True, res["blocked"]
    assert res["blocked"] == []
    assert {p["label"] for p in res["plans"]} == set(models.PLAN_LABELS)
    for plan in res["plans"]:
        assert set(plan["legs"]) == set(members)
        for member_id, leg in plan["legs"].items():
            assert leg["origin"] in models.CITY_CODES
            assert leg["origin"] == members[member_id]["origin"]
            assert leg["mode"] in models.MODES
