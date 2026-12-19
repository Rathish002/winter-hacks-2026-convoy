"""compose_alert mode (B4, R4+): {level, groupId, assessmentId, proposalId?} ->
{subject, text, travellerSubject, travellerText} (CONTRACTS.md §5 + §7.3).

Facts come only from ASSESS, PROPOSAL, MEMBER and hubs.json. The model writes the words; code enforces lengths, the
decide-by time and grounded numbers, and fills any bad field from the template.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import boto3

import guard
import llm
import prompts
from converge_common import models, store

IST = timezone(timedelta(hours=5, minutes=30))
SUBJECT_MAX, TEXT_MAX = 60, 600
BOOKING_LEAD_MIN = 30      # decide and book before the train reaches the hub (same rule as engine.reroute_options)
AIRPORT_LEAD_MIN = 120     # be at the airport 2 h before a flight
CONCESSION_TEXT = {"noOvernight": "travel overnight", "budget+15%": "go up to 15% over your budget",
                   "modes+flight": "fly", "modes+bus": "take a bus", "modes+train": "take a train"}

_hub_names: dict | None = None


def hhmm(epoch) -> str:
    return datetime.fromtimestamp(int(epoch), IST).strftime("%H:%M")


def fog_label(f: float) -> str:
    return "dense fog" if f >= 0.6 else "moderate fog" if f >= 0.3 else "light fog" if f >= 0.1 else "clear"


def hub_names() -> dict:
    """code -> station name from S3 data/hubs.json (cached per container); {} if unavailable (codes are used)."""
    global _hub_names
    if _hub_names is None:
        try:
            body = boto3.client("s3").get_object(Bucket=store.bucket(), Key="data/hubs.json")["Body"].read()
            routes = json.loads(body).get("routes") or {}
            _hub_names = {h["code"]: h["name"] for hubs in routes.values() for h in hubs}
        except Exception:                                           # noqa: BLE001
            _hub_names = {}
    return _hub_names


def decide_by(alt: dict) -> int | None:
    """Latest time to say yes to an alternative.
    reroute: the traveller must book before the train reaches the hub -> hub ETA - 30 min. (engine.reroute_options only
      offers flights departing >= hub ETA + ride + 120 min, so the airport rule, depart - ride - 120 - 30, is never
      earlier than this.)
    planB from the origin: flight depart - 120 - 30 min, other modes depart - 30 min.
    shiftMeetup / stay: no deadline for the traveller."""
    segs = alt.get("segments") or []
    if alt.get("kind") == "reroute" and segs:
        return int(segs[0]["arrive"]) - BOOKING_LEAD_MIN * 60
    if alt.get("kind") == "planB" and segs:
        lead = AIRPORT_LEAD_MIN + BOOKING_LEAD_MIN if segs[0]["mode"] == "flight" else BOOKING_LEAD_MIN
        return int(segs[0]["depart"]) - lead * 60
    return None


def _whole(x):
    """DynamoDB numbers come back as Decimal/float (321.0): show whole minutes ("321 min")."""
    return None if x is None else int(round(float(x)))


def build_facts(event: dict) -> dict:
    gid = event["groupId"]
    a = store.get(gid, models.SK.assess(int(event["assessmentId"]))) or {}
    worst = a.get("worst")
    est = (a.get("estimates") or {}).get(worst, {})
    per = (a.get("perMember") or {}).get(worst, {})
    member = store.get(gid, models.SK.member(worst)) if worst else None
    names = hub_names()
    facts = {"level": event["level"], "traveller": (member or {}).get("name") or worst,
             "delaySoFarMin": _whole(est.get("delayMin")),
             "forecastDelayMin": _whole(per.get("forecastDelayMin", est.get("delayMin"))),
             "plusMinusMin": _whole(per.get("forecastSdMin", est.get("sdMin"))),
             "minutesSinceLastUpdate": _whole(est.get("stalenessMin")),
             "etaGoa": hhmm(per["etaEpoch"]) if per.get("etaEpoch") else None,
             "fogAhead": [{"station": names.get(f["hub"], f["hub"]), "at": hhmm(f["at"]), "fog": fog_label(f["fog"])}
                          for f in per.get("fogAhead") or []],
             "alternatives": []}
    if event.get("proposalId"):
        p = store.get(gid, models.SK.proposal(int(event["proposalId"]))) or {}
        for i, alt in enumerate(p.get("alternatives") or []):
            d = decide_by(alt)
            facts["alternatives"].append({
                "option": i + 1, "kind": alt["kind"], "summary": alt["summary"], "arriveGoa": hhmm(alt["arriveEpoch"]),
                "extraCostInr": int(alt.get("extraCost") or 0), "onTimePct": int(round(100 * float(alt["pOnTime"]))),
                "needsYourOkTo": CONCESSION_TEXT.get(alt.get("needsConcession")) if alt.get("needsConcession") else None,
                "newMeetupTime": hhmm(alt["newTargetEpoch"]) if alt.get("newTargetEpoch") else None,
                "decideBy": hhmm(d) if d else None})
    return facts


# ------------------------------------------------------------------ templates (no LLM)
def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split()) if "\n" not in text else text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0]
    return cut + "…"


def _option_line(alt: dict) -> str:
    extra = f", extra ₹{alt['extraCostInr']:,}" if alt["extraCostInr"] else ""
    ok = f", needs your OK to {alt['needsYourOkTo']}" if alt["needsYourOkTo"] else ""
    return f"{alt['option']}) {alt['summary']} ({alt['onTimePct']}% on time{extra}{ok})"


def template(facts: dict) -> dict:
    who, alts = facts["traveller"], facts["alternatives"]
    rng = f"about {facts['forecastDelayMin']} min late at Goa, give or take {facts['plusMinusMin']} min"
    fog = ""
    if facts["fogAhead"]:
        f = facts["fogAhead"][0]
        fog = f" {f['fog'].capitalize()} expected near {f['station']} around {f['at']}."
    if facts["level"] == "ACT" and alts:
        opts = " ".join(_option_line(a) for a in alts)
        first_deadline = alts[0]["decideBy"]
        deadline = f" Decide before {first_deadline}." if first_deadline else ""
        return {"subject": _clip(f"Converge: plan change offered to {who}", SUBJECT_MAX),
                "text": _clip(f"{who} is running {rng}.{fog} Options offered to {who}: {opts} "
                              f"Everyone else stays as planned.", TEXT_MAX),
                "travellerSubject": _clip("Converge: your journey is at risk - choose an option", SUBJECT_MAX),
                "travellerText": _clip(f"You are running {rng}.{fog} Options: {opts}{deadline} "
                                       f"Use the links below, or reject to stay as planned.", TEXT_MAX)}
    return {"subject": _clip(f"Converge: {who} may be late", SUBJECT_MAX),
            "text": _clip(f"Heads-up: {who} is running {rng}.{fog} No action needed yet; we'll alert you if "
                          f"plans need to change.", TEXT_MAX),
            "travellerSubject": _clip("Converge: your journey may be late", SUBJECT_MAX),
            "travellerText": _clip(f"You are running {rng}.{fog} No action needed yet; keep your phone on so "
                                   f"we get updates.", TEXT_MAX)}


# ------------------------------------------------------------------ model output -> safe output
def finalise(raw, facts: dict) -> tuple[dict, bool]:
    """Per field: keep the model's text if it is a non-empty string with only grounded numbers, clipped to its limit;
    otherwise the template's. Enforce the decide-by time in the traveller text. Returns (message, usedFallback)."""
    tpl = template(facts)
    raw = raw if isinstance(raw, dict) else {}
    out, used = {}, False
    for key, limit in (("subject", SUBJECT_MAX), ("text", TEXT_MAX), ("travellerSubject", SUBJECT_MAX),
                       ("travellerText", TEXT_MAX)):
        v = raw.get(key)
        if isinstance(v, str) and v.strip() and not guard.ungrounded_numbers(v, facts):
            out[key] = _clip(v, limit)
        else:
            out[key], used = tpl[key], True
    deadline = facts["alternatives"][0]["decideBy"] if facts["level"] == "ACT" and facts["alternatives"] else None
    if deadline and deadline not in out["travellerText"]:
        out["travellerText"] = _clip(f"Decide before {deadline}. " + out["travellerText"], TEXT_MAX)
    return out, used


def compose_alert(event) -> dict:
    gid = event["groupId"]
    facts = build_facts(event)
    if not guard.allow_call(gid):
        return template(facts)
    try:
        from capture import parse_json_object
        raw = parse_json_object(llm.ask("compose_alert", prompts.ALERT,
                                        f"<facts>{json.dumps(facts, ensure_ascii=False)}</facts>"))
    except Exception as exc:                                        # noqa: BLE001
        print(json.dumps({"msg": "compose_alert failed", "error": type(exc).__name__}))
        return template(facts)
    msg, used = finalise(raw, facts)
    if used:
        print(json.dumps({"msg": "compose_alert used template for some fields"}))
    return msg
