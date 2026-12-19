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
    def setup(planset=READY, phase="GROUP_CHAT", model=None):
        store.put(GID, models.SK.META, {"groupId": GID, "name": "NYE in Goa", "chatPhase": phase, "status": "PLANS_READY",
                                        "currentPlanSet": planset["planSetId"], "currentProposal": None, "roomCode": "K7M2QX",
                                        "tripStartEpoch": 1797877800, "tripEndEpoch": 1798137000,
                                        "arriveFromEpoch": 1797877800, "arriveToEpoch": 1798137000, "budgetPerPerson": 5000})
        for m in MEMBERS.values():
            store.put(GID, models.SK.member(m["memberId"]), m)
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
    room()
    out = ready()
    assert out["proposal"] == {"planSetId": READY["planSetId"], "choice": "safest"}
    assert meta()["currentProposal"] == out["proposal"]
    [g] = msgs("group")
    assert g["kind"] == "text" and "I suggest the safest plan" in g["text"] and "Does this work for everyone?" in g["text"]
    assert g["text"].startswith(READY["explanation"][:30])
    assert all(n in g["text"] for n in ("Arjun", "Rohan", "Sana"))
    assert not [m for m in msgs() if m["channel"] != "group"]


def test_infeasible_sends_private_suggestion_only_to_offer_member(room):
    room(INFEASIBLE)
    out = ct.plans_ready({"groupId": GID, "planSetId": INFEASIBLE["planSetId"]})
    assert out["suggestions"] == 1 and meta()["currentProposal"] is None
    [s] = msgs("private:sana")
    assert s["kind"] == "suggestion" and s["data"]["offerIndex"] == 0 and s["data"]["choice"] == "offer:0"
    assert s["data"]["concession"] == "noOvernight" and "travel overnight" in s["text"]
    assert msgs("private:rohan") == [] and msgs("private:arjun") == []
    [g] = msgs("group")
    assert "Sana" not in g["text"] and "privately" in g["text"]                    # no blame in the group
    assert all(m["text"] != s["text"] for m in msgs("group"))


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
def test_accepting_the_offer_changes_the_proposal_and_clears_stances(room):
    started = room(INFEASIBLE)
    ct.plans_ready({"groupId": GID, "planSetId": INFEASIBLE["planSetId"]})
    say("arjun", "ok")                                                  # no proposal yet: nothing recorded
    out = say("sana", "Yes, that works", channel="private")
    assert out["action"] == "adopted"
    assert meta()["currentProposal"] == {"planSetId": INFEASIBLE["planSetId"], "choice": "offer:0"}
    g = msgs("group")[-1]
    assert "Sana agreed to travel overnight" in g["text"] and "The plan:" in g["text"]
    assert store.get(GID, models.sk_stance("sana"))["stance"] == "OK"
    assert msgs("private:sana")[-1]["text"] == "Thanks! I've told the group."
    say("arjun", "great")
    say("rohan", "ok")
    assert meta()["chatPhase"] == "FINALIZING" and started == []


def test_declining_the_offer_is_acknowledged_privately(room):
    room(INFEASIBLE)
    ct.plans_ready({"groupId": GID, "planSetId": INFEASIBLE["planSetId"]})
    assert say("sana", "No, I'd rather not", channel="private")["action"] == "declined"
    assert "No problem" in msgs("private:sana")[-1]["text"] and meta()["currentProposal"] is None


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
