"""Deal finder (R9): when no plan fits everyone, find the smallest set of changes that makes one possible.

engine.negotiate (A5) only tries the concessions each member *declared* relaxable, one at a time. This module tries
every concession in CATALOGUE for every member (other travel modes, overnight, leaving a day or two earlier, arriving a
day later, a bigger budget), then pairs of them, re-solving the real engine each time. A deal is only returned when
engine.solve proves a plan exists after the change, so every suggestion comes with a real journey behind it.

Also group-wide deals that pairs can't express: "align with X" (X changes nothing, everyone else moves towards X's
arrival, so when someone says no to moving the others can be asked to move to them) and "meet at T" (everyone moves
towards a meeting time, e.g. dates 25 / 26 / 27 -> all arrive around the 26th). Each person may make up to two changes. The best deals are kept plus, for each person asked in the best deal,
the best deal that leaves them out, so every "no" has a next step.

Ranking: lowest total "ask" first (WEIGHT, halved for concessions the member said they could make), then the
plan_score of the resulting plan. Budget increases weigh the most: they are the last resort.

Chip-in: if the people who concede pay more than their cheapest normal option, the difference is split evenly across
everyone else. Each share is returned per member with the exact amount and how far it takes them over their budget
(0 if it doesn't), so the agent can ask even the people it would push over budget, and say exactly by how much.

Every offer matches CONTRACTS.md "Offer" ({member, concession, gain, compensationPerOther, plan}) plus the optional
C3 fields {concessions, cost, chipIn}. `member`/`concession` are the deal's first change, for older readers.
"""
from __future__ import annotations

from copy import deepcopy
from bisect import bisect_left
from itertools import combinations

import engine

DAY = 86400

# lower = smaller ask. Budget is the last resort (user decision, 20 Dec): a bigger budget only wins when nothing else works.
WEIGHT = {
    "modes+flight": 1.0, "modes+train": 1.0, "modes+bus": 1.0,
    "noOvernight": 1.5,
    "dates-1d": 2.0, "later+1d": 2.0,
    "dates-2d": 3.0, "later+2d": 3.0,
    "budget+15%": 6.0, "budget+30%": 9.0,
}
CATALOGUE = tuple(WEIGHT)
DECLARED_DISCOUNT = 0.5              # the member already said they could make this change in the interview
EXCLUSIVE = ({"dates-1d", "dates-2d"}, {"later+1d", "later+2d"}, {"budget+15%", "budget+30%"})   # never two of these for the same member
PAIR_CANDIDATES = 12                 # pairs are built from the 12 most promising single changes
MAX_DEALS = 5                        # best deals by ask ...
MAX_WITH_FALLBACKS = 8               # ... plus, for each person asked in the best deal, the best deal that leaves them out
SEARCH_MC_RUNS = 80                  # cheap Monte Carlo while searching; the final deals are re-scored with mc_runs
MIN_CHIP_IN_TOTAL = 100              # below ₹100 extra nobody is asked to chip in


def apply(member: dict, concession: str) -> None:
    """Loosen one constraint of `member` in place. Unknown concessions and no-ops leave it unchanged."""
    hard = member.setdefault("hard", {})
    if concession in engine.RELAXATIONS:
        engine.RELAXATIONS[concession](member)
    elif concession == "budget+30%":
        member["budget"] = round(member["budget"] * 1.30)
    elif concession in ("dates-1d", "dates-2d") and hard.get("earliestDepart"):
        hard["earliestDepart"] = int(hard["earliestDepart"]) - (1 if concession == "dates-1d" else 2) * DAY
    elif concession in ("later+1d", "later+2d") and hard.get("latestArrive"):
        hard["latestArrive"] = int(hard["latestArrive"]) + (1 if concession == "later+1d" else 2) * DAY


def apply_all(members: dict, changes: list[dict]) -> dict:
    """A copy of `members` with every {member, concession} in `changes` applied."""
    out = deepcopy(members)
    for ch in changes:
        if ch["member"] in out:
            apply(out[ch["member"]], ch["concession"])
    return out


def ask_cost(members: dict, changes: list[dict]) -> float:
    return round(sum(WEIGHT.get(ch["concession"], 10.0)
                     * (DECLARED_DISCOUNT if ch["concession"] in members[ch["member"]].get("relaxable", []) else 1.0)
                     for ch in changes), 2)


def chip_in(plan: dict, conceders: set[str], members: dict, options: list[dict]) -> tuple[int | None, list[dict]]:
    """(share per other member, [{member, amountInr, overBudgetInr}]); (None, []) when there is nothing to share."""
    extra = 0
    for p in conceders:
        ref = engine._reference_price(members[p], options)
        if ref is not None and p in plan["legs"]:
            extra += max(int(plan["legs"][p]["price"]) - ref, 0)
    others = [q for q in members if q not in conceders and q in plan["legs"]]
    if not others or extra < MIN_CHIP_IN_TOTAL:
        return None, []
    share = round(extra / len(others))
    return share, [{"member": q, "amountInr": share,
                    "overBudgetInr": max(int(plan["legs"][q]["price"]) + share - int(members[q]["budget"]), 0)}
                   for q in others]


def _compatible(a: dict, b: dict) -> bool:
    if a["member"] != b["member"]:
        return True
    if a["concession"] == b["concession"]:
        return False
    return not any({a["concession"], b["concession"]} <= group for group in EXCLUSIVE)


def _arrivals(member: dict, options: list[dict]) -> list[int]:
    return sorted(o["arrive"] for o in engine.feasible_options(member, options))


def _near(arrivals: list[int], anchor: list[int]) -> bool:
    """Any of `arrivals` within MAX_SPREAD of any `anchor` arrival (both sorted; two-pointer sweep)."""
    i = j = 0
    while i < len(arrivals) and j < len(anchor):
        if abs(arrivals[i] - anchor[j]) <= engine.MAX_SPREAD_SEC:
            return True
        if arrivals[i] < anchor[j]:
            i += 1
        else:
            j += 1
    return False


def _in_window(arrivals: list[int], lo: int, hi: int) -> bool:
    i = bisect_left(arrivals, lo)
    return i < len(arrivals) and arrivals[i] <= hi


def reach(members: dict, options: list[dict]) -> dict:
    """Per member: every way they could change (nothing, one concession, or two compatible ones), cheapest first, with
    the sorted arrival times each would give them. Computed once, then reused for every meeting point."""
    out = {}
    for p, m in members.items():
        sets = [[]] + [[c] for c in CATALOGUE] + [[a, b] for a, b in combinations(CATALOGUE, 2)
                                                  if _compatible({"member": p, "concession": a}, {"member": p, "concession": b})]
        entries, seen_members = [], []
        for cs in sets:
            changes = [{"member": p, "concession": c} for c in cs]
            relaxed = apply_all({p: m}, changes)[p]
            if cs and (relaxed == m or relaxed in seen_members):
                continue                                  # a no-op, or the same constraints as a cheaper set
            seen_members.append(relaxed)
            entries.append((ask_cost(members, changes) if changes else 0.0, changes, _arrivals(relaxed, options)))
        out[p] = sorted(entries, key=lambda e: e[0])
    return out


def _cheapest(entries: list, ok) -> list[dict] | None:
    return next((changes for _, changes, arr in entries if arr and ok(arr)), None)


def align_changes(members: dict, options: list[dict], anchor_id: str, r: dict | None = None) -> list[dict] | None:
    """Everyone else moves towards `anchor_id` (who changes nothing): each other member gets their cheapest change set
    (up to two concessions) that gives them an option within MAX_SPREAD of the anchor's arrivals. None if someone can't."""
    r = r or reach(members, options)
    anchor = next(arr for _, ch, arr in r[anchor_id] if not ch)
    if not anchor:
        return None
    changes = []
    for q in members:
        if q != anchor_id:
            ch = _cheapest(r[q], lambda arr: _near(arr, anchor))
            if ch is None:
                return None
            changes += ch
    return changes or None


def meet_changes(members: dict, r: dict, target: int) -> list[dict] | None:
    """Meet in the middle: every member gets their cheapest change set that lets them arrive within MAX_SPREAD/2 of
    `target` (so any two arrivals are at most MAX_SPREAD apart). None if someone can't."""
    lo, hi = target - engine.MAX_SPREAD_SEC // 2, target + engine.MAX_SPREAD_SEC // 2
    changes = []
    for q in members:
        ch = _cheapest(r[q], lambda arr: _in_window(arr, lo, hi))
        if ch is None:
            return None
        changes += ch
    return changes or None


MEET_STEP_SEC = 6 * 3600             # meeting points every 6 h across the arrival range


def _people(t: dict) -> set[str]:
    return {ch["member"] for ch in t["changes"]}


def find_deals(members: dict, options: list[dict], mc_runs: int = 400) -> dict:
    """-> {"baseFeasible": bool, "offers": [Offer + {concessions, cost, chipIn}]}, best deal first. `members` is not mutated."""
    base = engine.solve(members, options, mc_runs=SEARCH_MC_RUNS)
    base_score = min((engine.plan_score(p) for p in base["plans"]), default=None)

    def trial(changes: list[dict]) -> dict | None:
        """Solve with `changes` applied: {changes, cost, blocked, plan|None}, or None if the changes change nothing."""
        relaxed = apply_all(members, changes)
        if all(relaxed[ch["member"]] == members[ch["member"]] for ch in changes):
            return None
        res = engine.solve(relaxed, options, mc_runs=SEARCH_MC_RUNS)
        plan = min(res["plans"], key=engine.plan_score) if res["plans"] else None
        if plan is not None and base_score is not None and engine.plan_score(plan) >= base_score:
            plan = None                                   # the group already had a better plan: not worth asking for
        return {"changes": changes, "cost": ask_cost(members, changes), "blocked": len(res["blocked"]), "plan": plan}

    singles = [t for p in members for c in CATALOGUE if (t := trial([{"member": p, "concession": c}]))]
    found = [t for t in singles if t["plan"]]

    # pairs of single changes that don't work alone, built from the most promising singles. Not pruned by the best
    # single's cost: a dearer pair is still the fallback when someone says no to the cheap deal.
    promising = sorted(singles, key=lambda t: (t["plan"] is None, t["blocked"], t["cost"]))[:PAIR_CANDIDATES]
    for a, b in combinations(promising, 2):
        ca, cb = a["changes"][0], b["changes"][0]
        if not _compatible(ca, cb) or a["plan"] or b["plan"]:
            continue                                      # one of them works alone: the pair only asks for more
        t = trial(sorted([ca, cb], key=lambda ch: (ch["member"], WEIGHT[ch["concession"]])))
        if t and t["plan"]:
            found.append(t)

    # group-wide deals, which pairs can't express (every member may need to change):
    #  "align with X": X changes nothing, everyone else moves towards X's arrival (Rohan can't leave earlier -> others later)
    #  "meet at T":   everyone moves towards a meeting time T (25th / 26th / 27th -> all arrive around the 26th)
    r = reach(members, options)
    group_sets = [align_changes(members, options, p, r) for p in members]
    all_arr = [a for entries in r.values() for _, _, arr in entries for a in arr]
    if all_arr:
        group_sets += [meet_changes(members, r, t) for t in range(int(min(all_arr)), int(max(all_arr)) + 1, MEET_STEP_SEC)]
    seen = {tuple(sorted((c["member"], c["concession"]) for c in t["changes"])) for t in found}
    for ch in group_sets:
        key = tuple(sorted((c["member"], c["concession"]) for c in ch)) if ch else None
        if ch and key not in seen and (t := trial(sorted(ch, key=lambda c: (c["member"], WEIGHT[c["concession"]])))):
            seen.add(key)
            if t["plan"]:
                found.append(t)

    found.sort(key=lambda t: (t["cost"], engine.plan_score(t["plan"])))
    chosen = found[:MAX_DEALS]
    for mid in (_people(found[0]) if found else ()):                # a "no" from anyone in the best deal has a next step
        alt = next((t for t in found if mid not in _people(t)), None)
        if alt is not None and alt not in chosen and len(chosen) < MAX_WITH_FALLBACKS:
            chosen.append(alt)
    chosen.sort(key=lambda t: (t["cost"], engine.plan_score(t["plan"])))
    offers, same_trips = [], set()
    for t in chosen:
        res = engine.solve(apply_all(members, t["changes"]), options, mc_runs=mc_runs)   # re-score with the full MC
        if not res["plans"]:
            continue
        plan = min(res["plans"], key=engine.plan_score)
        trips = tuple(sorted((m, leg["optionId"]) for m, leg in plan["legs"].items()))
        if trips in same_trips:
            continue                                      # same journeys as a cheaper deal: the extra change is pointless
        same_trips.add(trips)
        score = engine.plan_score(plan)
        gain = engine.UNLOCKS if base_score is None else round(base_score - score, 2)
        share, chips = chip_in(plan, {ch["member"] for ch in t["changes"]}, members, options)
        first = t["changes"][0]
        offers.append({"member": first["member"], "concession": first["concession"], "gain": gain,
                       "compensationPerOther": share, "plan": plan,
                       "concessions": t["changes"], "cost": t["cost"], "chipIn": chips})
    return {"baseFeasible": base["feasible"], "offers": offers}
