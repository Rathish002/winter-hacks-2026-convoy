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
  C1  forecast_arrival     - (v1.1) segment-by-segment forward delay forecast with fog at time of passage
  C2  reroute_options      - (v1.1) stay / reroute via hub / shift meetup, ranked by score_alternative
"""
from __future__ import annotations

import heapq
import math
import random
from copy import deepcopy
from datetime import datetime, timedelta, timezone

MIN = 60  # seconds

# ----------------------------------------------------------------------------- A1 output shape
# member = {
#   "memberId": "rohan", "origin": "DEL", "budget": 6000,
#   "hard": {"modes": ["train", "flight"], "noOvernight": False, "earliestDepart": "...", "latestArrive": "..."},
#   "soft": {"weights": {"cost": 40, "time": 20, "comfort": 20, "wait": 20}},
#   "relaxable": ["noOvernight", "budget+15%", "modes+bus"]
# }

# ----------------------------------------------------------------------------- filtering
def _ist_day(epoch: float) -> str:
    return datetime.fromtimestamp(int(epoch), timezone(timedelta(hours=5, minutes=30))).date().isoformat()


def feasible_options(member: dict, options: list[dict]) -> list[dict]:
    hard = member.get("hard", {})
    modes = set(hard.get("modes") or ["flight", "train", "bus"])
    avoid = {(a["mode"], a["date"]) for a in hard.get("avoid") or []}   # declined in the chat: that mode, that day only
    out = []
    for o in options:
        if o["origin"] != member["origin"] or o["mode"] not in modes:
            continue
        if avoid and (o["mode"], _ist_day(o["depart"])) in avoid:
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


MODE_COMFORT = {"flight": 0, "train": 1, "bus": 2}     # lower = more comfortable (same order as personal_cost)
DOMINANCE_SLACK_MIN = 60


def _dominates(a: dict, b: dict) -> bool:
    """a is at least as good as b on every axis and strictly better on one."""
    if not (b["arrive"] - DOMINANCE_SLACK_MIN * MIN <= a["arrive"] <= b["arrive"]):
        return False
    ca, cb = MODE_COMFORT.get(a["mode"], 1), MODE_COMFORT.get(b["mode"], 1)
    oa, ob = bool(a.get("overnight")), bool(b.get("overnight"))
    if a["price"] > b["price"] or ca > cb or (oa and not ob):
        return False
    return (a["arrive"], a["price"], ca, oa) != (b["arrive"], b["price"], cb, ob)


def dominance_prune(options: list[dict]) -> list[dict]:
    """Drop options that another option of the SAME origin dominates (R1 spec item 2): it arrives no later, costs
    no more, is as comfortable (mode) and is not overnight when this one is not, and is strictly better somewhere.

    Deviation from the spec: "arrive <=" is limited to arriving at most DOMINANCE_SLACK_MIN earlier. For a group
    meetup a much earlier arrival is not simply better (it can widen the window everyone must fit in), so pruning
    late options by any earlier one would hide the tightest plans. Exact duplicates keep the first one.
    Order of the survivors is preserved. O(n^2) per origin; n is small (tens of options per person).
    """
    out, seen = [], set()
    for b in options:
        key = (b["origin"], b["mode"], b["arrive"], b["price"], bool(b.get("overnight")))
        if key in seen:
            continue                                             # exact duplicate of a kept option
        if any(a is not b and a["origin"] == b["origin"] and _dominates(a, b) for a in options):
            continue
        seen.add(key)
        out.append(b)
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
MAX_SPREAD_SEC = 12 * 3600     # "arrive together" = the first and last arrival are at most 12 h apart
MIN_P_ALL_BY_TARGET = 0.5      # ... and at least a 50% chance (Monte Carlo, fog-adjusted) that all make the meetup


def acceptable(plan: dict) -> bool:
    """The pass/fail test a plan must meet before it is ranked (plan_score only ranks plans that pass)."""
    return plan["window"]["span"] <= MAX_SPREAD_SEC and plan["risk"]["pAllByTarget"] >= MIN_P_ALL_BY_TARGET


MAX_MEETUP_BUFFER_MIN = 240   # if no plan passes with the normal buffer, try meeting up to 4 h after the last arrival


def solve(members: dict, options: list[dict], target_slack_min: int = 120, mc_runs: int = 2000) -> dict:
    by_person = {p: dominance_prune(feasible_options(m, options)) for p, m in members.items()}
    blocked = [p for p, opts in by_person.items() if not opts]
    if blocked:
        return {"feasible": False, "blocked": blocked, "plans": []}
    windows = [w for w in smallest_windows(by_person) if w["span"] <= MAX_SPREAD_SEC]   # too far apart: not "together"
    candidates = []
    # a fog-prone leg (e.g. a Delhi train in December) can make "everyone by last arrival + 2 h" unlikely; a later
    # meetup gives it a buffer. The normal buffer wins whenever it works; the wait shows up in risk.expectedWaitMin.
    for slack in sorted({target_slack_min, max(target_slack_min, MAX_MEETUP_BUFFER_MIN)}):
        for w in windows:
            plan = plan_for_window(w, by_person, members)
            if not plan:
                continue
            target = w["end"] + slack * MIN
            plan["target"] = target
            plan["risk"] = monte_carlo(plan, target, n=mc_runs)
            plan["fair"] = fairness(plan, members)
            plan["totalCost"] = sum(o["price"] for o in plan["legs"].values())
            if acceptable(plan):              # pass/fail first; only passing plans are ranked below
                candidates.append(plan)
        if candidates:
            break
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


# ----------------------------------------------------------------------------- backups (R1 spec item 4)
BACKUP_MIN_FOG_EXPOSURE = 0.3
BACKUP_MIN_P_CANCEL = 0.03


def _risk(o: dict) -> dict:
    return {**DEFAULT_RISK, **(o.get("risk") or {})}


def compute_backups(plan: dict, members: dict, options: list[dict], horizon_h: int = 8) -> dict:
    """Plan B per risky leg: {memberId: Option} (with "needsConcession" when it needs one of the member's relaxations).

    A leg is risky if risk.fogExposure >= 0.3 or pCancel >= 0.03. A backup has the same origin, a different optionId,
    arrives within horizon_h of the leg's planned arrival, has seatsLeft > 0, is less risky (lower mu, or lower
    pCancel) and either satisfies the member's hard constraints or becomes feasible with ONE relaxable item.
    Preference: no concession first, then lowest mu, then lowest price. Members without a risky leg or without a
    usable backup are left out. Returned options are copies; inputs are not modified.
    """
    backups = {}
    for p, leg in plan["legs"].items():
        lr = _risk(leg)
        if lr.get("fogExposure", 0) < BACKUP_MIN_FOG_EXPOSURE and lr["pCancel"] < BACKUP_MIN_P_CANCEL:
            continue
        m = members[p]
        variants = [(None, m)]
        for r in m.get("relaxable", []):
            if r in RELAXATIONS:
                trial = deepcopy(m)
                RELAXATIONS[r](trial)
                if trial != m:
                    variants.append((r, trial))
        best = None
        for o in options:
            orr = _risk(o)
            if (o["origin"] != leg["origin"] or o["optionId"] == leg["optionId"] or o.get("seatsLeft", 1) <= 0
                    or abs(o["arrive"] - leg["arrive"]) > horizon_h * HOUR
                    or not (orr["mu"] < lr["mu"] or orr["pCancel"] < lr["pCancel"])):
                continue
            concession = next((r for r, mv in variants if feasible_options(mv, [o])), False)
            if concession is False:
                continue
            key = (concession is not None, orr["mu"], o["price"])
            if best is None or key < best[0]:
                best = (key, o, concession)
        if best:
            _, o, concession = best
            backups[p] = {**deepcopy(o), **({"needsConcession": concession} if concession else {})}
    return backups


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
MAX_DELAY_SEC = 48 * 3600
MAX_GAIN_PER_30MIN = 90 * MIN        # a train can fall behind at most 90 min per 30 min (stopped + slack)
MAX_RECOVERY_PER_30MIN = 30 * MIN    # ... and catch up at most 30 min per 30 min
PLAUSIBLE_SLACK_MIN = 30             # tolerance for estimate error at (almost) zero elapsed time


def is_plausible_measurement(state: dict, delay_sec: float, ts: int) -> bool:
    """Gate a delay measurement before kalman_update (R1 spec item 5).

    Rejects: negative delays, delays over 48 h, and changes vs the current estimate faster than +90 min / -30 min
    per 30 min elapsed since state["t"]. Beyond the spec, every change gets a tolerance of
    max(PLAUSIBLE_SLACK_MIN, 2 x current sd), because the estimate itself is uncertain: without it a reading
    taken moments after the last update, slightly off the estimate, would be thrown away.
    Note for callers: the rate limits assume `ts` is the real measurement time. A demo replay that sends big jumps
    seconds apart must send realistic (back-dated) timestamps or skip this gate.
    """
    if delay_sec is None or not math.isfinite(delay_sec) or delay_sec < 0 or delay_sec > MAX_DELAY_SEC:
        return False
    elapsed_30 = max(ts - state["t"], 0) / (30 * MIN)
    slack = max(PLAUSIBLE_SLACK_MIN * MIN, 2 * math.sqrt(max(state.get("delayVar", 0), 0)))
    change = delay_sec - state["delayMean"]
    return -(MAX_RECOVERY_PER_30MIN * elapsed_30 + slack) <= change <= MAX_GAIN_PER_30MIN * elapsed_30 + slack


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


# ============================================================================= v1.1 (CONTRACTS.md §7)
# Forward delay forecast and in-transit replanning. Pure stdlib: callers pass hubs, fog_at, options and the
# taxi / fogDelayTable config from shared/contracts/hubs.json. No AWS calls, no file reads.
IST = timezone(timedelta(hours=5, minutes=30))
HOUR = 3600
MAX_RECOVERY_MIN = 15      # clear weather can win back at most this much delay over the rest of a journey


def _hhmm(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, IST).strftime("%H:%M")


# ----------------------------------------------------------------------------- C0 helpers (CLAUDE WRITES)
def fog_delay_rate(fog: float, table: list[dict]) -> tuple[float, float]:
    """(extra minutes, sd minutes) per SCHEDULED hour of travel at this fog level, from hubs.json fogDelayTable.

    Uses the first row (highest minFog first) with fog >= minFog. Negative minutes = recovery in clear weather.
    A fog level below every row (only possible with a custom table) gives (0, 0).
    """
    for row in sorted(table, key=lambda r: r["minFog"], reverse=True):
        if fog >= row["minFog"]:
            return row["minPerScheduledHour"], row["sdPerScheduledHour"]
    return 0.0, 0.0


def taxi_segment(hub: dict, depart_epoch: int, taxi_cfg: dict) -> dict:
    """Segment (CONTRACTS.md §7.2) for a taxi from a hub to Goa, leaving at depart_epoch.

    duration = pickupMin + roadKmToGoa / kmPerHour hours; price = roadKmToGoa x pricePerKm (integer INR).
    """
    duration = taxi_cfg["pickupMin"] * MIN + hub["roadKmToGoa"] / taxi_cfg["kmPerHour"] * HOUR
    arrive = int(round(depart_epoch + duration))
    return {
        "mode": "taxi", "from": hub["code"], "to": "GOA", "depart": int(depart_epoch), "arrive": arrive,
        "price": int(round(hub["roadKmToGoa"] * taxi_cfg["pricePerKm"])), "risk": dict(taxi_cfg["risk"]),
        "label": f"Taxi {hub['name']}→Goa {_hhmm(depart_epoch)}–{_hhmm(arrive)}",
    }


# ----------------------------------------------------------------------------- C1 forecast (YOU WRITE)
def forecast_arrival(estimate: dict, journey: dict, hubs: list[dict], fog_at, now: int, table: list[dict],
                     corr: float = 0.5) -> dict:
    """Forecast the delay at Goa, segment by segment, using the fog at each hub AT THE TIME the train passes it.

    estimate: {"delayMean": s, "delayVar": s^2}, from kalman_update (delay accumulated so far).
    journey:  {"depart": epoch, "scheduledArrive": epoch}
    hubs:     ordered hubs of this route from hubs.json routes["<origin>-<mode>"] (progress 0..1); Goa is progress 1.
    fog_at:   fog_at(hub_code, epoch) -> (fog 0..1, source), source in FogSource ("metar"|"forecast"|"baseline"|"demo").
    table:    hubs.json fogDelayTable, read through fog_delay_rate().
    corr:     how strongly fog errors on different segments move together (0 = independent, 1 = fully shared).

    1. Current progress p = clamp((now - depart) / ((scheduledArrive - depart) + delayMean), 0, 1).
    2. Remaining segments: current position -> next hub ahead -> ... -> GOA. Scheduled seconds of a segment
       = (progress_end - progress_start) x scheduled duration.
    3. Walk the segments in order. The first starts at `now`, each later one at the previous one's predicted end.
       fog = fog_at(segment end hub, mid-time of the segment); extra = rate x scheduled hours; sd = sd_rate x hours.
    4. delay = delayMean + sum(extra), never below 0;
       var   = delayVar + sum(sd_i^2) + corr x (sum(sd_i))^2 - corr x sum(sd_i^2).
    Returns (CONTRACTS.md §7.4) {"forecastDelayMin", "forecastSdMin", "etaEpoch", "nextHub", "fogAhead"},
    with fogAhead = [{"hub", "at", "fog", "source"}, ...] in travel order. JSON-safe.

    Design choices beyond the spec:
    - Clear-weather recovery (negative rates) wins back at most MAX_RECOVERY_MIN in total; fog delay is uncapped.
      Without this, -3 min/h over ~23 h would erase over an hour of delay, which timetables cannot absorb.
    - The predicted delay never drops below 0 at any point along the way.
    - fogAhead lists route hubs only (not the destination), like fixtures/live_act.json; the last segment still
      uses the fog at the destination ("GOA").
    """
    scheduled = journey["scheduledArrive"] - journey["depart"]          # seconds
    if scheduled <= 0:
        raise ValueError("journey must have scheduledArrive > depart")
    delay = max(estimate["delayMean"], 0.0)
    p = min(max((now - journey["depart"]) / (scheduled + delay), 0.0), 1.0)

    # Segment end points still ahead: hubs beyond p, then the destination at progress 1.
    ends = [] if p >= 1 else [h for h in sorted(hubs, key=lambda h: h["progress"]) if h["progress"] > p]
    if p < 1:
        ends.append({"code": "GOA", "progress": 1.0, "_destination": True})

    t, prev = float(now), p
    recovery_left = MAX_RECOVERY_MIN * MIN
    sds, fog_ahead = [], []
    for end in ends:
        sched_s = (end["progress"] - prev) * scheduled                 # scheduled seconds of this segment
        mid = t + sched_s / 2                                         # when the train is roughly halfway there
        fog, source = fog_at(end["code"], int(mid))
        fog = min(max(fog, 0.0), 1.0)
        rate_min, sd_min = fog_delay_rate(fog, table)                 # per scheduled hour
        extra = rate_min * MIN * sched_s / HOUR                       # seconds (negative = recovery)
        if extra < 0:
            extra = max(extra, -recovery_left, -delay)                # capped recovery; delay never below 0
            recovery_left += extra
        delay += extra
        sds.append(sd_min * MIN * sched_s / HOUR)
        if not end.get("_destination"):
            fog_ahead.append({"hub": end["code"], "at": int(mid), "fog": round(fog, 2), "source": source})
        t += sched_s + extra                                          # next segment starts when this one ends
        prev = end["progress"]

    sum_sd, sum_sq = sum(sds), sum(s * s for s in sds)
    var = estimate["delayVar"] + sum_sq + corr * sum_sd ** 2 - corr * sum_sq
    return {
        "forecastDelayMin": round(delay / MIN),
        "forecastSdMin": round(math.sqrt(max(var, 0.0)) / MIN),
        "etaEpoch": int(round(journey["scheduledArrive"] + delay)),
        "nextHub": fog_ahead[0]["hub"] if fog_ahead else None,
        "fogAhead": fog_ahead,
    }


# ----------------------------------------------------------------------------- C2 reroute (YOU WRITE)
def reroute_options(journey: dict, forecast: dict, hubs: list[dict], options: list[dict], member: dict,
                    target_epoch: int, now: int, taxi_cfg: dict, table: list[dict]) -> list[dict]:
    """Generate and rank in-transit alternatives (CONTRACTS.md §7.2 Alternative) for one travelling member.

    Always includes:
      stay        segments [], arriveEpoch = forecast etaEpoch, extraCost 0.
      shiftMeetup newTargetEpoch = forecast etaEpoch + 30 min; pOnTime measured against the new target.
    For every hub AHEAD of the current position (hub ETA = depart + progress x scheduled duration + forecast delay
    up to that hub):
      flight  Options with origin == hub.airport, mode "flight", seatsLeft > 0, departing at or after
              hub ETA + transferMinToAirport + 40 min -> kind "reroute", segments [train to hub, flight].
      taxi    taxi_segment(hub, hub ETA + 20 min) -> kind "reroute", segments [train to hub, taxi].
    Member constraints: a mode outside hard.modes is allowed only if "modes+<mode>" is in relaxable
    (then needsConcession = that relaxation); taxi counts as road (allowed if "bus" is allowed or via "modes+bus").
    Over budget: kept only if extraCost <= 15% of budget and "budget+15%" is relaxable.
    pOnTime: Monte Carlo over the segments with sample_delay (a delay pushes all later segments; a flight is missed
    if the train reaches the hub after flight depart - transferMinToAirport) against target_epoch.
    Returns at most 4 alternatives, sorted by score_alternative (lowest first), each with a plain-text summary.

    Design choices beyond the spec:
    - Budget, in transit: an alternative that takes the member over budget (booked price + extraCost > budget) is
      kept whenever "budget+15%" is relaxable, without the 15% ceiling: mid-trip a flight is never within 15% of a
      train budget, and the spec's own test expects the Vadodara flight. extraCost is always shown in full. With no
      budget relaxation, over-budget alternatives are dropped.
    - needsConcession holds one Relaxation (contract): the mode concession wins over the budget one.
    - Result = stay + shiftMeetup + the best REROUTE_SLOTS reroutes, sorted by score (so at most 4).
    - Hub ETAs come from forecast["fogAhead"] (see _hub_etas); `table` is unused but kept for the spec signature.
    - Real-world timing (stricter than the spec's "+ transfer + 40 min"):
      * a hub is only offered if its decision deadline (hub ETA - BOOKING_LEAD_MIN) is still ahead of `now`:
        the traveller must decide and book before the train reaches the hub;
      * transferMinToAirport is the station -> airport RIDE; a flight is usable only if it departs at or after
        hub ETA + ride + AIRPORT_LEAD_MIN (be at the airport 2 h before departure), and in the Monte Carlo it is
        missed when the train reaches the hub later than depart - ride - AIRPORT_LEAD_MIN.
    """
    rng = random.Random(7)
    eta, sd = forecast["etaEpoch"], max(forecast["forecastSdMin"], 1) * MIN
    by_code = {h["code"]: h for h in hubs}
    out = []

    # --- stay and shiftMeetup: the train's own arrival distribution (normal around the forecast)
    arrivals = [eta + rng.gauss(0, sd) for _ in range(REROUTE_MC_RUNS)]
    late = _fmt_delay(eta - journey["scheduledArrive"])
    out.append(_alternative("stay", None, [], eta, 0, _share(arrivals, target_epoch), None, None,
                            f"Stay on the train; reach Goa about {_hhmm(eta)} ({late} late)"))
    new_target = max(eta + SHIFT_MEETUP_MIN * MIN, target_epoch)      # never move the meetup earlier
    out.append(_alternative("shiftMeetup", None, [], eta, 0, _share(arrivals, new_target), None, new_target,
                            f"Stay on the train; the group meets at {_hhmm(new_target)} instead of "
                            f"{_hhmm(target_epoch)}"))

    # --- reroutes via hubs ahead
    reroutes = []
    for code, hub_eta in _hub_etas(journey, forecast, by_code).items():
        if hub_eta - BOOKING_LEAD_MIN * MIN < now:
            continue                                     # too late to decide and book before reaching this hub
        hub = by_code[code]
        sd_hub = sd * math.sqrt(min(max((hub_eta - now) / max(eta - now, 1), 0.0), 1.0))
        train = {"mode": "train", "from": journey.get("origin", ""), "to": code, "depart": journey["depart"],
                 "arrive": hub_eta, "price": 0, "risk": dict(journey.get("risk") or DEFAULT_RISK),
                 "label": f"Stay on train to {hub['name']} (ETA {_hhmm(hub_eta)})"}
        legs = []
        if hub.get("airport") and hub.get("transferMinToAirport") is not None:
            earliest = hub_eta + (hub["transferMinToAirport"] + AIRPORT_LEAD_MIN) * MIN
            for o in options:
                if (o["mode"] == "flight" and o["origin"] == hub["airport"] and o.get("seatsLeft", 1) > 0
                        and o["depart"] >= earliest):
                    seg = {"mode": "flight", "from": o["origin"], "to": o.get("destination", "GOA"),
                           "depart": o["depart"], "arrive": o["arrive"], "price": o["price"],
                           "risk": dict(o.get("risk") or DEFAULT_RISK),
                           "label": f"Flight {o['origin']}→Goa {_hhmm(o['depart'])}–{_hhmm(o['arrive'])}"}
                    legs.append(("flight", seg, f"Get off at {hub['name']} ({_hhmm(hub_eta)}), fly "
                                                f"{_hhmm(o['depart'])}, reach Goa {_hhmm(o['arrive'])}"))
        taxi = taxi_segment(hub, hub_eta + TAXI_WAIT_MIN * MIN, taxi_cfg)
        legs.append(("bus", taxi, f"Get off at {hub['name']} ({_hhmm(hub_eta)}), taxi to Goa, "
                                  f"reach about {_hhmm(taxi['arrive'])}"))

        for mode, seg, summary in legs:                  # taxi is checked as "bus" (road)
            concession = _concession(member, mode, journey.get("price", 0) + seg["price"])
            if concession is False:
                continue
            p = _reroute_on_time(rng, hub_eta, sd_hub, seg, hub, target_epoch)
            reroutes.append(_alternative("reroute", code, [train, seg], seg["arrive"], int(seg["price"]), p,
                                         concession, None, summary))

    for a in out + reroutes:
        a["score"] = round(score_alternative(a, member, target_epoch), 3)
    reroutes.sort(key=lambda a: a["score"])
    return sorted(out + reroutes[:REROUTE_SLOTS], key=lambda a: a["score"])


REROUTE_MC_RUNS = 400
REROUTE_SLOTS = 2            # stay + shiftMeetup + 2 reroutes = at most 4 alternatives
SHIFT_MEETUP_MIN = 30
AIRPORT_LEAD_MIN = 120       # be at the airport this long before a flight departs (check-in, security)
BOOKING_LEAD_MIN = 30        # the traveller must decide and book this long before the train reaches the hub
TAXI_WAIT_MIN = 20           # from train arrival at the hub to taxi departure
MISS_PENALTY = 6.0           # score: missing the meetup ~ spending 6x one's budget (time-weighted)
GROUP_PENALTY = 1.0          # score: shiftMeetup moves everyone
TAXI_PENALTY = 1.0           # comfort: long road trip
CHANGE_PENALTY = 0.5         # comfort: per change of vehicle


def _alternative(kind, via, segments, arrive, extra, p_on_time, concession, new_target, summary) -> dict:
    return {"kind": kind, "via": via, "segments": segments, "arriveEpoch": int(arrive), "extraCost": int(extra),
            "pOnTime": round(p_on_time, 3), "needsConcession": concession,
            "newTargetEpoch": int(new_target) if new_target is not None else None, "score": 0.0, "summary": summary}


def _share(arrivals: list[float], target: float) -> float:
    return sum(a <= target for a in arrivals) / len(arrivals)


def _fmt_delay(seconds: float) -> str:
    m = max(int(round(seconds / MIN)), 0)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def _hub_etas(journey: dict, forecast: dict, by_code: dict) -> dict[str, int]:
    """Predicted arrival at each hub still ahead, recovered from forecast_arrival's fogAhead mid-times.

    fogAhead[i]["at"] is the mid-time of the segment ENDING at hub i, so the next segment starts at
    fogAhead[i+1]["at"] - its scheduled length / 2, which is when the train reaches hub i. The last hub is reached
    one scheduled segment before the Goa ETA (ignores the small fog effect of that last segment).
    """
    scheduled = journey["scheduledArrive"] - journey["depart"]
    ahead = [p["hub"] for p in forecast.get("fogAhead", []) if p["hub"] in by_code]
    etas = {}
    for i, code in enumerate(ahead):
        if i + 1 < len(ahead):
            nxt = ahead[i + 1]
            seg = (by_code[nxt]["progress"] - by_code[code]["progress"]) * scheduled
            etas[code] = int(forecast["fogAhead"][i + 1]["at"] - seg / 2)
        else:
            etas[code] = int(forecast["etaEpoch"] - (1 - by_code[code]["progress"]) * scheduled)
    return etas


def _concession(member: dict, mode: str, new_total_price: int):
    """None = allowed as is; a Relaxation string = allowed with that concession; False = not allowed."""
    hard, relaxable = member.get("hard", {}), set(member.get("relaxable", []))
    modes = hard.get("modes") or ["flight", "train", "bus"]
    needed = None
    if mode not in modes:
        if f"modes+{mode}" not in relaxable:
            return False
        needed = f"modes+{mode}"
    if new_total_price > member["budget"]:
        if "budget+15%" not in relaxable:
            return False
        needed = needed or "budget+15%"
    return needed


def _reroute_on_time(rng, hub_eta: float, sd_hub: float, seg: dict, hub: dict, target: float) -> float:
    """Monte Carlo: train reaches the hub ~ Normal(hub_eta, sd_hub); a flight is missed if the train arrives after
    depart - transferMinToAirport - AIRPORT_LEAD_MIN; a taxi leaves TAXI_WAIT_MIN after the train (or as planned, if later)."""
    ok = 0
    for _ in range(REROUTE_MC_RUNS):
        at_hub = hub_eta + rng.gauss(0, sd_hub)
        if seg["mode"] == "flight":
            if at_hub > seg["depart"] - (hub["transferMinToAirport"] + AIRPORT_LEAD_MIN) * MIN:
                continue                                          # missed the flight
            arrive = seg["arrive"] + sample_delay(seg, rng)
        else:
            depart = max(seg["depart"], at_hub + TAXI_WAIT_MIN * MIN)
            arrive = depart + (seg["arrive"] - seg["depart"]) + sample_delay(seg, rng)
        ok += arrive <= target                                    # inf (cancelled) never counts
    return ok / REROUTE_MC_RUNS


def score_alternative(alt: dict, member: dict, target_epoch: int) -> float:
    """Lower is better. Same spirit as personal_cost: weights from member.soft.weights (cost/time/comfort,
    normalised to sum 1; default 50/30/20).

    score = w_cost    x extraCost / budget
          + w_time    x (MISS_PENALTY x (1 - pOnTime) + hours late beyond the target)
          + w_comfort x (CHANGE_PENALTY x changes + TAXI_PENALTY x taxi segments)
          + GROUP_PENALTY                                    (shiftMeetup only: it moves everyone)
    The target is alt.newTargetEpoch when set (shiftMeetup), else target_epoch.
    MISS_PENALTY makes missing the meetup outweigh a pricey ticket even for cost-focused members.
    """
    w = member.get("soft", {}).get("weights") or {"cost": 50, "time": 30, "comfort": 20}
    total = sum(w.get(k, 0) for k in ("cost", "time", "comfort")) or 1
    wc, wt, wm = (w.get(k, 0) / total for k in ("cost", "time", "comfort"))
    target = alt.get("newTargetEpoch") or target_epoch
    late_h = max(alt["arriveEpoch"] - target, 0) / HOUR
    segs = alt.get("segments", [])
    changes = max(len(segs) - 1, 0)
    taxis = sum(s["mode"] == "taxi" for s in segs)
    score = (wc * alt["extraCost"] / max(member["budget"], 1)
             + wt * (MISS_PENALTY * (1 - alt["pOnTime"]) + late_h)
             + wm * (CHANGE_PENALTY * changes + TAXI_PENALTY * taxis))
    if alt["kind"] == "shiftMeetup":
        score += GROUP_PENALTY
    return float(score)
