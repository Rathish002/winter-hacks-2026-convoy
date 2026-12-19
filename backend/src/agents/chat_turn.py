"""Group mediator (R7, CONTRACTS.md §8): plans_ready + chat_turn.

plans_ready {groupId, planSetId|null}  end of PlanningStateMachine (async). Posts the plan to the group and sets
    META.currentProposal; when no plan fits, sends each Offer as a PRIVATE suggestion to offer.member only (the group
    gets a neutral line). planSetId null = planning failed.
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
                  "modes+flight": "fly", "modes+bus": "take a bus", "modes+train": "take a train"}
CONCESSION_THEY = {"noOvernight": "travel overnight", "budget+15%": "stretch their budget by 15%",
                   "modes+flight": "fly", "modes+bus": "take a bus", "modes+train": "take a train"}
OK_RE = (r"\b(ok|okay|fine|agree[sd]?|works|works for me|sure|yes|yep|yeah|done|perfect|great|chalo|chalega|let'?s go|"
         r"sounds good|looks good|i'?m in|count me in)\b|👍|✅")
NOT_OK_RE = (r"\b(no(?! problem| worries| issue)|nope|not ok|not okay|can'?t|cannot|won'?t|too (expensive|costly|early|late|long)|don'?t like|"
             r"nahi|not possible|doesn'?t work|not for me)\b|👎")
CHANGE_CUE = r"\b(actually|now|instead|change|update|only|can'?t|cannot|won'?t|not before|not after|max|budget is|my budget)\b"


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
                     "priceInr": int(o["price"])})
    return {"arrivalSpreadHours": spread_h(plan), "totalCostInr": int(plan["totalCost"]),
            "everyoneOnTimePct": int(round(100 * float(plan["risk"]["pAllByTarget"]))), "legs": legs}


def _hhmm(epoch: int) -> str:
    return time.strftime("%H:%M", time.gmtime(epoch + 19800))


def plan_text(facts: dict) -> str:
    legs = "; ".join(f"{l['name']}: {l['mode']} from {l['from']}, arrives {l['arrives']} ({interview.fmt_inr(l['priceInr'])})"
                     for l in facts["legs"])
    return (f"everyone lands within {facts['arrivalSpreadHours']} h of each other, "
            f"{interview.fmt_inr(facts['totalCostInr'])} in total, {facts['everyoneOnTimePct']}% chance all are on time. {legs}.")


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
    labels = [p["label"] for p in planset.get("plans") or []]
    choice = next((l for l in PREFERRED_LABELS if l in labels), labels[0] if labels else None)
    proposal = {"planSetId": ps_id, "choice": choice} if choice else None
    set_meta(gid, "SET currentProposal = :p", {":p": proposal})
    if proposal:
        plan = plan_for(planset, choice)
        facts = {"proposedPlan": choice, **plan_facts(plan, names)}
        intro = (planset.get("explanation") or "").strip()
        text = (f"{intro}\n\n" if intro else "") + f"I suggest the {choice} plan: {plan_text(facts)} Does this work for everyone?"
        interview.post(gid, "group", "text", text[:models.CHAT_TEXT_MAX])
        return {"ok": True, "proposal": proposal}
    # no plan fits: one private suggestion per member who could unlock one (their best offer), neutral group line
    sent = {}
    for i, o in enumerate(planset.get("offers") or []):
        if o["member"] in sent:
            continue
        f = offer_facts(planset, i, names)
        text = word(gid, "suggest", prompts.SUGGEST, f, offer_template(f), SUGGEST_MAX_WORDS)
        interview.post(gid, models.private_channel(o["member"]), "suggestion", text,
                       {"offerIndex": i, "concession": o["concession"], "choice": f"offer:{i}",
                        "choices": ["Yes, that works", "No, I'd rather not"]})
        sent[o["member"]] = i
    if sent:
        who = "the person who can help" if len(sent) == 1 else "the people who can help"
        interview.post(gid, "group", "text", f"No plan gets everyone to Goa together yet, but one small change would make it "
                                             f"work. I've messaged {who} privately.")
    else:
        interview.post(gid, "group", "text", "No plan gets everyone to Goa together with these preferences. Could someone "
                                             "loosen a date, budget or travel mode? Tell me here and I'll re-plan.")
    return {"ok": True, "proposal": None, "suggestions": len(sent)}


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


def classify(gid: str, text: str, channel: str, room: dict, member: dict, proposal_short: str | None,
             pending: dict | None) -> dict:
    """-> {stance, reason, newConstraint (changed values only), acceptsOffer (None|bool)}; never raises."""
    private = channel != "group"
    out = {"stance": keyword_stance(text), "reason": "keyword rules", "newConstraint": {}, "acceptsOffer": None}
    if re.search(CHANGE_CUE, text, re.I):
        det = interview.parse_reply(text, None, room, {})
        out["newConstraint"] = changed(member, det)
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
    facts = {"friend": names.get(by, by), "change": phrase, **plan_facts(plan, names)}
    short = {k: v for k, v in facts.items() if k != "legs"}
    line = word(gid, "group_line", prompts.GROUP_LINE, short,
                f"{names.get(by, by)} agreed to {phrase}, so everyone can arrive within {short['arrivalSpreadHours']} h of "
                f"each other. Does this work for everyone?", GROUP_MAX_WORDS)
    interview.post(gid, "group", "text", f"{line}\nThe plan: {plan_text(facts)}"[:models.CHAT_TEXT_MAX])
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

    c = classify(gid, text, channel, room, member, short, pending)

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
        alt = better_plan_for(planset, mid, proposal["choice"]) if not proposal["choice"].startswith("offer:") else None
        if alt:
            f = alt_facts(plan_for(planset, proposal["choice"]), alt, mid, names)
            text_ = word(gid, "suggest", prompts.SUGGEST, f, alt_template(f), SUGGEST_MAX_WORDS)
            interview.post(gid, models.private_channel(mid), "suggestion", text_,
                           {"offerIndex": None, "concession": None, "choice": alt["label"],
                            "choices": ["Yes, suggest it", "No, keep the current plan"]})
        else:
            interview.post(gid, models.private_channel(mid), "text",
                           "Thanks for saying so. What would make it work for you (a date, your budget, or a travel mode)? "
                           "Tell me and I'll re-plan.")
        return {"ok": True, "action": "not_ok", "alternative": alt["label"] if alt else None}

    # 4. everyone OK on the same proposal -> FINALIZING, exactly once
    if c["stance"] == "OK" and all_ok(gid, proposal):
        if set_meta(gid, "SET chatPhase = :f", {":f": "FINALIZING", ":gc": "GROUP_CHAT", ":p": proposal["planSetId"],
                                                ":c": proposal["choice"]},
                    condition="chatPhase = :gc AND currentProposal.planSetId = :p AND currentProposal.choice = :c"):
            interview.post(gid, "group", "finalize", "Everyone's on board 🎉 Press FINALIZE to lock the trip.", proposal)
            return {"ok": True, "action": "finalize"}
    return {"ok": True, "action": "stance", "stance": c["stance"]}
