"""R6 interview agent: private chat -> Member, then INTERVIEW -> GROUP_CHAT exactly once (CONTRACTS.md §8).
The model is faked (llm.ask monkeypatched); DynamoDB is moto. No Bedrock, no Step Functions (start_planning faked)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import interview
import llm
from converge_common import models, store

HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / "interview_cases.json").read_text(encoding="utf-8"))["cases"]
IST = timezone(timedelta(hours=5, minutes=30))
GID = "c2d3e4f5"
TRIP_START, TRIP_END = 1798050600, 1798309800          # Thu 24 Dec / Sun 27 Dec 2026, 00:00 IST
MEMBER_KEYS = {"memberId", "name", "email", "origin", "budget", "hard", "soft", "relaxable", "status", "version", "userSub"}
ROOM = {"groupId": GID, "name": "NYE in Goa", "destination": "GOA", "roomCode": "K7M2QX", "tripStartEpoch": TRIP_START,
        "tripEndEpoch": TRIP_END, "arriveFromEpoch": TRIP_START, "arriveToEpoch": TRIP_END, "meetupTargetEpoch": TRIP_END,
        "budgetPerPerson": 5000, "chatPhase": "INTERVIEW", "currentProposal": None, "status": "COLLECTING", "quorum": 0,
        "organiserName": "Rathish", "organiserSub": "sub-rathish", "createdAt": 1797683000}


def ist(day):
    return int(datetime(2026, 12, day, tzinfo=IST).timestamp())


@pytest.fixture
def room(ddb_table, monkeypatch):
    store.put(GID, models.SK.META, ROOM)
    for mid, name in (("rathish", "Rathish"), ("rohan", "Rohan"), ("sana", "Sana")):
        store.put(GID, models.SK.member(mid), {"memberId": mid, "name": name, "status": "INTERVIEWING",
                                               "userSub": f"sub-{mid}", "version": 1797683000})
    started = []
    monkeypatch.setattr(interview, "start_planning", lambda gid: started.append(gid) or f"{gid}-1")
    monkeypatch.setattr(interview, "cheapest_price", lambda origin, modes: None)
    return started


@pytest.fixture
def no_llm(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bedrock down")
    monkeypatch.setattr(llm, "ask", boom)


def say(mid, text):
    ms = interview._next_ms()
    msg = {"msgId": models.new_msg_id(ms, "beef"), "ts": ms // 1000, "channel": models.private_channel(mid),
           "author": mid, "kind": "text", "text": text, "data": None}
    store.put(GID, models.sk_msg(msg["msgId"]), msg)
    return interview.interview({"mode": "interview", "groupId": GID, "memberId": mid})


def start(mid):
    return interview.interview({"mode": "interview", "groupId": GID, "memberId": mid})


def chat(mid):
    return interview.private_history(GID, mid)


def last_agent(mid):
    return [m for m in chat(mid) if m["author"] == "agent"][-1]


def run_rohan():
    """Free text first (R11): one opening statement, then only the missing essentials (budget, dates) are asked."""
    start("rohan")
    for text in ("From Delhi, only trains, budget is tight. If things go badly I can fly or stretch the budget a bit.",
                 "3000 max", "I have work on the 24th, so I can leave on the 25th"):
        say("rohan", text)


# ------------------------------------------------------------------ welcome
def test_welcome_is_an_open_prompt(room, no_llm):
    assert start("rohan") == {"ok": True, "posted": 1}
    [welcome] = chat("rohan")
    assert welcome["kind"] == "welcome" and "in your own words" in welcome["text"]
    for part in ("Rohan", "Rathish created 'NYE in Goa'", "Thu 24 Dec", "Sun 27 Dec", "₹5,000"):
        assert part in welcome["text"]
    assert start("rohan")["reason"] == "nothing new"                 # repeated event: nothing posted twice
    assert len(chat("rohan")) == 1


def test_first_message_with_everything_goes_straight_to_summary(room, no_llm):
    start("sana")
    say("sana", "I wish to travel on the 26th morning by train from Hyderabad, up to ₹3,000")
    st = store.get(GID, models.sk_interview("sana"))
    assert st["slots"]["origin"] == "HYD" and st["slots"]["modes"] == ["train"] and st["slots"]["budget"] == 3000
    assert st["slots"]["earliestDepart"] == ist(26) + 5 * 3600                    # "morning" = from 05:00 IST
    assert "noOvernight" not in st["slots"]                                       # not asked: comes up in the group chat
    s = last_agent("sana")
    assert s["kind"] == "summary" and "overnight" not in s["text"]
    assert sum(1 for m in chat("sana") if m["kind"] == "question") == 0


def test_only_missing_essentials_are_asked(room, no_llm):
    start("sana")
    say("sana", "train from Hyderabad on the 26th")
    q = last_agent("sana")
    assert q["kind"] == "question" and q["data"]["slot"] == "budget"
    say("sana", "3000")
    assert last_agent("sana")["kind"] == "summary"                                 # no modes / overnight / relaxable questions
    say("sana", "Looks right")
    m = store.get(GID, models.SK.member("sana"))
    assert m["hard"]["modes"] == ["train"] and m["hard"]["noOvernight"] is False and m["budget"] == 3000


def test_modes_default_to_any_when_not_mentioned(room, no_llm):
    start("sana")
    say("sana", "From Hyderabad, any day, 4000")
    assert last_agent("sana")["kind"] == "summary"
    assert store.get(GID, models.sk_interview("sana"))["slots"]["modes"] == list(models.MODES)


def test_organiser_gets_own_welcome_with_code(room, no_llm):
    start("rathish")
    assert "Your room 'NYE in Goa' is ready (code K7M2QX)" in chat("rathish")[0]["text"]


# ------------------------------------------------------------------ the Rohan example, no LLM at all
def test_rohan_fallback_interview_reaches_summary_and_member(room, no_llm):
    run_rohan()
    st = store.get(GID, models.sk_interview("rohan"))
    assert st["slots"]["modes"] == ["train"]
    assert st["slots"]["earliestDepart"] == ist(25)
    assert set(st["slots"]["relaxable"]) == {"modes+flight", "budget+15%"}          # relaxable settled by the modes reply
    assert st["missing"] == [] and st["done"] is False
    summary = last_agent("rohan")
    assert summary["kind"] == "summary" and summary["data"]["choices"] == ["Looks right", "Change something"]
    assert "train only" in summary["text"] and "Fri 25 Dec" in summary["text"] and "₹3,000" in summary["text"]
    assert "overnight" not in summary["text"]
    assert summary["data"]["member"]["hard"]["earliestDepart"] == ist(25)

    say("rohan", "Looks right")
    m = store.get(GID, models.SK.member("rohan"))
    assert set(m) - {"PK", "SK"} <= MEMBER_KEYS                      # no field outside the contract
    assert m["status"] == "SUBMITTED" and m["origin"] == "DEL" and m["budget"] == 3000
    assert m["hard"] == {"modes": ["train"], "noOvernight": False, "earliestDepart": ist(25)}
    assert sum(m["soft"]["weights"].values()) == 100 and m["soft"]["weights"]["cost"] == 60
    assert "Waiting for Rathish, Sana" in last_agent("rohan")["text"]
    st = store.get(GID, models.sk_interview("rohan"))
    assert set(st) - {"PK", "SK"} == {"slots", "missing", "done", "turns", "lastAnsweredMsgId"} and st["done"]


def test_unknown_city_is_asked_again(room, no_llm):
    start("sana")
    say("sana", "Pune, by train")
    assert last_agent("sana")["data"]["slot"] == "origin"
    say("sana", "Pune")
    q = last_agent("sana")
    assert q["data"]["slot"] == "origin" and q["text"].startswith("Sorry, I didn't catch that.")
    assert "Hyderabad" in q["text"]
    say("sana", "Hyderabad")
    assert last_agent("sana")["data"]["slot"] == "budget"


def test_change_something_then_new_summary(room, no_llm):
    run_rohan()
    say("rohan", "Change something")
    assert "what should I change" in last_agent("rohan")["text"]
    say("rohan", "budget 3500")
    s = last_agent("rohan")
    assert s["kind"] == "summary" and "₹3,500" in s["text"]


# ------------------------------------------------------------------ LLM path
def test_llm_values_are_validated_and_merged(room, monkeypatch):
    answers = iter(['{"origin": "Delhi"}',
                    '{"modes": ["train", "rocket"], "earliestDepartDate": "2026-12-25", "members": ["x"], "budget": 999999}'])
    monkeypatch.setattr(llm, "ask", lambda *a: next(answers))
    start("rohan")
    say("rohan", "dilli se")
    say("rohan", "train only, and I have work on the 24th")
    st = store.get(GID, models.sk_interview("rohan"))
    assert st["slots"]["origin"] == "DEL" and st["slots"]["modes"] == ["train"]
    assert st["slots"]["earliestDepart"] == ist(25) and "budget" not in st["slots"]      # 999999 out of range


def test_llm_dates_are_clamped_to_trip_window():
    out = interview.validate_slots({"earliestDepartDate": "2027-03-01", "latestArriveDate": "2026-01-01"}, ROOM, {})
    assert out["earliestDepart"] == TRIP_END
    assert out["latestArrive"] == TRIP_START + 86400 - 60
    assert out["_answered"] == {"availability"}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_interview_eval_cases(case):
    def norm(values):
        out = {}
        for k, v in values.items():
            if k in ("earliestDepart", "latestArrive"):
                v = datetime.fromtimestamp(v, IST).date().isoformat()
            out[k] = v
        return out
    slots = {"modes": ["train"]} if case["askedSlot"] == "relaxable" else {}
    smart = norm(interview.validate_slots(json.loads(case["modelOutput"]), ROOM, slots))
    for k, v in case["expect"].items():
        assert smart.get(k) == v, ("llm", k)
    assert set(smart) - {"_answered"} <= {"origin", "modes", "budget", "earliestDepart", "latestArrive", "noOvernight",
                                          "relaxable", "weights"}
    if case["parserToo"]:
        det = norm(interview.parse_reply(case["text"], case["askedSlot"], ROOM, slots))
        for k, v in case["expect"].items():
            got = det.get(k)
            assert (sorted(got) == sorted(v)) if isinstance(v, list) else got == v, ("parser", k, got)


# ------------------------------------------------------------------ group transition
def finish(mid, origin, modes):
    start(mid)
    for t in (f"From {origin}, {modes}", "that's fine", "Any day works", "Looks right"):
        say(mid, t)


def test_last_member_opens_group_chat_exactly_once(room, no_llm):
    finish("rathish", "Chennai", "flight or train")
    assert room == [] and store.get(GID, models.SK.META)["chatPhase"] == "INTERVIEW"
    finish("sana", "Hyderabad", "train or bus")
    run_rohan()
    say("rohan", "Looks right")
    meta = store.get(GID, models.SK.META)
    assert meta["chatPhase"] == "GROUP_CHAT" and meta["status"] == "PLANNING"
    assert room == [GID]                                                   # planning started once
    group = [m for m in store.query(GID, "MSG#") if m["channel"] == "group"]
    kinds = [m["kind"] for m in sorted(group, key=lambda m: m["msgId"])]
    assert kinds == ["system", "summary", "system"]
    summary = next(m for m in group if m["kind"] == "summary")
    assert {e["memberId"] for e in summary["data"]["members"]} == {"rathish", "rohan", "sana"}
    rohan = next(e for e in summary["data"]["members"] if e["memberId"] == "rohan")
    assert rohan["earliestDepart"] == ist(25) and rohan["modes"] == ["train"]
    assert "group chat" in last_agent("rohan")["text"]
    assert interview.maybe_open_group_chat(GID, meta) is False             # a second caller loses the conditional write
    assert room == [GID]
    assert interview.interview({"groupId": GID, "memberId": "rohan"})["reason"] == "not interviewing"


def test_planning_start_failure_marks_group(room, no_llm, monkeypatch):
    def fail(gid):
        raise RuntimeError("no sfn")
    monkeypatch.setattr(interview, "start_planning", fail)
    finish("rathish", "Chennai", "flight")
    finish("sana", "Hyderabad", "bus")
    finish("rohan", "Delhi", "train")
    meta = store.get(GID, models.SK.META)
    assert meta["chatPhase"] == "GROUP_CHAT" and meta["status"] == "PLANNING_FAILED"


# ------------------------------------------------------------------ dialogue policy
def test_budget_follow_up_once_when_nothing_fits(room, no_llm, monkeypatch):
    monkeypatch.setattr(interview, "cheapest_price", lambda origin, modes: 2750)
    start("rohan")
    for t in ("Delhi, train", "2000"):
        say("rohan", t)
    q = last_agent("rohan")
    assert q["data"]["slot"] == "budget" and "₹2,750" in q["text"] and "(mock)" in q["text"]
    say("rohan", "Keep ₹2,000")
    q = last_agent("rohan")
    assert q["data"]["slot"] == "availability"                              # no loop
    assert store.get(GID, models.sk_interview("rohan"))["slots"]["budget"] == 2000


def test_turn_cap_fills_defaults(room, no_llm):
    start("sana")
    say("sana", "Hyderabad")
    for _ in range(interview.MAX_TURNS):
        say("sana", "hmm not sure")
    st = store.get(GID, models.sk_interview("sana"))
    assert st["missing"] == [] and st["slots"]["modes"] == list(models.MODES) and st["slots"]["budget"] == 5000
    assert last_agent("sana")["kind"] == "summary"


def test_parallel_duplicate_answer_posts_once(room, no_llm):
    start("rohan")
    ms = interview._next_ms()
    store.put(GID, models.sk_msg(models.new_msg_id(ms, "cafe")),
              {"msgId": models.new_msg_id(ms, "cafe"), "ts": ms // 1000, "channel": "private:rohan", "author": "rohan",
               "kind": "text", "text": "Delhi", "data": None})
    stale = store.get(GID, models.sk_interview("rohan"))
    interview.interview({"groupId": GID, "memberId": "rohan"})
    # a second run that read the state before the first one saved loses the conditional write
    assert interview.save_state(GID, "rohan", {**stale, "turns": 1}, int(stale["turns"])) is False
    assert sum(1 for m in chat("rohan") if m["author"] == "agent") == 2        # welcome + one follow-up


def test_agent_messages_follow_contract(room, no_llm):
    run_rohan()
    for m in chat("rohan"):
        assert set(m) - {"PK", "SK", "ttl"} == {"msgId", "ts", "channel", "author", "kind", "text", "data"}
        assert m["kind"] in models.MESSAGE_KINDS and len(m["text"]) <= models.CHAT_TEXT_MAX
        if m["kind"] == "question":
            assert m["data"]["slot"] in models.MANDATORY_SLOTS + models.OPTIONAL_SLOTS
    ids = [m["msgId"] for m in chat("rohan")]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)


def test_fmt_inr_indian_grouping():
    assert interview.fmt_inr(5000) == "₹5,000" and interview.fmt_inr(120000) == "₹1,20,000" and interview.fmt_inr(950) == "₹950"


def test_finishing_the_interview_posts_a_private_route_card(room, no_llm, monkeypatch):
    dep = TRIP_START + 6 * 3600
    flight = {"optionId": "MAA-flight-x-0", "origin": "MAA", "destination": "GOA", "mode": "flight", "depart": dep,
              "arrive": dep + 5700, "duration": 5700, "price": 4600, "overnight": False, "seatsLeft": 9,
              "risk": {"mu": 2.0, "sigma": 0.8, "pCancel": 0.01}}
    monkeypatch.setattr(store, "load_options", lambda: [flight])
    finish("rathish", "Chennai", "flight or train")
    texts = [m["text"] for m in sorted(store.query(GID, "MSG#"), key=lambda m: m["msgId"])
             if m["channel"] == models.private_channel("rathish") and m["author"] == "agent"]
    card = next(t for t in texts if t.startswith("Here's what runs from Chennai to Goa"))
    assert "₹4,600" in card and "No buses from Chennai." in card
    assert texts.index(card) == len(texts) - 2 and texts[-1].startswith("Thanks, you're all set!")
