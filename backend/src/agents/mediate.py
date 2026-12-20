"""mediate mode (A5): explain the plan set in plain language. {groupId, planSetId} -> {explanation, usedFallback},
and writes `explanation` + `explanationFallback` into the PLANSET item (CONTRACTS.md §5).

The planner already decided everything; the model only words it. Its text is rejected (template used instead) if it
is empty, too long, or contains a number that is not in the summary.
"""
from __future__ import annotations

import json

import guard
import llm
import prompts
from converge_common import models, store

MAX_WORDS = 140


def _names(gid: str) -> dict:
    return {m["memberId"]: m.get("name") or m["memberId"] for m in store.query(gid, "MEMBER#")}


def build_summary(planset: dict, names: dict) -> dict:
    """Compact facts for the model: every number it may use is in here, already rounded the way we want it said."""
    n = lambda m: names.get(m, m)                                   # noqa: E731
    plans = []
    for p in planset.get("plans") or []:
        plans.append({"label": p["label"], "arrivalSpreadHours": round(float(p["window"]["span"]) / 3600, 1),
                      "totalCostInr": int(p["totalCost"]),
                      "everyoneOnTimePct": int(round(100 * float(p["risk"]["pAllByTarget"]))),
                      "worstOff": n(p.get("fair", {}).get("worstOff"))})
    offers = [{"member": n(o["member"]), "concession": o["concession"], "gain": o.get("gain"),
               "compensationPerOtherInr": o.get("compensationPerOther")} for o in (planset.get("offers") or [])[:3]]
    return {"feasible": bool(planset.get("feasible")), "plans": plans,
            "blocked": [n(b) for b in planset.get("blocked") or []], "offers": offers}


CONCESSION_TEXT = {"noOvernight": "travel overnight", "budget+15%": "stretch their budget by 15%",
                   "modes+flight": "fly", "modes+bus": "take a bus", "modes+train": "take a train"}


def template(summary: dict) -> str:
    if summary["plans"]:
        # the four labels often point at the same journeys: list each distinct plan once, with all its labels
        groups: dict[tuple, list[str]] = {}
        for p in summary["plans"]:
            groups.setdefault((p["arrivalSpreadHours"], p["totalCostInr"], p["everyoneOnTimePct"]), []).append(p["label"])
        if len(groups) == 1:
            (spread, cost, pct), _ = next(iter(groups.items()))
            return (f"One plan gets everyone to Goa: everyone lands within {spread} h, total ₹{cost:,}, "
                    f"{pct}% chance all arrive on time.")
        lines = [f"{len(groups)} ways to get everyone to Goa."]
        for (spread, cost, pct), labels in groups.items():
            lines.append(f"- {' / '.join(l.title() for l in labels)}: everyone lands within {spread} h, "
                         f"total ₹{cost:,}, {pct}% chance all arrive on time.")
        return "\n".join(lines)
    text = "No plan works for everyone yet"
    if summary["blocked"]:
        text += f": {', '.join(summary['blocked'])} can't be matched with the others"
    text += "."
    for o in summary["offers"]:
        comp = (f" (the others chip in ₹{o['compensationPerOtherInr']:,} each)"
                if o.get("compensationPerOtherInr") else "")
        text += f" If {o['member']} agrees to {CONCESSION_TEXT.get(o['concession'], o['concession'])}, a plan opens up{comp}."
    return text


def acceptable(text: str, summary: dict) -> bool:
    return bool(text) and len(text.split()) <= MAX_WORDS and not guard.ungrounded_numbers(text, summary)


def mediate(event) -> dict:
    gid, ps_id = event["groupId"], event["planSetId"]
    planset = store.get(gid, models.SK.planset(ps_id)) or {}
    summary = build_summary(planset, _names(gid))
    explanation, used_fallback = template(summary), True
    if guard.allow_call(gid):
        try:
            text = llm.ask("mediate", prompts.MEDIATE, f"<facts>{json.dumps(summary, ensure_ascii=False)}</facts>")
            if acceptable(text, summary):
                explanation, used_fallback = text, False
            else:
                print(json.dumps({"msg": "mediate text rejected", "words": len(text.split()),
                                  "ungrounded": guard.ungrounded_numbers(text, summary)[:5]}))
        except Exception as exc:                                    # noqa: BLE001
            print(json.dumps({"msg": "mediate failed", "error": type(exc).__name__}))
    if planset:
        store.table().update_item(Key={"PK": store.pk(gid), "SK": models.SK.planset(ps_id)},
                                  UpdateExpression="SET explanation = :e, explanationFallback = :f",
                                  ExpressionAttributeValues={":e": explanation, ":f": used_fallback})
    return {"explanation": explanation, "usedFallback": used_fallback}
