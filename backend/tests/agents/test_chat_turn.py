"""R7 group mediator: plans_ready + chat_turn (CONTRACTS.md §8). Model faked, DynamoDB moto, planning start faked.
Plan sets come from the contract fixtures, trimmed to three members (arjun, rohan, sana)."""
import copy
import json

import pytest

import chat_turn as ct
import interview
import llm
from conftest import FIXTURES
from converge_common import models, store

GID = "c2d3e4f5"
TRIO = ("arjun", "rohan", "sana")


def _trim(planset):
    ps = copy.deepcopy(planset)
    for p in ps["plans"] + [o["plan"] for o in ps["offers"]]:
        p["legs"] = {m: o for m, o in p["legs"].items() if m in TRIO}
        p["fair"]["regret"] = {m: r for m, r in p["fair"]["regret"].items() if m in TRIO}
    return ps


READY = _trim(json.loads((FIXTURES / "plans_ready.json").read_text(encoding="utf-8"))["planSet"])
INFEASIBLE = _trim(json.loads((FIXTURES / "plans_infeasible.json").read_text(encoding="utf-8"))["planSet"])
MEMBERS = {m["memberId"]: m for m in json.loads((FIXTURES / "group.json").read_text(encoding="utf-8"))["membersFull"]
           if m["memberId"] in TRIO}


class Model:
    """Fake llm.ask: per-mode answers (str, or an Exception to raise). Missing mode -> raise (= Bedrock down)."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    def __call__(self, mode, system, prompt):
        self.calls.append((mode, prompt))
        a = self.answers.get(mode, RuntimeError("bedrock down"))
        if isinstance(a, Exception):
            raise a
        return a(prompt) if callable(a) else a


@pytest.fixture
def room(ddb_table, monkeypatch):
    def setup(planset=READY, phase="GROUP_CHAT", model=None, overnight_known=True):
        store.put(GID, models.SK.META, {"groupId": GID, "name": "NYE in Goa", "chatPhase": phase, "status": "PLANS_READY",
                                        "currentPlanSet": planset["planSetId"], "currentProposal": None, "roomCode": "K7M2QX",
                                        "tripStartEpoch": 1797877800, "tripEndEpoch": 1798137000,
                                        "arriveFromEpoch": 1797877800, "arriveToEpoch": 1798137000, "budgetPerPerson": 5000})
        for m in MEMBERS.values():
            store.put(GID, models.SK.member(m["memberId"]), m)
            if overnight_known:              # they answered the overnight question, so no heads-up (R11) muddies the asserts
                store.put(GID, models.sk_interview(m["memberId"]),
                          {"slots": {"noOvernight": m["hard"]["noOvernight"]}, "missing": [], "done": True, "turns": 3})
        store.put(GID, models.SK.planset(planset["planSetId"]), planset)
        monkeypatch.setattr(llm, "ask", model or Model())
        started = []
        monkeypatch.setattr(interview, "start_planning", lambda gid: started.append(gid) or "run")
        return started
    return setup


def say(mid, text, channel="group"):
    ms = interview._next_ms()
    msg = {"msgId": models.new_msg_id(ms, "beef"), "ts": ms // 1000,
           "channel": channel if channel == "group" else models.private_channel(mid),
           "author": mid, "kind": "text", "text": text, "data": None}
    store.put(GID, models.sk_msg(msg["msgId"]), msg)
    return ct.chat_turn({"mode": "chat_turn", "groupId": GID, "memberId": mid, "msgId": msg["msgId"]})


def msgs(channel=None, author="agent"):
    out = sorted(store.query(GID, "MSG#"), key=lambda m: m["msgId"])
    return [m for m in out if (channel is None or m["channel"] == channel) and (author is None or m["author"] == author)]


def meta():
    return store.get(GID, models.SK.META)


def ready():
    return ct.plans_ready({"mode": "plans_ready", "groupId": GID, "planSetId": READY["planSetId"]})


# ------------------------------------------------------------------ plans_ready
def test_plans_ready_posts_one_group_plan_and_sets_proposal(room):
    room(overnight_known=False)
    out = ready()
    assert out["proposal"] == {"planSetId": READY["planSetId"], "choice": "safest"}
    assert meta()["currentProposal"] == out["proposal"]
    [g] = msgs("group")
    assert g["kind"] == "text" and "I'd go with the safest plan" in g["text"] and "Does this work for everyone?" in g["text"]
    assert g["text"].startswith(READY["explanation"][:30])
    assert all(n in g["text"] for n in ("Arjun", "Rohan", "Sana"))
    private = [m for m in msgs() if m["channel"] != "group"]                # only overnight heads-ups, to overnight legs
    overnight = {mid for mid, leg in ct.plan_for(READY, "safest")["legs"].items() if leg.get("overnight")}
    assert {m["channel"] for m in private} == {models.private_channel(mid) for mid in overnight}
    assert all(m["text"].startswith("Heads-up: in this plan your") and "no overnight" in m["text"] for m in private)


def test_overnight_heads_up_skipped_when_they_already_answered_and_no_overnight_replans(room):
    started = room(overnight_known=False)
    overnight = [mid for mid, leg in ct.plan_for(READY, "safest")["legs"].items()
                 if leg.get("overnight") and not MEMBERS[mid]["hard"]["noOvernight"]]
    assert len(overnight) >= 1, "fixture needs an overnight leg for someone who allows overnight"
    told = overnight[0]
    store.put(GID, models.sk_interview(told), {"slots": {}, "missing": [], "done": True, "turns": 3})
    for mid in MEMBERS:                                                     # everyone else already answered
        if mid != told:
            store.put(GID, models.sk_interview(mid), {"slots": {"noOvernight": False}, "missing": [], "done": True, "turns": 3})
    ready()
    assert [m for m in msgs() if m["channel"] != "group" and m["channel"] != models.private_channel(told)] == []
    assert msgs(models.private_channel(told))[0]["text"].startswith("Heads-up")
    out = say(told, "no overnight please", channel="private")
    assert out["action"] == "replan" and started == [GID]
    assert store.get(GID, models.SK.member(told))["hard"]["noOvernight"] is True
    assert store.get(GID, models.sk_interview(told))["slots"]["noOvernight"] is True    # remembered: no repeat heads-up


def test_infeasible_proposes_best_deal_and_asks_only_the_changer_privately(room):
    room(INFEASIBLE)
    out = ct.plans_ready({"groupId": GID, "planSetId": INFEASIBLE["planSetId"]})
    assert out["suggestions"] == 1
    assert meta()["currentProposal"] == {"planSetId": INFEASIBLE["planSetId"], "choice": "offer:0"}
    [s] = msgs("private:sana")
    assert s["kind"] == "suggestion" and s["data"]["offerIndex"] == 0 and s["data"]["choice"] == "offer:0"
    assert s["data"]["concession"] == "noOvernight" and "travel overnight" in s["text"]
    assert "leaving" in s["text"] and "₹1,060" in s["text"]                     # her exact journey and price
    assert msgs("private:rohan") == [] and msgs("private:arjun") == []         # no chipIn in this fixture
    [g] = msgs("group")
    assert g["text"] == ct.DEAL_NONE_YET                     # the group isn't told who was asked privately, or the plan yet
    assert "Sana" not in g["text"] and "privately" not in g["text"]


def _deals():
    """INFEASIBLE + C3 fields: deal 0 = sana overnight with chip-ins (arjun pushed ₹120 over budget), deal 1 = sana
    leaves a day earlier, deal 2 = sana overnight again (must be skipped after she declines overnight)."""
    ps = copy.deepcopy(INFEASIBLE)
    o = ps["offers"][0]
    o.update(concessions=[{"member": "sana", "concession": "noOvernight"}], cost=1.5,
             chipIn=[{"member": "arjun", "amountInr": 1500, "overBudgetInr": 120},
                     {"member": "rohan", "amountInr": 1500, "overBudgetInr": 1030}], compensationPerOther=1500)
    later = copy.deepcopy(o)
    later.update(concession="dates-1d", concessions=[{"member": "sana", "concession": "dates-1d"}], cost=2.0, chipIn=[],
                 compensationPerOther=None)
    for k in ("depart", "arrive"):                                       # a different day: still allowed after a "no"
        later["plan"]["legs"]["sana"][k] -= 86400
    again = copy.deepcopy(o)
    again.update(chipIn=[], cost=3.0)
    ps["offers"] = [o, again, later]
    return ps


def test_chip_in_requests_state_exact_amount_even_over_budget(room):
    ps = _deals()
    room(ps)
    ct.plans_ready({"groupId": GID, "planSetId": ps["planSetId"]})
    [a] = msgs("private:arjun")
    assert a["data"]["chipInInr"] == 1500 and a["data"]["choice"] == "offer:0"
    assert "₹1,500" in a["text"] and "₹120 over your ₹7,000 budget" in a["text"]
    assert "₹7,120" in a["text"]                                                # ticket 5,620 + 1,500
    assert "₹1,030 over your ₹3,000 budget" in msgs("private:rohan")[0]["text"]
    assert msgs("group")[-1]["text"] == ct.DEAL_NONE_YET    # chip-in asks stay private too


def test_chip_in_yes_counts_as_ok_and_no_is_harmless(room):
    ps = _deals()
    started = room(ps)
    ct.plans_ready({"groupId": GID, "planSetId": ps["planSetId"]})
    assert say("arjun", "Yes, I'll chip in ₹1,500", channel="private")["action"] == "chip_in"   # the exact chip text
    assert store.get(GID, models.SK.member("arjun"))["budget"] == 7000                        # not read as a new budget
    assert store.get(GID, models.sk_stance("arjun"))["stance"] == "OK"
    assert msgs("group")[-1]["text"] == ct.DEAL_NONE_YET    # a chip-in yes isn't announced
    assert say("rohan", "No, I'd rather not", channel="private")["action"] == "chip_in_declined"
    assert meta()["currentProposal"]["choice"] == "offer:0"                     # the deal stands
    assert say("sana", "Yes, that works", channel="private")["action"] == "deal_accepted"
    say("rohan", "ok")
    assert meta()["chatPhase"] == "FINALIZING" and started == []


def test_declining_a_change_moves_to_the_next_deal_without_it(room):
    ps = _deals()
    started = room(ps)
    ct.plans_ready({"groupId": GID, "planSetId": ps["planSetId"]})
    out = say("sana", "No, I'd rather not", channel="private")
    assert out["action"] == "next_deal" and meta()["currentProposal"]["choice"] == "offer:2"   # offer:1 = same journey
    avoid = store.get(GID, models.SK.member("sana"))["hard"]["avoid"]
    assert avoid == [{"mode": ps["offers"][0]["plan"]["legs"]["sana"]["mode"],
                      "date": ct.engine_day(ps["offers"][0]["plan"]["legs"]["sana"]["depart"])}]   # that mode, that day only
    assert "leave a day earlier" in msgs("private:sana")[-1]["text"]
    assert msgs("group")[-1]["text"] == ct.DEAL_STILL_LOOKING
    out = say("sana", "No", channel="private")
    assert out["action"] == "replan_after_no" and meta()["currentProposal"] is None and started == [GID]   # no dead end
    assert len(store.get(GID, models.SK.member("sana"))["hard"]["avoid"]) == 2
    assert msgs("group")[-1]["text"].startswith("Noted: Sana would rather not take the")


def test_budget_only_deal_states_amount_over_budget(room):
    ps = _deals()
    ps["offers"] = [ps["offers"][2]]
    ps["offers"][0].update(concession="budget+15%", concessions=[{"member": "sana", "concession": "budget+15%"}])
    ps["offers"][0]["plan"]["legs"]["sana"]["price"] = 1800                    # budget 1,600
    room(ps)
    ct.plans_ready({"groupId": GID, "planSetId": ps["planSetId"]})
    t = msgs("private:sana")[0]["text"]
    assert "₹1,800" in t and "₹200 over your ₹1,600 budget" in t and "stretch to that" in t


def test_ungrounded_number_in_suggestion_falls_back_to_template(room):
    room(INFEASIBLE, model=Model(suggest="Take the overnight train and save ₹4,321! Okay?"))
    ct.plans_ready({"groupId": GID, "planSetId": INFEASIBLE["planSetId"]})
    [s] = msgs("private:sana")
    assert "4,321" not in s["text"] and s["text"].startswith("Right now no plan gets everyone")


def test_grounded_model_suggestion_is_kept(room):
    room(INFEASIBLE, model=Model(suggest=lambda p: "If you can travel overnight, everyone lands within 4.0 h. Okay for you?"))
    ct.plans_ready({"groupId": GID, "planSetId": INFEASIBLE["planSetId"]})
    assert msgs("private:sana")[0]["text"].startswith("If you can travel overnight")


def test_plans_ready_ignores_v1_groups_and_reports_failure(room):
    room()
    store.table().update_item(Key={"PK": store.pk(GID), "SK": "META"}, UpdateExpression="REMOVE chatPhase")
    assert ct.plans_ready({"groupId": GID, "planSetId": READY["planSetId"]})["ok"] is False
    store.table().update_item(Key={"PK": store.pk(GID), "SK": "META"}, UpdateExpression="SET chatPhase = :g",
                              ExpressionAttributeValues={":g": "GROUP_CHAT"})
    assert ct.plans_ready({"groupId": GID, "planSetId": None})["failed"] is True
    assert "couldn't find travel plans" in msgs("group")[-1]["text"]


# ------------------------------------------------------------------ the happy path
def test_three_oks_give_exactly_one_finalize(room):
    room()
    ready()
    for mid in TRIO:
        say(mid, "ok works for me")
    say("rohan", "ok")                                                  # an extra OK must not post a second finalize
    fin = [m for m in msgs("group") if m["kind"] == "finalize"]
    assert len(fin) == 1 and fin[0]["data"] == meta()["currentProposal"]
    assert meta()["chatPhase"] == "FINALIZING"
    assert len(msgs("group")) == 2                                      # plan + finalize: no chatter replies


def test_keyword_fallback_reaches_finalizing_with_bedrock_off(room):
    room()                                                              # Model() raises for every mode
    ready()
    for mid, t in zip(TRIO, ("Works for me 👍", "ok fine, train on the 25th is good", "yes ok")):
        say(mid, t)
    assert meta()["chatPhase"] == "FINALIZING"


def test_llm_stance_is_validated(room):
    answers = iter(['{"stance": "MAYBE", "newConstraint": {"members": 1}}', '{"stance": "OK", "reason": "agrees 100%"}'])
    room(model=Model(stance=lambda p: next(answers)))
    ready()
    say("arjun", "chalo")                                               # invalid stance -> keyword rule (chalo -> OK)
    assert store.get(GID, models.sk_stance("arjun"))["stance"] == "OK"
    say("rohan", "hmm")                                                 # model says OK; reason digits stripped
    st = store.get(GID, models.sk_stance("rohan"))
    assert st["stance"] == "OK" and "100" not in st["reason"]


def test_small_talk_gets_no_reply(room):
    room()
    ready()
    before = len(msgs())
    assert say("sana", "haha see you all soon")["stance"] == "UNKNOWN"
    assert len(msgs()) == before and store.get(GID, models.sk_stance("sana")) is None


# ------------------------------------------------------------------ concessions and objections
def test_accepting_the_deal_records_ok_and_reaches_finalizing(room):
    started = room(INFEASIBLE)
    ct.plans_ready({"groupId": GID, "planSetId": INFEASIBLE["planSetId"]})
    out = say("sana", "Yes, that works", channel="private")
    assert out["action"] == "deal_accepted"
    assert meta()["currentProposal"] == {"planSetId": INFEASIBLE["planSetId"], "choice": "offer:0"}
    g = msgs("group")[-1]["text"]                               # everyone asked said yes -> the plan, no names of who changed
    assert g.startswith("Good news") and "Does this work for everyone?" in g and "okay with the change" not in g
    assert store.get(GID, models.sk_stance("sana"))["stance"] == "OK"
    assert msgs("private:sana")[-1]["text"].startswith("Thanks, that really helps!")
    say("arjun", "great")
    say("rohan", "ok")
    assert meta()["chatPhase"] == "FINALIZING" and started == []


def test_loosening_message_without_a_proposal_replans(room):
    p = copy.deepcopy(INFEASIBLE)
    p["offers"] = []
    started = room(p)
    ct.plans_ready({"groupId": GID, "planSetId": p["planSetId"]})
    out = say("sana", "I am good with any means of transport")                # no change cue word, no proposal
    assert out["action"] == "replan" and started == [GID]


def test_not_ok_during_finalizing_reopens_chat_and_suggests_privately(room):
    room()
    ready()
    for mid in TRIO:
        say(mid, "ok")
    store.put(GID, models.sk_finalize("arjun"), {"at": 1, "proposal": meta()["currentProposal"]})
    out = say("rohan", "no, that's too expensive for me")
    assert meta()["chatPhase"] == "GROUP_CHAT" and store.query(GID, "FINALIZE#") == []
    assert "Rohan isn't sure" in msgs("group")[-1]["text"]
    private = msgs("private:rohan")[-1]
    if out["alternative"]:
        assert private["kind"] == "suggestion" and private["data"]["choice"] == out["alternative"]
        assert private["data"]["offerIndex"] is None
        say("rohan", "Yes, suggest it", channel="private")
        assert meta()["currentProposal"]["choice"] == out["alternative"]
    else:
        assert "What would make it work" in private["text"]


def test_better_plan_for_picks_lowest_regret():
    cur = ct.plan_for(READY, "safest")
    alt = ct.better_plan_for(READY, "rohan", "safest")
    if alt:
        assert alt["fair"]["regret"]["rohan"] < cur["fair"]["regret"]["rohan"]
        assert alt["fair"]["regret"]["rohan"] == min(p["fair"]["regret"]["rohan"] for p in READY["plans"])


# ------------------------------------------------------------------ re-planning
def test_new_constraint_updates_member_and_replans(room):
    started = room()
    ready()
    v0 = MEMBERS["rohan"]["version"]
    out = say("rohan", "actually I can't leave before the 26th")
    assert out["action"] == "replan" and started == [GID]
    m = store.get(GID, models.SK.member("rohan"))
    assert m["hard"]["earliestDepart"] == interview._epoch(interview._resolve_day(26, 12, meta())) and m["version"] > v0
    assert set(m) - {"PK", "SK"} <= set(MEMBERS["rohan"]) | {"version"}
    assert meta()["status"] == "PLANNING" and meta()["currentProposal"] is None
    assert msgs("group")[-1]["text"] == "Got it, re-planning with Rohan's new dates…"


def test_agreeing_with_a_mode_word_is_not_a_constraint_change(room):
    started = room()
    ready()
    say("arjun", "flight is good, works for me")
    assert started == [] and store.get(GID, models.sk_stance("arjun"))["stance"] == "OK"


def test_replan_command(room):
    started = room()
    ready()
    assert say("sana", "replan")["action"] == "replan" and started == [GID]


def test_ignores_messages_outside_group_chat(room):
    room(phase="INTERVIEW")
    assert say("rohan", "ok")["ok"] is False


# ------------------------------------------------------------------ latest preferences from the chat (R12)
def _sana(**hard):
    return {"memberId": "sana", "name": "Sana", "origin": "HYD", "budget": 5000,
            "hard": {"modes": ["flight"], "noOvernight": False, "earliestDepart": interview._epoch(interview._resolve_day(27, 12, meta())), **hard}}


def test_chat_changes_are_read_against_latest_preferences(room):
    room()
    r = meta()
    s = _sana()
    d27 = s["hard"]["earliestDepart"]
    p = lambda t, m=s: ct.relative_to_current(t, m, interview.parse_reply(t, None, r, {}))   # noqa: E731
    assert p("actually I can take a train too")["modes"] == ["flight", "train"]          # adds, doesn't replace
    both = _sana(modes=["flight", "train"])
    assert p("actually I dont want to take a train", both)["modes"] == ["flight"]         # removes; no bus sneaks in
    assert p("I can travel a day earlier")["earliestDepart"] == d27 - 86400               # relative to her current date
    assert "earliestDepart" not in p("I can travel on 28th")                             # never tightens her dates
    assert p("I can travel on the 26th")["earliestDepart"] < d27                         # but loosens them


def test_group_no_remembers_that_journey_and_replans(room):
    started = room()
    ready()
    leg = ct.plan_for(READY, "safest")["legs"]["rohan"]
    out = say("rohan", "No")
    assert out["action"] in ("replan_after_no", "not_ok")
    avoid = store.get(GID, models.SK.member("rohan"))["hard"]["avoid"]
    assert avoid == [{"mode": leg["mode"], "date": ct.engine_day(leg["depart"])}]
    if out["action"] == "replan_after_no":
        assert started == [GID] and msgs("group")[-1]["text"].startswith("Noted: Rohan would rather not take the")


def test_ok_with_a_date_is_agreement_not_a_change(room):
    started = room()
    ready()
    say("rohan", "ok fine, train on the 25th is good")
    assert started == [] and store.get(GID, models.sk_stance("rohan"))["stance"] == "OK"


def test_mediator_lists_each_distinct_plan_once():
    import mediate
    same = {"arrivalSpreadHours": 8.5, "totalCostInr": 1640, "everyoneOnTimePct": 68, "worstOff": "Sana"}
    one = mediate.template({"plans": [{"label": l, **same} for l in ("tightest", "cheapest", "safest", "fairest")],
                            "blocked": [], "offers": []})
    assert one.startswith("One plan gets everyone to Goa") and one.count("8.5 h") == 1
    other = {**same, "arrivalSpreadHours": 4.0, "totalCostInr": 2400}
    two = mediate.template({"plans": [{"label": "tightest", **other}, {"label": "cheapest", **same},
                                      {"label": "safest", **same}], "blocked": [], "offers": []})
    assert two.startswith("2 ways") and "Cheapest / Safest" in two


def test_day_ladder_proposes_best_day_and_moves_to_next_on_no(room):
    ps = copy.deepcopy(READY)
    first, second = copy.deepcopy(ps["plans"][0]), copy.deepcopy(ps["plans"][0])
    for leg in second["legs"].values():                                        # the next day: every journey a day later
        leg["depart"] += 86400
        leg["arrive"] += 86400
    ps["dayPlans"] = [{"date": "2026-12-25", "score": 0.8, "onTimePct": 76, "tourism": 1.0, "plan": first},
                      {"date": "2026-12-26", "score": 0.7, "onTimePct": 74, "tourism": 0.7, "plan": second}]
    room(ps)
    out = ct.plans_ready({"groupId": GID, "planSetId": ps["planSetId"]})
    assert out["proposal"]["choice"] == "day:0"
    g = msgs("group")[-1]["text"]
    assert "Best days to arrive" in g
    assert "1) Fri 25 Dec (76% on time)" in g
    assert "How about arriving Fri 25 Dec?" in g
    say("arjun", "ok")
    out = say("rohan", "No")
    assert out["action"] == "next_day" and meta()["currentProposal"]["choice"] == "day:1"
    assert msgs("group")[-1]["text"].startswith("That day doesn't work for Rohan, so let's try the next best day.")
    assert store.query(GID, "STANCE#") == []                                     # everyone is asked again
    for mid in TRIO:
        say(mid, "ok works for me")
    assert meta()["chatPhase"] == "FINALIZING"


def test_yes_to_a_change_is_saved_as_the_latest_preference(room):
    ps = _deals()
    ps["offers"][0].update(concession="modes+flight", concessions=[{"member": "sana", "concession": "modes+flight"}])
    ps["offers"][0]["plan"]["legs"]["sana"]["mode"] = "flight"
    room(ps)
    assert "flight" not in MEMBERS["sana"]["hard"]["modes"]
    ct.plans_ready({"groupId": GID, "planSetId": ps["planSetId"]})
    assert say("sana", "Yes, that works", channel="private")["action"] == "deal_accepted"
    m = store.get(GID, models.SK.member("sana"))
    assert m["hard"]["modes"] == [x for x in models.MODES if x in set(MEMBERS["sana"]["hard"]["modes"]) | {"flight"}]


def test_accepted_values_are_concrete():
    member = {"budget": 1600, "hard": {"modes": ["train"], "noOvernight": True, "earliestDepart": 2_000_000}}
    leg = {"mode": "bus", "depart": 1_900_000, "arrive": 1_950_000, "price": 1800}
    v = ct.accepted_values(member, ["modes+bus", "noOvernight", "dates-1d", "budget+15%"], leg)
    assert v == {"modes": ["train", "bus"], "noOvernight": False, "earliestDepart": 1_900_000, "budget": 1800}


def test_chip_in_no_is_remembered_for_later_deals(room):
    ps = _deals()
    room(ps)
    ct.plans_ready({"groupId": GID, "planSetId": ps["planSetId"]})
    assert say("rohan", "No, I'd rather not", channel="private")["action"] == "chip_in_declined"
    before = len(msgs("private:rohan"))
    ct.propose_deal(GID, store.get(GID, models.SK.planset(ps["planSetId"])), ps["planSetId"], 0, ct._names(GID))
    assert [m for m in msgs("private:rohan")[before:] if (m.get("data") or {}).get("chipInInr")] == []   # not asked again
    assert any((m.get("data") or {}).get("chipInInr") for m in msgs("private:arjun"))                  # others still are
