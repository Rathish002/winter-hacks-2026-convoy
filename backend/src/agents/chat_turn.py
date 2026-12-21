"""Group mediator (R7, CONTRACTS.md §8): plans_ready + chat_turn.

plans_ready {groupId, planSetId|null}  end of PlanningStateMachine (async). Posts the plan to the group and sets
    META.currentProposal; when no plan fits, the best deal (core/concessions.find_deals: smallest ask, budget last)
    becomes the proposal "offer:<i>": everyone who must change something gets a PRIVATE ask with their exact journey and
    any amount over their budget, everyone else a PRIVATE chip-in request with the exact amount (even if it passes their
    budget). A "no" from someone who must change moves to the next deal that doesn't need that change.
    planSetId null = planning failed.
chat_turn {groupId, memberId, msgId}   after each group message and each private message of a SUBMITTED member.
    Reads the author's stance (OK / NOT_OK / UNKNOWN), a changed constraint and a yes/no to their suggestion; then:
    constraint changed -> update MEMBER, re-plan; suggestion accepted -> new currentProposal; NOT_OK -> private suggestion;
    everyone OK on the same proposal -> FINALIZING + one finalize message.

Decisions are code. The LLM only (a) classifies a message (prompts.STANCE, validated; keyword fallback) and (b) words a
suggestion or group line (prompts.SUGGEST / GROUP_LINE) whose numbers must all appear in the facts (guard), else a template.
At most one group message per turn; small talk gets no reply.
"""
from __future__ import annotations

import json
import re
import time

import guard
import interview
import llm
import prompts
from converge_common import models, store

LOCK_TTL_S = 30
LOCK_WAIT_S = 8
SUGGEST_MAX_WORDS, GROUP_MAX_WORDS = 60, 50
PREFERRED_LABELS = ("safest", "fairest", "tightest", "cheapest")
CONSTRAINT_KEYS = ("origin", "modes", "budget", "earliestDepart", "latestArrive", "noOvernight")
CONCESSION_YOU = {"noOvernight": "travel overnight", "budget+15%": "stretch your budget by 15%",
                  "budget+30%": "stretch your budget by 30%", "modes+flight": "fly", "modes+bus": "take a bus",
                  "modes+train": "take a train", "dates-1d": "leave a day earlier", "dates-2d": "leave two days earlier",
                  "later+1d": "arrive up to a day later", "later+2d": "arrive up to two days later"}
CONCESSION_THEY = {"noOvernight": "travel overnight", "budget+15%": "stretch their budget by 15%",
                   "budget+30%": "stretch their budget by 30%", "modes+flight": "fly", "modes+bus": "take a bus",
                   "modes+train": "take a train", "dates-1d": "leave a day earlier", "dates-2d": "leave two days earlier",
                   "later+1d": "arrive up to a day later", "later+2d": "arrive up to two days later"}
BUDGET_CONCESSIONS = ("budget+15%", "budget+30%")
OK_RE = (r"\b(ok|okay|fine|agree[sd]?|works|works for me|sure|yes|yep|yeah|done|perfect|great|chalo|chalega|let'?s go|"
         r"sounds good|looks good|i'?m in|count me in)\b|👍|✅")
NOT_OK_RE = (r"\b(no(?! problem| worries| issue)|nope|not ok|not okay|can'?t|cannot|won'?t|too (expensive|costly|early|late|long)|don'?t like|"
             r"nahi|not possible|doesn'?t work|not for me)\b|👎")
CHANGE_CUE = (r"\b(actually|now|instead|change|update|only|can'?t|cannot|won'?t|not before|not after|max|budget is|my budget|"
              r"overnight|i can|i could|i'?ll|i will|i'?m ok with|i'?m fine with|earlier|later|sooner|travel|leave|leaving|"
              r"don'?t want|do not want|rather not|too|also|as well)\b|\b\d{1,2}(st|nd|rd|th)\b")
# an OK message that merely mentions a date or mode ("ok, train on the 25th is good") is agreement, not a change
STRONG_CUE = (r"\b(actually|instead|change|update|can'?t|cannot|won'?t|not before|not after|budget is|my budget|i can|"
              r"i could|earlier|later|sooner|don'?t want|do not want|rather not|too|also|as well|only)\b")
_MODE_NEG = r"\b(no|not|never|hate|don'?t|dont|do not|avoid|without|except|can'?t|cannot|won'?t|rather not)\b"
_REL_DAYS = {"a": 1, "one": 1, "1": 1, "two": 2, "2": 2, "three": 3, "3": 3}


# ------------------------------------------------------------------ shared helpers
def _names(gid: str) -> dict:
    return {m["memberId"]: m.get("name") or m["memberId"] for m in store.query(gid, "MEMBER#")}


def plan_for(planset: dict, choice: str | None) -> dict | None:
    if not planset or not choice:
        return None
    if choice.startswith("offer:"):
        offers = planset.get("offers") or []
        i = int(choice.split(":")[1])
        return offers[i]["plan"] if 0 <= i < len(offers) else None
    if choice.startswith("day:"):
        rungs = planset.get("dayPlans") or []
        i = int(choice.split(":")[1])
        return rungs[i]["plan"] if 0 <= i < len(rungs) else None
    return next((p for p in planset.get("plans") or [] if p["label"] == choice), None)


def spread_h(plan: dict) -> float:
    return round(float(plan["window"]["span"]) / 3600, 1)


def plan_facts(plan: dict, names: dict) -> dict:
    """Every number a writer may use about this plan, already rounded the way we say it."""
    legs = []
    for mid, o in sorted(plan["legs"].items(), key=lambda kv: names.get(kv[0], kv[0])):
        legs.append({"name": names.get(mid, mid), "mode": o["mode"],
                     "from": interview.CITY_NAMES.get(o["origin"], o["origin"]),
                     "arrives": interview.fmt_day(int(o["arrive"])) + " " + _hhmm(int(o["arrive"])),
                     "priceInr": int(o["price"]), "overnight": bool(o.get("overnight"))})
    return {"arrivalSpreadHours": spread_h(plan), "totalCostInr": int(plan["totalCost"]),
            "everyoneOnTimePct": int(round(100 * float(plan["risk"]["pAllByTarget"]))), "legs": legs}


def _hhmm(epoch: int) -> str:
    return time.strftime("%H:%M", time.gmtime(epoch + 19800))


def plan_text(facts: dict) -> str:
    legs = " ".join(f"{l['name']} takes the {'overnight ' if l.get('overnight') else ''}{l['mode']} from {l['from']} "
                    f"and gets in {l['arrives']} ({interview.fmt_inr(l['priceInr'])})." for l in facts["legs"])
    spread = float(facts["arrivalSpreadHours"])
    together = ("you'd all arrive at the same time" if spread == 0 else
                f"you'd all arrive within {facts['arrivalSpreadHours']} h of each other")
    return (f"{legs} That way {together}, it costs {interview.fmt_inr(facts['totalCostInr'])} altogether, and there's a "
            f"{facts['everyoneOnTimePct']}% chance everyone makes it on time.")


def word(gid: str, mode: str, system: str, facts: dict, fallback: str, max_words: int) -> str:
    """LLM wording with the grounded-number check; any failure -> the deterministic template."""
    if not guard.allow_call(gid):
        return fallback
    try:
        text = llm.ask(mode, system, f"<facts>{json.dumps(facts, ensure_ascii=False)}</facts>").strip()
    except Exception as exc:                                       # noqa: BLE001
        print(json.dumps({"msg": f"{mode} failed", "error": type(exc).__name__}))
        return fallback
    bad = guard.ungrounded_numbers(text, facts)
    if not text or len(text.split()) > max_words or bad:
        print(json.dumps({"msg": f"{mode} text rejected", "words": len(text.split()), "ungrounded": bad[:5]}))
        return fallback
    return text


def set_meta(gid: str, expr: str, values: dict, names: dict | None = None, condition: str | None = None) -> bool:
    from botocore.exceptions import ClientError
    kw = {"Key": {"PK": store.pk(gid), "SK": models.SK.META}, "UpdateExpression": expr,
          "ExpressionAttributeValues": store.to_ddb(values)}
    if names:
        kw["ExpressionAttributeNames"] = names
    if condition:
        kw["ConditionExpression"] = condition
    try:
        store.table().update_item(**kw)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def clear(gid: str, prefix: str) -> None:
    with store.table().batch_writer() as b:
        for item in store.query(gid, prefix):
            b.delete_item(Key={"PK": store.pk(gid), "SK": item["SK"]})


def back_to_group_chat(gid: str) -> bool:
    """FINALIZING -> GROUP_CHAT (someone objected or the plan changed): FINALIZE# presses no longer count."""
    if set_meta(gid, "SET chatPhase = :gc", {":gc": "GROUP_CHAT", ":f": "FINALIZING"}, condition="chatPhase = :f"):
        clear(gid, "FINALIZE#")
        return True
    return False


# ------------------------------------------------------------------ plans_ready
def offer_facts(planset: dict, i: int, names: dict) -> dict:
    o = planset["offers"][i]
    f = {"friend": names.get(o["member"], o["member"]), "concession": CONCESSION_YOU.get(o["concession"], o["concession"]),
         **{k: v for k, v in plan_facts(o["plan"], names).items() if k != "legs"}}
    mine = o["plan"]["legs"].get(o["member"])
    if mine:
        f["yourJourney"] = {"mode": mine["mode"], "arrives": interview.fmt_day(int(mine["arrive"])) + " " + _hhmm(int(mine["arrive"])),
                            "priceInr": int(mine["price"])}
    if o.get("compensationPerOther"):
        f["othersChipInInrEach"] = int(o["compensationPerOther"])
    return f


def offer_template(f: dict) -> str:
    j = f.get("yourJourney")
    trip = f" ({j['mode']} arriving {j['arrives']}, {interview.fmt_inr(j['priceInr'])})" if j else ""
    chip = f" The others would chip in {interview.fmt_inr(f['othersChipInInrEach'])} each." if f.get("othersChipInInrEach") else ""
    return (f"Right now no plan gets everyone to Goa together. If you're okay to {f['concession']}{trip}, everyone can "
            f"arrive within {f['arrivalSpreadHours']} h of each other.{chip} Would that work for you?")


def overnight_heads_up(gid: str, plan: dict, skip: set[str] = frozenset()) -> list[str]:
    """Overnight is not asked in the interview any more: when a proposed plan puts someone on an overnight journey and
    they never said whether that's okay, tell them privately and let them opt out. Returns who was told."""
    told = []
    for mid, leg in (plan.get("legs") or {}).items():
        if mid in skip or not leg.get("overnight"):
            continue
        state = store.get(gid, models.sk_interview(mid)) or {}
        if "noOvernight" in (state.get("slots") or {}):
            continue                                            # they already told us
        interview.post(gid, models.private_channel(mid), "text",
                       f"Heads-up: in this plan your {leg['mode']} is overnight (leaves {interview.fmt_day(int(leg['depart']))} "
                       f"{_hhmm(int(leg['depart']))}, arrives {interview.fmt_day(int(leg['arrive']))} {_hhmm(int(leg['arrive']))}). "
                       f"If you'd rather not travel overnight, reply \"no overnight\" and I'll re-plan.")
        told.append(mid)
    return told


def remember_overnight(gid: str, mid: str, value: bool) -> None:
    """Store an explicit overnight answer in the interview state so the heads-up isn't repeated."""
    from botocore.exceptions import ClientError
    try:
        store.table().update_item(Key={"PK": store.pk(gid), "SK": models.sk_interview(mid)},
                                  UpdateExpression="SET slots.noOvernight = :v", ExpressionAttributeValues={":v": value},
                                  ConditionExpression="attribute_exists(slots)")
    except ClientError:
        pass


def plans_ready(event) -> dict:
    gid, ps_id = event.get("groupId", ""), event.get("planSetId")
    room = store.get(gid, models.SK.META)
    if not room or not room.get("chatPhase") or room["chatPhase"] == "LOCKED":
        return {"ok": False, "reason": "not a room in chat"}
    if not ps_id:
        interview.post(gid, "group", "system", "I couldn't find travel plans just now. Change something or say "
                                               "\"replan\" and I'll try again.")
        return {"ok": True, "failed": True}
    planset = store.get(gid, models.SK.planset(ps_id)) or {}
    names = _names(gid)
    back_to_group_chat(gid)                                       # a new plan set: old FINALIZE presses don't count
    clear(gid, "STANCE#")
    if planset.get("dayPlans"):                                   # day ladder: best day first, next day on a "no"
        return propose_day(gid, planset, ps_id, 0, names, intro=(planset.get("explanation") or "").strip())
    labels = [p["label"] for p in planset.get("plans") or []]
    choice = next((l for l in PREFERRED_LABELS if l in labels), labels[0] if labels else None)
    proposal = {"planSetId": ps_id, "choice": choice} if choice else None
    set_meta(gid, "SET currentProposal = :p", {":p": proposal})
    if proposal:
        plan = plan_for(planset, choice)
        facts = {"proposedPlan": choice, **plan_facts(plan, names)}
        intro = (planset.get("explanation") or "").strip()
        text = (f"{intro}\n\n" if intro else "") + f"I'd go with the {choice} plan. {plan_text(facts)}\n\nDoes this work for everyone?"
        interview.post(gid, "group", "text", text[:models.CHAT_TEXT_MAX])
        overnight_heads_up(gid, plan)
        return {"ok": True, "proposal": proposal}
    # no plan fits: propose the best deal (offers are sorted smallest ask first) and ask the people involved privately
    if planset.get("offers"):
        return propose_deal(gid, planset, ps_id, 0, names)
    interview.post(gid, "group", "text", "No plan gets everyone to Goa together with these preferences. Could someone "
                                         "loosen a date, budget or travel mode? Tell me here and I'll re-plan.")
    return {"ok": True, "proposal": None, "suggestions": 0}


# ------------------------------------------------------------------ deals (C3)
def deal_changes(offer: dict) -> list[dict]:
    return offer.get("concessions") or [{"member": offer["member"], "concession": offer["concession"]}]


def _when(epoch) -> str:
    return interview.fmt_day(int(epoch)) + " " + _hhmm(int(epoch))


def deal_ask_facts(offer: dict, mid: str, member: dict, names: dict) -> dict:
    """What one member who must change something is asked: their changes, their exact journey, any amount over budget."""
    asks = [ch["concession"] for ch in deal_changes(offer) if ch["member"] == mid]
    leg = offer["plan"]["legs"][mid]
    f = {"friend": names.get(mid, mid), "changes": [CONCESSION_YOU.get(a, a) for a in asks if a not in BUDGET_CONCESSIONS],
         "yourJourney": {"mode": leg["mode"], "departs": _when(leg["depart"]), "arrives": _when(leg["arrive"]),
                         "priceInr": int(leg["price"])},
         "arrivalSpreadHours": spread_h(offer["plan"])}
    budget = int(member.get("budget") or 0)
    if budget and int(leg["price"]) > budget:
        f.update(yourBudgetInr=budget, overBudgetInr=int(leg["price"]) - budget)
    return f


def deal_ask_template(f: dict) -> str:
    j = f["yourJourney"]
    trip = f"a {j['mode']} leaving {j['departs']} and arriving {j['arrives']} for {interview.fmt_inr(j['priceInr'])}"
    over = (f", which is {interview.fmt_inr(f['overBudgetInr'])} over your {interview.fmt_inr(f['yourBudgetInr'])} budget"
            if f.get("overBudgetInr") else "")
    lead = f"If you're okay to {' and '.join(f['changes'])}, there's {trip}{over}." if f["changes"] else \
        f"There's {trip}{over}. If you can stretch to that,"
    tail = " everyone" if not f["changes"] else " Then everyone"
    return (f"Right now no plan gets everyone to Goa together. {lead}{tail} arrives within {f['arrivalSpreadHours']} h of "
            f"each other. Would that work for you?")


def chip_facts(offer: dict, chip: dict, names: dict, budget: int) -> dict:
    leg = offer["plan"]["legs"][chip["member"]]
    f = {"friend": names.get(chip["member"], chip["member"]), "chipInInr": int(chip["amountInr"]),
         "yourJourneyInr": int(leg["price"]), "yourTotalInr": int(leg["price"]) + int(chip["amountInr"]),
         "arrivalSpreadHours": spread_h(offer["plan"])}
    if chip.get("overBudgetInr"):
        f.update(yourBudgetInr=budget, overBudgetInr=int(chip["overBudgetInr"]))
    return f


def chip_template(f: dict) -> str:
    over = (f" That's {interview.fmt_inr(f['overBudgetInr'])} over your {interview.fmt_inr(f['yourBudgetInr'])} budget, "
            f"so it's completely fine to say no." if f.get("overBudgetInr") else "")
    return (f"To get everyone to Goa together, a friend is paying more for their journey. Would you chip in "
            f"{interview.fmt_inr(f['chipInInr'])} towards it? Your trip would then cost {interview.fmt_inr(f['yourTotalInr'])} "
            f"({interview.fmt_inr(f['yourJourneyInr'])} ticket + {interview.fmt_inr(f['chipInInr'])}).{over}")


def propose_deal(gid: str, planset: dict, ps_id: str, i: int, names: dict, lead: str = "") -> dict:
    """Make offer i the current proposal; private asks to the people who change something, chip-in requests to the rest."""
    offer = planset["offers"][i]
    proposal = {"planSetId": ps_id, "choice": f"offer:{i}"}
    back_to_group_chat(gid)
    clear(gid, "STANCE#")
    set_meta(gid, "SET currentProposal = :p", {":p": proposal})
    members = {m["memberId"]: m for m in store.query(gid, "MEMBER#")}
    changers = list(dict.fromkeys(ch["member"] for ch in deal_changes(offer)))
    # people asked to accept overnight already see it in their ask; the rest get a heads-up first
    overnight_heads_up(gid, offer["plan"], skip={ch["member"] for ch in deal_changes(offer) if ch["concession"] == "noOvernight"})
    for mid in changers:
        f = deal_ask_facts(offer, mid, members.get(mid, {}), names)
        first = next(ch["concession"] for ch in deal_changes(offer) if ch["member"] == mid)
        interview.post(gid, models.private_channel(mid), "suggestion",
                       word(gid, "suggest", prompts.SUGGEST, f, deal_ask_template(f), SUGGEST_MAX_WORDS),
                       {"offerIndex": i, "concession": first, "choice": proposal["choice"],
                        "choices": ["Yes, that works", "No, I'd rather not"]})
    chips = [c for c in offer.get("chipIn") or [] if not chip_in_declined(gid, c["member"])]   # said no before: don't ask
    for chip in chips:
        f = chip_facts(offer, chip, names, int(members.get(chip["member"], {}).get("budget") or 0))
        interview.post(gid, models.private_channel(chip["member"]), "suggestion",
                       word(gid, "suggest", prompts.SUGGEST, f, chip_template(f), SUGGEST_MAX_WORDS),
                       {"offerIndex": i, "concession": None, "choice": proposal["choice"], "chipInInr": int(chip["amountInr"]),
                        "choices": [f"Yes, I'll chip in {interview.fmt_inr(int(chip['amountInr']))}", "No, I'd rather not"]})
    # the group never hears who was asked privately (no pressure, no blame): only that nothing fits yet. The plan is
    # shown to the group once everyone asked has said yes (reveal_deal).
    text = (DEAL_STILL_LOOKING if lead else DEAL_NONE_YET)
    interview.post(gid, "group", "text", text)
    return {"ok": True, "proposal": proposal, "suggestions": len(changers) + len(chips)}


DEAL_NONE_YET = ("Hmm, no plan works for everyone just yet with what you've all told me. Give me a little while, "
                 "I'm working on it and I'll post here as soon as I've found something.")
DEAL_STILL_LOOKING = "Still no plan that works for everyone, but I'm not giving up. I'll post here once I've got one."


def deal_changers_all_ok(gid: str, offer: dict, proposal: dict) -> bool:
    stances = {s["SK"].split("#", 1)[1]: s for s in store.query(gid, "STANCE#")}
    return all(stances.get(m, {}).get("stance") == "OK" and stances[m].get("proposal") == proposal
               for m in {ch["member"] for ch in deal_changes(offer)})


def reveal_deal(gid: str, offer: dict, names: dict) -> None:
    """Everyone asked privately said yes: show the plan to the group, without saying who changed what."""
    facts = plan_facts(offer["plan"], names)
    short = {k: v for k, v in facts.items() if k != "legs"}
    line = word(gid, "group_line", prompts.GROUP_LINE, {"news": "found a plan that works for everyone", **short},
                "Good news, I found a plan that gets everyone to Goa together!", GROUP_MAX_WORDS)
    interview.post(gid, "group", "text",
                   f"{line}\n\n{plan_text(facts)}\n\nDoes this work for everyone?"[:models.CHAT_TEXT_MAX])


def leg_key(leg: dict) -> tuple[str, str]:
    """A declined journey = this mode departing this IST day (hard.avoid, C3)."""
    return leg["mode"], engine_day(leg["depart"])


def engine_day(epoch) -> str:
    return interview.datetime.fromtimestamp(int(epoch), interview.IST).date().isoformat()


def avoided(member: dict) -> set[tuple[str, str]]:
    return {(a["mode"], a["date"]) for a in (member.get("hard") or {}).get("avoid") or []}


def decline_leg(gid: str, member: dict, leg: dict | None) -> dict:
    """Remember that this member said no to this journey (mode + day only: other days and modes stay open).
    Returns the updated member."""
    if not leg or "origin" not in member:              # never write a partial member record
        return member
    key = leg_key(leg)
    if key in avoided(member):
        return member
    avoid = list((member.get("hard") or {}).get("avoid") or []) + [{"mode": key[0], "date": key[1]}]
    update_member(gid, member, {"avoid": avoid})
    return store.get(gid, models.SK.member(member["memberId"])) or member


def _ladder_text(planset: dict, upto: int = 4) -> str:
    rungs = (planset.get("dayPlans") or [])[:upto]
    return "; ".join(f"{k + 1}) {interview.fmt_day(int(datetime_epoch(r['date'])))} ({int(r['onTimePct'])}% on time)"
                     for k, r in enumerate(rungs))


def datetime_epoch(date: str) -> int:
    return int(interview.datetime.fromisoformat(date).replace(tzinfo=interview.IST).timestamp()) + 12 * 3600


def propose_day(gid: str, planset: dict, ps_id: str, i: int, names: dict, intro: str = "", lead: str = "") -> dict:
    """Propose arrival day i of the ladder to EVERYONE (stances cleared: everyone is asked again)."""
    rung = planset["dayPlans"][i]
    proposal = {"planSetId": ps_id, "choice": f"day:{i}"}
    back_to_group_chat(gid)
    clear(gid, "STANCE#")
    set_meta(gid, "SET currentProposal = :p", {":p": proposal})
    facts = plan_facts(rung["plan"], names)
    day = interview.fmt_day(int(datetime_epoch(rung["date"])))
    head = (f"{intro}\n\n" if intro and i == 0 else "") + lead
    ranking = (f"Best days to arrive, ranked by fog safety and Goa's holiday calendar (our mock calendar): "
               f"{_ladder_text(planset)}. " if i == 0 else "")
    text = f"{head}{ranking}How about arriving {day}? {plan_text(facts)}\n\nDoes this work for everyone?"
    interview.post(gid, "group", "text", text[:models.CHAT_TEXT_MAX])
    overnight_heads_up(gid, rung["plan"])
    return {"ok": True, "proposal": proposal}


def next_day(planset: dict, i: int, mid: str, avoid: set[tuple[str, str]]) -> int | None:
    """The next day on the ladder whose journey for `mid` isn't one they declined."""
    rungs = planset.get("dayPlans") or []
    for j in range(i + 1, len(rungs)):
        leg = rungs[j]["plan"]["legs"].get(mid)
        if not leg or leg_key(leg) not in avoid:
            return j
    return None


def next_deal(planset: dict, i: int, mid: str, avoid: set[tuple[str, str]]) -> int | None:
    """The next deal after i whose journey for `mid` isn't one they declined (forward only: no loops)."""
    offers = planset.get("offers") or []
    for j in range(i + 1, len(offers)):
        leg = offers[j]["plan"]["legs"].get(mid)
        if not leg or leg_key(leg) not in avoid:
            return j
    return None


def _day_text(leg: dict) -> str:
    return interview.fmt_day(int(leg["depart"]))


def replan_after_no(gid: str, name: str, leg: dict | None) -> None:
    what = f" the {leg['mode']} on {_day_text(leg)}" if leg else " that plan"
    interview.post(gid, "group", "system", f"Noted: {name} would rather not take{what}. Re-planning with everyone's latest "
                                           f"preferences…")
    replan(gid)


def maybe_finalize(gid: str, proposal: dict) -> dict | None:
    """Everyone OK on the same proposal -> FINALIZING + one finalize message, exactly once (conditional write)."""
    if all_ok(gid, proposal) and set_meta(
            gid, "SET chatPhase = :f", {":f": "FINALIZING", ":gc": "GROUP_CHAT", ":p": proposal["planSetId"],
                                        ":c": proposal["choice"]},
            condition="chatPhase = :gc AND currentProposal.planSetId = :p AND currentProposal.choice = :c"):
        interview.post(gid, "group", "finalize", "Everyone's on board 🎉 Press FINALIZE to lock the trip.", proposal)
        return {"ok": True, "action": "finalize"}
    return None


# ------------------------------------------------------------------ classification
def keyword_stance(text: str) -> str:
    t = text.lower()
    if re.search(NOT_OK_RE, t):
        return "NOT_OK"
    if re.search(OK_RE, t):
        return "OK"
    return "UNKNOWN"


def changed(member: dict, values: dict) -> dict:
    """Only the constraint values that differ from what the member has now."""
    hard = member.get("hard") or {}
    now = {"origin": member.get("origin"), "modes": hard.get("modes"), "budget": member.get("budget"),
           "earliestDepart": hard.get("earliestDepart"), "latestArrive": hard.get("latestArrive"),
           "noOvernight": hard.get("noOvernight")}
    out = {}
    for k in CONSTRAINT_KEYS:
        if k in values and values[k] is not None:
            same = sorted(values[k]) == sorted(now[k] or []) if k == "modes" else values[k] == now[k]
            if not same:
                out[k] = values[k]
    return out


def relative_to_current(text: str, member: dict, det: dict) -> dict:
    """Read a chat message as a change to the member's latest preferences, not as a fresh interview answer:
    "train too" adds a mode, "I don't want the train" removes one, "a day earlier" moves the earliest start back,
    and "I can travel on the 28th" only ever loosens the dates (never tightens them)."""
    t, hard, out = text.lower(), member.get("hard") or {}, dict(det)
    current = hard.get("modes") or list(models.MODES)
    if "modes" in out:
        if re.search(r"\b(too|also|as well)\b", t):
            out["modes"] = [m for m in models.MODES if m in set(current) | set(out["modes"])]
        elif re.search(_MODE_NEG, t) and len(out["modes"]) < len(models.MODES):
            removed = set(models.MODES) - set(out["modes"])
            out["modes"] = [m for m in current if m not in removed] or out["modes"]
    rel = re.search(r"\b(a|one|1|two|2|three|3)\s+days?\s+(earlier|sooner|before|later|after)\b", t)
    if rel and hard.get("earliestDepart"):
        n = _REL_DAYS[rel.group(1)] * (-1 if rel.group(2) in ("earlier", "sooner", "before") else 1)
        out["earliestDepart"] = int(hard["earliestDepart"]) + n * 86400
    elif "earliestDepart" in out and hard.get("earliestDepart") and re.search(r"\bi (can|could)\b", t) \
            and int(out["earliestDepart"]) > int(hard["earliestDepart"]):
        out.pop("earliestDepart")                       # "I can travel on the 28th" when they could already go earlier
    return out


def classify(gid: str, text: str, channel: str, room: dict, member: dict, proposal_short: str | None,
             pending: dict | None, force_parse: bool = False) -> dict:
    """-> {stance, reason, newConstraint (changed values only), acceptsOffer (None|bool)}; never raises."""
    private = channel != "group"
    out = {"stance": keyword_stance(text), "reason": "keyword rules", "newConstraint": {}, "acceptsOffer": None}
    if force_parse or re.search(CHANGE_CUE, text, re.I):     # no proposal yet: any message may loosen something
        det = relative_to_current(text, member, interview.parse_reply(text, None, room, {}))
        out["newConstraint"] = changed(member, det)
        if out["stance"] == "OK" and not re.search(STRONG_CUE, text, re.I):
            out["newConstraint"] = {}
    if private and pending:
        out["acceptsOffer"] = True if interview._is_yes(text) or re.search(r"\b(that works|suggest it)\b", text, re.I) else \
            (False if re.search(NOT_OK_RE + r"|rather not", text, re.I) else None)
    if guard.looks_like_injection(text):
        print(json.dumps({"msg": "possible prompt injection in chat", "groupId": gid}))
    if not guard.allow_call(gid):
        return out
    context = {"proposedPlan": proposal_short, "channel": "private" if private else "group",
               "authorConstraints": {k: member.get(k) for k in ("origin", "budget")} | (member.get("hard") or {}),
               "offeredSuggestion": (pending or {}).get("text")}
    prompt = f"<context>{json.dumps(context, ensure_ascii=False)}</context>\n<message>{guard.sanitise_user_text(text)}</message>"
    try:
        from capture import parse_json_object
        raw = parse_json_object(llm.ask("stance", prompts.STANCE, prompt))
    except Exception as exc:                                       # noqa: BLE001
        print(json.dumps({"msg": "stance failed", "groupId": gid, "error": type(exc).__name__}))
        return out
    if not isinstance(raw, dict):
        return out
    if raw.get("stance") in models.STANCES:
        out["stance"] = raw["stance"]
        reason = raw.get("reason")
        out["reason"] = re.sub(r"\d", "", reason)[:80] if isinstance(reason, str) else "model"
    nc = raw.get("newConstraint")
    if isinstance(nc, dict):
        values = interview.validate_slots(nc, room, {})
        out["newConstraint"] = changed(member, {k: v for k, v in values.items() if k in CONSTRAINT_KEYS})
    elif nc is None and "newConstraint" in raw:
        out["newConstraint"] = {}
    if private and pending and isinstance(raw.get("acceptsOffer"), bool):
        out["acceptsOffer"] = raw["acceptsOffer"]
    return out


# ------------------------------------------------------------------ actions
def pending_suggestion(gid: str, member_id: str) -> dict | None:
    """The newest suggestion in this member's private chat, if it was not answered yet (no later message from them...
    is answered when a later agent text exists)."""
    msgs = interview.private_history(gid, member_id)
    for m in reversed(msgs):
        if m.get("author") == models.AGENT_AUTHOR and m.get("kind") == "suggestion":
            return m
        if m.get("author") == models.AGENT_AUTHOR and m.get("kind") in ("text", "system"):
            return None
    return None


def update_member(gid: str, member: dict, change: dict) -> None:
    m = {k: v for k, v in member.items() if k not in ("PK", "SK")}
    hard = dict(m.get("hard") or {})
    for k, v in change.items():
        if k in ("origin", "budget"):
            m[k] = int(v) if k == "budget" else v
        else:
            hard[k] = v
    m["hard"], m["version"] = hard, store.now()
    m["relaxable"] = [r for r in m.get("relaxable") or []
                      if not (r.startswith("modes+") and r[6:] in hard.get("modes", []))
                      and not (r == "noOvernight" and not hard.get("noOvernight"))]
    store.put(gid, models.SK.member(m["memberId"]), m)


def change_text(name: str, change: dict) -> str:
    what = []
    if "earliestDepart" in change or "latestArrive" in change:
        what.append("dates")
    if "budget" in change:
        what.append("budget")
    if "modes" in change or "noOvernight" in change:
        what.append("travel options")
    if "origin" in change:
        what.append("starting city")
    return f"Got it, re-planning with {name}'s new {' and '.join(what) or 'preferences'}…"


def replan(gid: str) -> None:
    set_meta(gid, "SET #s = :p, currentProposal = :n", {":p": "PLANNING", ":n": None}, names={"#s": "status"})
    try:
        interview.start_planning(gid)
    except Exception as exc:                                       # noqa: BLE001
        print(json.dumps({"level": "ERROR", "msg": "replan failed", "groupId": gid, "error": type(exc).__name__}))
        set_meta(gid, "SET #s = :f", {":f": "PLANNING_FAILED"}, names={"#s": "status"})
        interview.post(gid, "group", "system", "I couldn't start re-planning just now. Please try again in a minute.")


def better_plan_for(planset: dict, member_id: str, current: str) -> dict | None:
    """The other plan label where this member's regret is lowest (and lower than now)."""
    plans = planset.get("plans") or []
    cur = plan_for(planset, current)
    if not cur:
        return None
    mine = float(cur["fair"]["regret"].get(member_id, 1))
    alts = [p for p in plans if p["label"] != current and float(p["fair"]["regret"].get(member_id, 1)) < mine]
    return min(alts, key=lambda p: float(p["fair"]["regret"][member_id])) if alts else None


def alt_facts(cur: dict, alt: dict, member_id: str, names: dict) -> dict:
    a, c = alt["legs"].get(member_id), cur["legs"].get(member_id)
    f = {"friend": names.get(member_id, member_id), "otherPlan": alt["label"], "currentPlan": cur["label"],
         "otherPlanSpreadHours": spread_h(alt), "currentPlanSpreadHours": spread_h(cur),
         "otherPlanTotalInr": int(alt["totalCost"]), "currentPlanTotalInr": int(cur["totalCost"])}
    if a and c:
        f.update(yourPriceOtherInr=int(a["price"]), yourPriceNowInr=int(c["price"]),
                 yourModeOther=a["mode"], yourArrivalOther=interview.fmt_day(int(a["arrive"])) + " " + _hhmm(int(a["arrive"])))
    return f


def alt_template(f: dict) -> str:
    you = ""
    if "yourPriceOtherInr" in f:
        you = (f" You'd take a {f['yourModeOther']} arriving {f['yourArrivalOther']} for "
               f"{interview.fmt_inr(f['yourPriceOtherInr'])} (now {interview.fmt_inr(f['yourPriceNowInr'])}).")
    return (f"Thanks for saying so. The {f['otherPlan']} plan may suit you better: everyone lands within "
            f"{f['otherPlanSpreadHours']} h (now {f['currentPlanSpreadHours']} h).{you} Want me to suggest it to the group?")


def all_ok(gid: str, proposal: dict) -> bool:
    members = [m["memberId"] for m in store.query(gid, "MEMBER#")]
    stances = {s["SK"].split("#", 1)[1]: s for s in store.query(gid, "STANCE#")}
    return bool(members) and all(
        stances.get(m, {}).get("stance") == "OK" and stances[m].get("proposal") == proposal for m in members)


def write_stance(gid: str, member_id: str, stance: str, proposal: dict, reason: str, at: int) -> None:
    store.put(gid, models.sk_stance(member_id), {"stance": stance, "proposal": proposal, "reason": reason, "at": int(at)})


def adopt(gid: str, planset: dict, ps_id: str, choice: str, by: str, names: dict, phrase: str) -> dict:
    """A member's yes to a suggestion -> the new currentProposal; old stances were about another plan."""
    proposal = {"planSetId": ps_id, "choice": choice}
    back_to_group_chat(gid)
    clear(gid, "STANCE#")
    set_meta(gid, "SET currentProposal = :p", {":p": proposal})
    write_stance(gid, by, "OK", proposal, "accepted the suggestion", store.now())
    plan = plan_for(planset, choice)
    facts = plan_facts(plan, names)                     # the group isn't told who changed what
    short = {k: v for k, v in facts.items() if k != "legs"}
    line = word(gid, "group_line", prompts.GROUP_LINE, short,
                "Good news, I found a plan that works better for everyone!", GROUP_MAX_WORDS)
    interview.post(gid, "group", "text",
                   f"{line}\n\n{plan_text(facts)}\n\nDoes this work for everyone?"[:models.CHAT_TEXT_MAX])
    return proposal


# ------------------------------------------------------------------ lock (debounce)
def acquire(gid: str, owner: str) -> bool:
    from botocore.exceptions import ClientError
    deadline = time.time() + LOCK_WAIT_S
    while True:
        now = store.now()
        try:
            store.table().put_item(Item={"PK": store.pk(gid), "SK": models.SK.LOCK, "owner": owner,
                                         "expiresAt": now + LOCK_TTL_S},
                                   ConditionExpression="attribute_not_exists(SK) OR expiresAt < :now",
                                   ExpressionAttributeValues={":now": now})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        if time.time() >= deadline:
            return False
        time.sleep(0.5)


def release(gid: str, owner: str) -> None:
    from botocore.exceptions import ClientError
    try:
        store.table().delete_item(Key={"PK": store.pk(gid), "SK": models.SK.LOCK},
                                  ConditionExpression="#o = :o", ExpressionAttributeNames={"#o": "owner"},
                                  ExpressionAttributeValues={":o": owner})
    except ClientError:
        pass


# ------------------------------------------------------------------ chat_turn
def chat_turn(event) -> dict:
    gid, mid, msg_id = event.get("groupId", ""), event.get("memberId", ""), event.get("msgId", "")
    owner = f"chat:{msg_id}"
    if not acquire(gid, owner):
        print(json.dumps({"msg": "chat lock busy, continuing", "groupId": gid}))
    try:
        return _chat_turn(gid, mid, msg_id)
    finally:
        release(gid, owner)


def _chat_turn(gid: str, mid: str, msg_id: str) -> dict:
    room = store.get(gid, models.SK.META)
    msg = store.get(gid, models.sk_msg(msg_id))
    member = store.get(gid, models.SK.member(mid))
    if not room or not msg or not member or room.get("chatPhase") not in ("GROUP_CHAT", "FINALIZING"):
        return {"ok": False, "reason": "not in group chat"}
    if msg.get("author") != mid:
        return {"ok": False, "reason": "author mismatch"}
    channel, text = msg["channel"], msg.get("text") or ""
    names = _names(gid)
    name = names.get(mid, mid)
    proposal = room.get("currentProposal")
    ps_id = (proposal or {}).get("planSetId") or room.get("currentPlanSet")
    planset = store.get(gid, models.SK.planset(ps_id)) if ps_id else {}
    planset = planset or {}
    pending = pending_suggestion(gid, mid) if channel != "group" else None
    newest = channel != "group" or not any(
        m["msgId"] > msg_id and m.get("channel") == "group" and m.get("author") != models.AGENT_AUTHOR
        for m in store.query(gid, "MSG#"))
    short = f"{proposal['choice']} plan" if proposal else None

    if channel != "group" and re.search(r"\b(re-?plan|try again)\b", text, re.I) or \
            channel == "group" and re.fullmatch(r"\s*(re-?plan|try again)\s*[.!]*\s*", text, re.I):
        replan(gid)
        interview.post(gid, "group", "system", "Re-planning with everyone's current preferences…")
        return {"ok": True, "action": "replan"}

    nov = interview.parse_no_overnight(text, False)
    if nov is not None:
        remember_overnight(gid, mid, nov)
    c = classify(gid, text, channel, room, member, short, pending, force_parse=not proposal)
    if pending and text.strip() in ((pending.get("data") or {}).get("choices") or []):
        c["newConstraint"] = {}      # a chip click ("Yes, I'll chip in ₹1,150") answers the suggestion; it is not a new budget
        c["acceptsOffer"] = c["acceptsOffer"] if c["acceptsOffer"] is not None else not text.lower().startswith("no")

    # 1. changed constraint -> re-plan (one group line)
    if c["newConstraint"]:
        update_member(gid, member, c["newConstraint"])
        back_to_group_chat(gid)
        clear(gid, "STANCE#")
        interview.post(gid, "group", "system", change_text(name, c["newConstraint"]))
        replan(gid)
        return {"ok": True, "action": "replan", "change": sorted(c["newConstraint"])}

    # 2. an answer to a private suggestion
    if pending and c["acceptsOffer"] is not None:
        data = pending.get("data") or {}
        if proposal and data.get("choice") == proposal["choice"] and proposal["choice"].startswith("offer:"):
            return answer_deal(gid, mid, name, data, c["acceptsOffer"], proposal, planset, ps_id, names, msg["ts"])
        if c["acceptsOffer"] and data.get("choice") and plan_for(planset, data["choice"]):
            conc = data.get("concession")
            phrase = CONCESSION_THEY.get(conc, conc) if conc else f"the {data['choice']} plan"
            new = adopt(gid, planset, ps_id, data["choice"], mid, names, phrase)
            interview.post(gid, models.private_channel(mid), "text", "Thanks! I've told the group.")
            return {"ok": True, "action": "adopted", "proposal": new}
        if c["acceptsOffer"] is False:
            interview.post(gid, models.private_channel(mid), "text",
                           "No problem. Tell me in the group what would work for you, and I'll re-plan.")
            if proposal:
                write_stance(gid, mid, "NOT_OK", proposal, "declined the suggestion", msg["ts"])
            return {"ok": True, "action": "declined"}

    if not proposal:
        return {"ok": True, "action": "none", "reason": "no proposal yet"}

    # 3. stance on the current proposal
    if c["stance"] != "UNKNOWN":
        write_stance(gid, mid, c["stance"], proposal, c["reason"], msg["ts"])

    if c["stance"] == "NOT_OK":
        if back_to_group_chat(gid) and newest:
            interview.post(gid, "group", "system", f"{name} isn't sure about this plan yet, so let's hold FINALIZE for a moment.")
        leg = (plan_for(planset, proposal["choice"]) or {}).get("legs", {}).get(mid)
        member = decline_leg(gid, member, leg)
        if proposal["choice"].startswith("day:"):
            j = next_day(planset, int(proposal["choice"].split(":")[1]), mid, avoided(member))
            if j is not None:
                return {**propose_day(gid, planset, ps_id, j, names, lead=f"That day doesn't work for {name}, so let's "
                                                                          f"try the next best day. "), "action": "next_day"}
            replan_after_no(gid, name, leg)
            return {"ok": True, "action": "replan_after_no"}
        if proposal["choice"].startswith("offer:"):
            j = next_deal(planset, int(proposal["choice"].split(":")[1]), mid, avoided(member))
            if j is not None:
                return {**propose_deal(gid, planset, ps_id, j, names, lead="That doesn't work for everyone, so here's "
                                                                          "another way. "), "action": "next_deal"}
            replan_after_no(gid, name, leg)
            return {"ok": True, "action": "replan_after_no"}
        alt = better_plan_for(planset, mid, proposal["choice"])
        if alt and leg_key(alt["legs"][mid]) in avoided(member):
            alt = None                                  # the "better" plan uses the journey they just turned down
        if alt:
            f = alt_facts(plan_for(planset, proposal["choice"]), alt, mid, names)
            text_ = word(gid, "suggest", prompts.SUGGEST, f, alt_template(f), SUGGEST_MAX_WORDS)
            interview.post(gid, models.private_channel(mid), "suggestion", text_,
                           {"offerIndex": None, "concession": None, "choice": alt["label"],
                            "choices": ["Yes, suggest it", "No, keep the current plan"]})
        else:
            replan_after_no(gid, name, leg)              # never a dead end: search again with the journey avoided
            return {"ok": True, "action": "replan_after_no"}
        return {"ok": True, "action": "not_ok", "alternative": alt["label"] if alt else None}

    # 4. everyone OK on the same proposal -> FINALIZING, exactly once
    if c["stance"] == "OK" and (done := maybe_finalize(gid, proposal)):
        return done
    return {"ok": True, "action": "stance", "stance": c["stance"]}


def accepted_values(member: dict, asks: list[str], leg: dict) -> dict:
    """What a "yes" to a deal ask means for the member's record, as concrete values from the accepted journey
    (so a later re-plan never asks again): a mode is added, overnight allowed, the earliest start / latest arrival moved
    to fit this journey, the budget raised to exactly its price."""
    hard, out = member.get("hard") or {}, {}
    modes = list(hard.get("modes") or models.MODES)
    for a in asks:
        if a.startswith("modes+") and a[6:] not in modes:
            modes.append(a[6:])
            out["modes"] = [m for m in models.MODES if m in modes]
        elif a == "noOvernight" and hard.get("noOvernight"):
            out["noOvernight"] = False
        elif a.startswith("dates-") and hard.get("earliestDepart") and int(leg["depart"]) < int(hard["earliestDepart"]):
            out["earliestDepart"] = int(leg["depart"])
        elif a.startswith("later+") and hard.get("latestArrive") and int(leg["arrive"]) > int(hard["latestArrive"]):
            out["latestArrive"] = int(leg["arrive"])
        elif a.startswith("budget+") and int(leg["price"]) > int(member.get("budget") or 0):
            out["budget"] = int(leg["price"])
    return out


def chip_in_declined(gid: str, mid: str) -> bool:
    return bool((store.get(gid, models.sk_interview(mid)) or {}).get("declinedChipIn"))


def remember_chip_in_declined(gid: str, mid: str) -> None:
    from botocore.exceptions import ClientError
    try:
        store.table().update_item(Key={"PK": store.pk(gid), "SK": models.sk_interview(mid)},
                                  UpdateExpression="SET declinedChipIn = :t", ExpressionAttributeValues={":t": True},
                                  ConditionExpression="attribute_exists(SK)")
    except ClientError:
        pass


def answer_deal(gid: str, mid: str, name: str, data: dict, yes: bool, proposal: dict, planset: dict, ps_id: str,
                names: dict, at: int) -> dict:
    """A yes/no to a deal ask or a chip-in request for the CURRENT proposal."""
    me = models.private_channel(mid)
    chip = data.get("chipInInr")
    if chip:
        if yes:
            write_stance(gid, mid, "OK", proposal, "will chip in", at)
            interview.post(gid, me, "text", f"Thanks! I've noted your {interview.fmt_inr(int(chip))} chip-in.")
            return maybe_finalize(gid, proposal) or {"ok": True, "action": "chip_in"}
        remember_chip_in_declined(gid, mid)                 # later deals won't ask them to chip in again
        interview.post(gid, me, "text", "No problem, you won't be asked to chip in. If the plan itself works for you, "
                                        "say ok in the group.")
        return {"ok": True, "action": "chip_in_declined"}
    if yes:
        member = store.get(gid, models.SK.member(mid)) or {}
        leg = (plan_for(planset, proposal["choice"]) or {}).get("legs", {}).get(mid)
        asks = [ch["concession"] for ch in deal_changes(planset["offers"][int(proposal["choice"].split(":")[1])])
                if ch["member"] == mid]
        values = accepted_values(member, asks, leg) if leg and "origin" in member else {}
        if values:
            update_member(gid, member, values)              # the yes becomes their latest preference
        write_stance(gid, mid, "OK", proposal, "accepted the change", at)
        interview.post(gid, me, "text", "Thanks, that really helps! I'll share the plan with the group.")
        offer = planset["offers"][int(proposal["choice"].split(":")[1])]
        if deal_changers_all_ok(gid, offer, proposal):
            reveal_deal(gid, offer, names)
        return maybe_finalize(gid, proposal) or {"ok": True, "action": "deal_accepted"}
    interview.post(gid, me, "text", "No problem. I'll look for another way.")
    i = int(proposal["choice"].split(":")[1])
    leg = (plan_for(planset, proposal["choice"]) or {}).get("legs", {}).get(mid)
    member = decline_leg(gid, store.get(gid, models.SK.member(mid)) or {"memberId": mid}, leg)
    j = next_deal(planset, i, mid, avoided(member))
    if j is not None:
        return {**propose_deal(gid, planset, ps_id, j, names, lead="That change doesn't work, so here's another way. "),
                "action": "next_deal"}
    replan_after_no(gid, name, leg)                     # the search runs again on everyone's latest preferences
    return {"ok": True, "action": "replan_after_no"}
