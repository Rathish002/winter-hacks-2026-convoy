"""Contracts v2 (CONTRACTS.md §8): the room and chat fixtures must match converge_common.models exactly.
Both teams build against these fixtures (Vimal's mocks, Rathish's agent tests), so a drift here breaks both."""
import json
import re

import pytest

from conftest import FIXTURES
from converge_common import models

MSG_ID = re.compile(r"^\d{13}-[0-9a-f]{4}$")


@pytest.fixture(scope="module")
def room():
    return json.loads((FIXTURES / "room.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def messages():
    return json.loads((FIXTURES / "messages.json").read_text(encoding="utf-8"))


def _keys_match(obj, typed_dict):
    keys = set(obj)
    assert typed_dict.__required_keys__ <= keys, f"missing {typed_dict.__required_keys__ - keys}"
    assert keys <= set(typed_dict.__annotations__), f"unknown {keys - set(typed_dict.__annotations__)}"


def test_room_view(room):
    assert set(room) == {"group", "roomCode", "tripStartEpoch", "tripEndEpoch", "budgetPerPerson",
                         "chatPhase", "currentProposal", "members", "me"}
    assert models.is_room_code(room["roomCode"]) and room["roomCode"] == room["roomCode"].upper()
    assert room["chatPhase"] in models.CHAT_PHASES
    days = (room["tripEndEpoch"] - room["tripStartEpoch"]) / 86400
    assert 1 <= days <= models.TRIP_DAYS_MAX
    g = room["group"]
    assert g["arriveFromEpoch"] == room["tripStartEpoch"] and g["arriveToEpoch"] == room["tripEndEpoch"]
    assert g["destination"] == "GOA" and g["quorum"] == 0
    _keys_match(room["currentProposal"], models.CurrentProposal)
    assert room["currentProposal"]["planSetId"] == g["currentPlanSet"]
    ids = [m["memberId"] for m in room["members"]]
    assert room["me"] in ids and len(ids) == len(set(ids)) <= models.MAX_MEMBERS
    for m in room["members"]:
        assert set(m) == {"memberId", "name", "origin", "status", "version", "finalized"}
        assert m["origin"] in models.CITY_CODES and isinstance(m["finalized"], bool)


def test_messages_shape_and_order(messages, room):
    assert messages["chatPhase"] in models.CHAT_PHASES
    members = {m["memberId"] for m in room["members"]}
    msgs = messages["messages"]
    assert [m["msgId"] for m in msgs] == sorted(m["msgId"] for m in msgs), "oldest first, msgId sorts by time"
    for m in msgs:
        _keys_match(m, models.ChatMessage)
        assert MSG_ID.match(m["msgId"]) and int(m["msgId"][:13]) // 1000 == m["ts"]
        assert m["kind"] in models.MESSAGE_KINDS
        assert 0 < len(m["text"]) <= models.CHAT_TEXT_MAX
        assert m["author"] == models.AGENT_AUTHOR or m["author"] in members
        if m["channel"] != "group":
            owner = m["channel"].removeprefix("private:")
            assert m["channel"] == models.private_channel(owner) and owner in members
            assert m["author"] in (models.AGENT_AUTHOR, owner), "only the owner and the agent write a private channel"


def test_kind_rules(messages):
    for m in messages["messages"]:
        kind, data, private = m["kind"], m["data"], m["channel"] != "group"
        if m["author"] != models.AGENT_AUTHOR:
            assert kind == "text" and data is None, "users only send text"
        if kind == "question":
            assert data["slot"] in models.MANDATORY_SLOTS + models.OPTIONAL_SLOTS
        elif kind == "suggestion":
            assert private, "suggestions are private"
            assert data["concession"] is None or data["concession"] in models.RELAXATIONS
        elif kind == "finalize":
            assert not private, "FINALIZE goes to the group"
            _keys_match(data, models.CurrentProposal)
        elif kind == "summary" and private:
            member = data["member"]
            assert member["origin"] in models.CITY_CODES and set(member["hard"]["modes"]) <= set(models.MODES)
            assert sum(member["soft"]["weights"].values()) == 100
        elif kind == "summary":
            for e in data["members"]:
                assert {"memberId", "name", "origin", "modes", "budget", "noOvernight"} <= set(e)
        elif kind in ("text", "welcome", "system"):
            assert data is None


def test_key_helpers():
    assert models.new_msg_id(1797683400123, "a1f3") == "1797683400123-a1f3"
    assert models.new_msg_id(5, "0000") == "0000000000005-0000"
    assert models.pk_room_code("k7m2qx") == "ROOMCODE#K7M2QX"
    assert models.sk_msg("x") == "MSG#x" and models.sk_stance("rohan") == "STANCE#rohan"
    assert not models.is_room_code("K7M2Q0") and not models.is_room_code("K7M2Q")
    assert set(models.CHAT_PHASE_TRANSITIONS) == set(models.CHAT_PHASES)
