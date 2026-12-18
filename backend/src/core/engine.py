"""Converge core engine: pure Python, no AWS calls, so it can be unit-tested locally.

Algorithms
  A2  smallest_windows     - smallest range covering one option per person (heap sweep)
  A3  candidate dates      - handled by the caller: run A2 per date in the shared window
  A4  fairness             - per-person regret relative to their own budget / limits
  B1  delay model          - mixture: cancellation probability + lognormal delay, fog-conditioned
  B2  monte_carlo          - P(everyone arrives by target), expected wait of early arrivals
  A5  negotiate            - counterfactual re-solve per relaxable constraint (constraint pricing)
  B3  kalman_update        - 1-D predict/update on a journey's delay, variance grows with staleness
  B4  alert_level          - tiered thresholds with hysteresis
"""
from __future__ import annotations

import heapq
import math
import random
from copy import deepcopy

MIN = 60  # seconds

# ----------------------------------------------------------------------------- A1 output shape
# member = {
#   "memberId": "rohan", "origin": "DEL", "budget": 6000,
#   "hard": {"modes": ["train", "flight"], "noOvernight": False, "earliestDepart": "...", "latestArrive": "..."},
#   "soft": {"weights": {"cost": 40, "time": 20, "comfort": 20, "wait": 20}},
#   "relaxable": ["noOvernight", "budget+15%", "modes+bus"]
# }

# ----------------------------------------------------------------------------- filtering
def feasible_options(member: dict, options: list[dict]) -> list[dict]:
    hard = member.get("hard", {})
    modes = set(hard.get("modes") or ["flight", "train", "bus"])
    out = []
    for o in options:
        if o["origin"] != member["origin"] or o["mode"] not in modes:
            continue
        if o["price"] > member["budget"]:
            continue
        if hard.get("noOvernight") and o.get("overnight"):
            continue
        if hard.get("earliestDepart") and o["depart"] < hard["earliestDepart"]:
            continue
        if hard.get("latestArrive") and o["arrive"] > hard["latestArrive"]:
            continue
        out.append(o)
    return out


# ----------------------------------------------------------------------------- A2
def smallest_windows(options_by_person: dict[str, list[dict]], k: int = 25) -> list[dict]:
    """Sweep all options sorted by arrival; keep a min-heap with one pointer per person.
    Every time the window [min, max] covers everyone, record it. O(N log P)."""
    people = list(options_by_person)
    lists = {p: sorted(options_by_person[p], key=lambda o: o["arrive"]) for p in people}
    if any(not lists[p] for p in people):
        return []
    heap, cur_max = [], -math.inf
    idx = {p: 0 for p in people}
    for p in people:
        a = lists[p][0]["arrive"]
        heapq.heappush(heap, (a, p))
        cur_max = max(cur_max, a)
    windows = []
    while True:
        lo, p = heap[0]
        windows.append({"start": lo, "end": cur_max, "span": cur_max - lo})
        idx[p] += 1
        if idx[p] >= len(lists[p]):
            break
        heapq.heapreplace(heap, (lists[p][idx[p]]["arrive"], p))
        cur_max = max(cur_max, lists[p][idx[p]]["arrive"])
    windows.sort(key=lambda w: w["span"])
    # de-duplicate near-identical windows
    seen, out = set(), []
    for w in windows:
        key = (w["start"] // (30 * MIN), w["end"] // (30 * MIN))
        if key not in seen:
            seen.add(key)
            out.append(w)
        if len(out) >= k:
            break
    return out


def plan_for_window(window: dict, options_by_person: dict, members: dict) -> dict | None:
    """Inside a window, pick each person's best option by their own soft weights."""
    legs = {}
    for p, opts in options_by_person.items():
        inside = [o for o in opts if window["start"] <= o["arrive"] <= window["end"]]
        if not inside:
            return None
        w = members[p].get("soft", {}).get("weights", {"cost": 50, "time": 30, "comfort": 20})
        legs[p] = min(inside, key=lambda o: personal_cost(o, members[p], w))
    return {"legs": legs, "window": window}


def personal_cost(o: dict, m: dict, w: dict) -> float:
    cost = o["price"] / max(m["budget"], 1)
    time = o["duration"] / (24 * 3600)
    comfort = {"flight": 0.1, "train": 0.4, "bus": 0.8}.get(o["mode"], 0.5) + (0.3 if o.get("overnight") else 0)
    return w.get("cost", 0) * cost + w.get("time", 0) * time + w.get("comfort", 0) * comfort


# ----------------------------------------------------------------------------- B1 / B2
DEFAULT_RISK = {"pCancel": 0.01, "mu": 2.0, "sigma": 0.8}   # ~7 min median delay; used if an option has no risk


def sample_delay(o: dict, rng: random.Random) -> float:
    """One random delay for one journey, in SECONDS.

    Delay model (CONTRACTS.md §2 Option.risk): with probability pCancel the journey is cancelled
    (returned as math.inf, internal only, never serialised); otherwise delay minutes ~ LogNormal(mu, sigma).
    Missing risk fields fall back to DEFAULT_RISK.
    """
    r = {**DEFAULT_RISK, **(o.get("risk") or {})}
    if rng.random() < r["pCancel"]:          # draw 1: cancelled or not
        return math.inf
    return rng.lognormvariate(r["mu"], r["sigma"]) * MIN   # draw 2: how late (minutes -> seconds)


def monte_carlo(plan: dict, target: int, n: int = 2000, seed: int = 7) -> dict:
    """Simulate the plan n times; return Plan.risk = {pAllByTarget, pAnyCancelled, expectedWaitMin}.

    pAllByTarget:    share of runs where every leg arrives by `target` (a run with a cancellation counts as a miss).
    pAnyCancelled:   share of runs where at least one leg is cancelled.
    expectedWaitMin: over runs with no cancellation, the average time members wait for the last arrival;
                     None if every run had a cancellation. Output is JSON-safe (no inf / NaN).
    Deterministic: the same plan, target, n and seed always give the same result.
    """
    if n <= 0:
        raise ValueError("monte_carlo needs n >= 1")
    rng = random.Random(seed)                # private RNG: reproducible, unaffected by other code using `random`
    legs = list(plan["legs"].values())
    on_time = cancels = 0
    total_wait = 0.0                         # seconds, summed over non-cancelled runs
    for _ in range(n):
        arrivals = [o["arrive"] + sample_delay(o, rng) for o in legs]
        last = max(arrivals)
        if math.isinf(last):                 # any cancelled leg makes the latest arrival infinite
            cancels += 1
            continue
        if last <= target:
            on_time += 1
        total_wait += sum(last - a for a in arrivals) / len(arrivals)
    completed = n - cancels
    return {
        "pAllByTarget": round(on_time / n, 3),
        "pAnyCancelled": round(cancels / n, 3),
        "expectedWaitMin": round(total_wait / completed / MIN, 1) if completed else None,
    }


# ----------------------------------------------------------------------------- A4
def fairness(plan: dict, members: dict) -> dict:
    regrets = {}
    for p, o in plan["legs"].items():
        m = members[p]
        regrets[p] = round(0.6 * o["price"] / m["budget"] + 0.4 * min(o["duration"] / (30 * 3600), 1), 3)
    return {"regret": regrets, "maxRegret": max(regrets.values()), "worstOff": max(regrets, key=regrets.get)}


# ----------------------------------------------------------------------------- full solve
def solve(members: dict, options: list[dict], target_slack_min: int = 120, mc_runs: int = 2000) -> dict:
    by_person = {p: feasible_options(m, options) for p, m in members.items()}
    blocked = [p for p, opts in by_person.items() if not opts]
    if blocked:
        return {"feasible": False, "blocked": blocked, "plans": []}
    candidates = []
    for w in smallest_windows(by_person):
        plan = plan_for_window(w, by_person, members)
        if not plan:
            continue
        target = w["end"] + target_slack_min * MIN
        plan["target"] = target
        plan["risk"] = monte_carlo(plan, target, n=mc_runs)
        plan["fair"] = fairness(plan, members)
        plan["totalCost"] = sum(o["price"] for o in plan["legs"].values())
        candidates.append(plan)
    if not candidates:
        return {"feasible": False, "blocked": [], "plans": []}
    pick = {
        "tightest": min(candidates, key=lambda c: c["window"]["span"]),
        "cheapest": min(candidates, key=lambda c: c["totalCost"]),
        "safest": max(candidates, key=lambda c: c["risk"]["pAllByTarget"]),
        "fairest": min(candidates, key=lambda c: c["fair"]["maxRegret"]),
    }
    return {"feasible": True, "blocked": [], "plans": [{"label": k, **v} for k, v in pick.items()]}


def plan_score(plan: dict) -> float:
    """Lower is better. Used by the negotiator to compare counterfactuals."""
    return (plan["window"]["span"] / 3600) * 2 + plan["totalCost"] / 2000 + (1 - plan["risk"]["pAllByTarget"]) * 10 + plan["fair"]["maxRegret"] * 5


# ----------------------------------------------------------------------------- A5
def _add_mode(mode: str):
    def relax(m: dict) -> None:
        modes = m["hard"].get("modes")
        if modes and mode not in modes:      # empty/missing list already means "all modes": nothing to relax
            modes.append(mode)
    return relax


RELAXATIONS = {
    "noOvernight": lambda m: m["hard"].__setitem__("noOvernight", False),
    "budget+15%": lambda m: m.__setitem__("budget", round(m["budget"] * 1.15)),
    "modes+flight": _add_mode("flight"),
    "modes+bus": _add_mode("bus"),
    "modes+train": _add_mode("train"),
}
UNLOCKS = "unlocks a plan"
MAX_OFFERS = 5


def _reference_price(member: dict, options: list[dict]) -> int | None:
    """What this member would have paid without conceding: their cheapest originally feasible option,
    else their cheapest option from their origin at all, else None (nothing to compare with)."""
    pool = feasible_options(member, options) or [o for o in options if o["origin"] == member["origin"]]
    return min((o["price"] for o in pool), default=None)


def _compensation(plan: dict, member_id: str, members: dict, options: list[dict]) -> int | None:
    """Extra price the conceding member pays, split evenly across the others (integer INR, >= 0).
    None if there is nobody to share with, no reference price, or the share would push anyone over budget."""
    others = [q for q in members if q != member_id]
    ref = _reference_price(members[member_id], options)
    if not others or ref is None:
        return None
    share = max(round((plan["legs"][member_id]["price"] - ref) / len(others)), 0)
    if any(plan["legs"][q]["price"] + share > members[q]["budget"] for q in others):
        return None
    return share


def negotiate(members: dict, options: list[dict], mc_runs: int = 400) -> dict:
    """Constraint pricing (A5): for each member and each concession they marked relaxable, relax just that
    one constraint, re-solve, and price the concession by how much it improves the best group plan.

    gain = plan_score(best base plan) - plan_score(best plan after the concession)   (plan_score: lower is better)
           or "unlocks a plan" when the group had no plan before and has one after.
    Only concessions with a positive gain become offers. Offers are de-duplicated by (member, concession),
    sorted best first ("unlocks a plan" first, then lowest resulting score) and capped at MAX_OFFERS.
    Each offer matches CONTRACTS.md "Offer": {member, concession, gain, compensationPerOther, plan}.
    `members` is never mutated.
    """
    base = solve(members, options, mc_runs=mc_runs)
    base_score = min((plan_score(p) for p in base["plans"]), default=None)   # None = no base plan
    scored, seen = [], set()
    for p, m in members.items():
        for r in m.get("relaxable", []):
            if r not in RELAXATIONS or (p, r) in seen:
                continue
            seen.add((p, r))
            trial = deepcopy(members)
            RELAXATIONS[r](trial[p])
            if trial[p] == members[p]:                # concession changes nothing (e.g. mode already allowed)
                continue
            res = solve(trial, options, mc_runs=mc_runs)
            if not res["plans"]:
                continue
            best = min(res["plans"], key=plan_score)
            score = plan_score(best)
            if base_score is None:
                gain = UNLOCKS
            elif base_score - score > 0:
                gain = round(base_score - score, 2)
            else:
                continue                              # no improvement: not worth asking anyone for
            offer = {"member": p, "concession": r, "gain": gain,
                     "compensationPerOther": _compensation(best, p, members, options), "plan": best}
            scored.append((gain != UNLOCKS, score, offer))
    scored.sort(key=lambda t: (t[0], t[1]))
    return {"baseFeasible": base["feasible"], "offers": [o for *_, o in scored[:MAX_OFFERS]]}


# ----------------------------------------------------------------------------- B3
MEASUREMENT_NOISE = {"gps": (5 * MIN) ** 2, "official": (10 * MIN) ** 2, "checkin": (15 * MIN) ** 2}   # r, seconds^2
STATUS_MIN_FOG = {"stuck": 0.8, "crawling": 0.6}     # a check-in status implies at least this much "fog" for predict


def kalman_update(state: dict, now: int, measurement: dict | None, fog_level: float) -> dict:
    """1-D Kalman filter on one journey's delay (Journey.estimator in CONTRACTS.md §2).

    state:       {"delayMean": s, "delayVar": s^2, "t": epoch, "stalenessMin"?, "cancelled"?}
    now:         epoch of this update (signal ts, or the monitor's clock when there is no signal)
    measurement: None (time passes, no news) or {"source": "gps"|"official"|"checkin", "delay": s | None,
                 "status"?: "moving"|"crawling"|"stuck"}. A measurement with delay None (e.g. a 'stuck' check-in
                 without a number) only affects the predict step and does not reset staleness.
    fog_level:   0..1 fog at the journey (Journey.fogLevel).

    Predict: variance grows with elapsed time, faster in fog; the mean drifts up in fog.
    Update:  blend in the measured delay with gain K = var / (var + r), r from MEASUREMENT_NOISE.
    Returns a new state; other keys of `state` (e.g. "cancelled") are kept.
    """
    m = measurement or {}
    source, delay = m.get("source"), m.get("delay")
    if delay is not None and source not in MEASUREMENT_NOISE:
        raise ValueError(f"unknown measurement source {source!r}")

    fog = min(max(fog_level, 0.0), 1.0)
    if source == "checkin":
        fog = max(fog, STATUS_MIN_FOG.get(m.get("status"), 0.0))

    # ---- predict: only for time that has actually passed (late, out-of-order signals don't rewind the clock)
    dt_min = max((now - state["t"]) / MIN, 0)
    q_per_min = ((5 + 33 * fog) * MIN) ** 2 / 60   # sd grows ~5 min per sqrt(h) when clear, ~38 in dense fog
    drift = 0.15 * fog * MIN                        # fog tends to add delay over time (seconds per minute)
    mean = state["delayMean"] + drift * dt_min
    var = state["delayVar"] + q_per_min * dt_min

    # ---- update: only with a real number
    if delay is not None:
        r = MEASUREMENT_NOISE[source]
        k = var / (var + r)
        mean += k * (delay - mean)
        var *= 1 - k
        staleness = 0.0
    else:
        staleness = state.get("stalenessMin", 0) + dt_min

    return {**state, "delayMean": mean, "delayVar": var, "t": max(now, state["t"]),
            "stalenessMin": round(staleness, 1)}


# ----------------------------------------------------------------------------- B4
LEVELS = ["WATCH", "HEADS_UP", "ACT"]
UP = {"HEADS_UP": 0.30, "ACT": 0.60}
DOWN = {"HEADS_UP": 0.20, "ACT": 0.45}     # hysteresis: must fall clearly below to de-escalate


def alert_level(p_miss: float, minutes_until_fallback_closes: float | None, previous: str = "WATCH") -> str:
    urgent = minutes_until_fallback_closes is not None and minutes_until_fallback_closes < 90 and p_miss > 0.4
    if p_miss >= UP["ACT"] or urgent:
        return "ACT"
    if previous == "ACT" and p_miss >= DOWN["ACT"]:
        return "ACT"
    if p_miss >= UP["HEADS_UP"]:
        return "HEADS_UP"
    if previous in ("HEADS_UP", "ACT") and p_miss >= DOWN["HEADS_UP"]:
        return "HEADS_UP"
    return "WATCH"
