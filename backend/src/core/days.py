"""Day ladder (R13): rank the arrival days in the room's range, best first, so the chat agent can propose the best day
and, if anyone says no, move to the next-best day and ask everyone again.

score = 0.60 x fog safety (Monte Carlo chance everyone makes the meetup, fog-adjusted)
      + 0.25 x tourism calendar (MOCK assumption below, not real data)
      + 0.15 x cheapness (1 - plan cost / most expensive day's plan cost)
Each day's plan is the engine's best plan whose LAST arrival falls on that IST day, so every rung is a real plan that
passes engine.acceptable (12 h spread, >= 50% on time).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import engine

IST = timezone(timedelta(hours=5, minutes=30))
DAY = 86400
W_FOG, W_TOURISM, W_COST = 0.60, 0.25, 0.15
MAX_DAYS = 7
# MOCK tourism calendar for Goa in late December (our own assumption, labelled as such in the UI text): the Christmas
# weekend and the run-up to New Year's Eve score highest; any other day is 0.5.
TOURISM = {"12-24": 0.8, "12-25": 1.0, "12-26": 0.7, "12-27": 0.6, "12-28": 0.7, "12-29": 0.8, "12-30": 0.9, "12-31": 1.0}


def _day(epoch: float) -> str:
    return datetime.fromtimestamp(int(epoch), IST).date().isoformat()


def tourism_score(date: str) -> float:
    return TOURISM.get(date[5:], 0.5)


def rank_days(members: dict, options: list[dict], mc_runs: int = 400) -> list[dict]:
    """-> [{date, score, onTimePct, tourism, plan}] best day first (at most MAX_DAYS); [] if no day has a plan."""
    by_day = {}
    for o in options:
        by_day.setdefault(_day(o["arrive"]), []).append(o)
    rungs = []
    for date in sorted(by_day):
        lo = int(datetime.fromisoformat(date).replace(tzinfo=IST).timestamp())
        # everyone's last arrival on this day; earlier arrivals may be up to the 12 h spread before it
        day_opts = [o for o in options if lo - engine.MAX_SPREAD_SEC <= o["arrive"] < lo + DAY]
        res = engine.solve(members, day_opts, mc_runs=mc_runs)
        plans = [p for p in res["plans"] if _day(max(l["arrive"] for l in p["legs"].values())) == date]
        if plans:
            best = min(plans, key=engine.plan_score)
            rungs.append({"date": date, "plan": best})
    if not rungs:
        return []
    top_cost = max(r["plan"]["totalCost"] for r in rungs) or 1
    for r in rungs:
        p_all = float(r["plan"]["risk"]["pAllByTarget"])
        r["onTimePct"] = int(round(100 * p_all))
        r["tourism"] = tourism_score(r["date"])
        r["score"] = round(W_FOG * p_all + W_TOURISM * r["tourism"] + W_COST * (1 - r["plan"]["totalCost"] / top_cost), 3)
    rungs.sort(key=lambda r: -r["score"])
    return rungs[:MAX_DAYS]
