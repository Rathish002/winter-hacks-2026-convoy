"""Tests for v2 rooms API (create, join, idempotency, permissions, room codes)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

import app
import groups
import rooms
from converge_common import models, store

IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture(autouse=True)
def rooms_env(monkeypatch):
    monkeypatch.setenv("AGENT_FUNCTION_NAME", "converge-agent")
    monkeypatch.setenv("USER_POOL_ID", "ap-south-1_testpool")


def _future_dates(days_ahead: int = 3, span_days: int = 3) -> tuple[str, str]:
    start = (datetime.now(IST) + timedelta(days=days_ahead)).date()
    end = start + timedelta(days=span_days)
    return start.isoformat(), end.isoformat()


def _ev(method: str, resource: str, *, sub: str = "sub-1", name: str = "Rathish", email: str = "rathish@example.com", body=None, path_params=None):
    return {
        "httpMethod": method,
        "resource": resource,
        "pathParameters": path_params or {},
        "headers": {},
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {
            "domainName": "api.example.com",
            "stage": "test",
            "authorizer": {
                "claims": {
                    "sub": sub,
                    "name": name,
                    "email": email,
                }
            },
        },
    }


def test_create_room_and_join_flow(ddb_table):
    start_str, end_str = _future_dates()
    lam_mock = MagicMock()
    sns_mock = MagicMock()

    with patch.object(rooms, "lam", lam_mock), patch.object(groups, "sns", sns_mock):
        r_create = app.handler(
            _ev(
                "POST",
                "/rooms",
                sub="sub-rathish",
                name="Rathish",
                email="rathish@example.com",
                body={
                    "name": "NYE in Goa",
                    "destination": "GOA",
                    "tripStart": start_str,
                    "tripEnd": end_str,
                    "budgetPerPerson": 5000,
                },
            ),
            None,
        )
        assert r_create["statusCode"] == 201
        created = json.loads(r_create["body"])
        gid = created["groupId"]
        code = created["roomCode"]
        assert models.is_room_code(code)
        lam_mock.invoke.assert_called_once()
        assert json.loads(lam_mock.invoke.call_args.kwargs["Payload"]) == {
            "mode": "interview",
            "groupId": gid,
            "memberId": "rathish",
        }

        # Second user joins with code (case-insensitive)
        r_join = app.handler(
            _ev(
                "POST",
                "/rooms/join",
                sub="sub-rohan",
                name="Rohan",
                email="rohan@example.com",
                body={"roomCode": code.lower()},
            ),
            None,
        )
        assert r_join["statusCode"] == 200
        joined = json.loads(r_join["body"])
        assert joined == {"groupId": gid, "memberId": "rohan"}
        assert lam_mock.invoke.call_count == 2

        # Joining twice with same sub is idempotent and does not re-trigger interview
        r_join_again = app.handler(
            _ev(
                "POST",
                "/rooms/join",
                sub="sub-rohan",
                name="Rohan",
                email="rohan@example.com",
                body={"roomCode": code},
            ),
            None,
        )
        assert r_join_again["statusCode"] == 200
        assert json.loads(r_join_again["body"]) == {"groupId": gid, "memberId": "rohan"}
        assert lam_mock.invoke.call_count == 2

        # Duplicate display name gets -2 suffix
        r_join_dup = app.handler(
            _ev(
                "POST",
                "/rooms/join",
                sub="sub-rohan-2",
                name="Rohan",
                email="rohan2@example.com",
                body={"roomCode": code},
            ),
            None,
        )
        assert r_join_dup["statusCode"] == 200
        assert json.loads(r_join_dup["body"])["memberId"] == "rohan-2"

    # GET /me/rooms lists the room for Rohan
    r_me = app.handler(_ev("GET", "/me/rooms", sub="sub-rohan", name="Rohan", email="rohan@example.com"), None)
    assert r_me["statusCode"] == 200
    my_rooms = json.loads(r_me["body"])["rooms"]
    assert len(my_rooms) == 1
    assert my_rooms[0]["groupId"] == gid
    assert my_rooms[0]["roomCode"] == code
    assert my_rooms[0]["memberId"] == "rohan"

    # GET /rooms/{id} succeeds for member and returns RoomView
    r_room = app.handler(
        _ev("GET", "/rooms/{groupId}", sub="sub-rohan", name="Rohan", email="rohan@example.com", path_params={"groupId": gid}),
        None,
    )
    assert r_room["statusCode"] == 200
    rv = json.loads(r_room["body"])
    assert rv["roomCode"] == code
    assert rv["me"] == "rohan"
    assert rv["chatPhase"] == "INTERVIEW"
    assert len(rv["members"]) == 3
    assert all(isinstance(m["finalized"], bool) for m in rv["members"])


def test_room_errors_404_409_403_and_collision_retry(ddb_table):
    start_str, end_str = _future_dates()

    # Unknown room code -> 404
    r_404 = app.handler(
        _ev("POST", "/rooms/join", sub="sub-1", body={"roomCode": "ZZZZZZ"}),
        None,
    )
    assert r_404["statusCode"] == 404

    with patch.object(rooms, "lam", MagicMock()), patch.object(groups, "sns", MagicMock()):
        r_create = app.handler(
            _ev(
                "POST",
                "/rooms",
                sub="sub-owner",
                name="Arjun",
                email="arjun@example.com",
                body={
                    "name": "Goa",
                    "tripStart": start_str,
                    "tripEnd": end_str,
                    "budgetPerPerson": 6000,
                },
            ),
            None,
        )
        assert r_create["statusCode"] == 201
        created = json.loads(r_create["body"])
        gid = created["groupId"]
        code = created["roomCode"]

    # Non-member -> 403 on GET /rooms/{id}
    r_403 = app.handler(
        _ev("GET", "/rooms/{groupId}", sub="sub-outsider", path_params={"groupId": gid}),
        None,
    )
    assert r_403["statusCode"] == 403

    # Move chatPhase past INTERVIEW -> new user gets 409
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.META},
        UpdateExpression="SET chatPhase = :p",
        ExpressionAttributeValues={":p": "GROUP_CHAT"},
    )
    r_409 = app.handler(
        _ev("POST", "/rooms/join", sub="sub-late", name="Late", email="late@example.com", body={"roomCode": code}),
        None,
    )
    assert r_409["statusCode"] == 409

    # Room code collision retries and succeeds
    with patch.object(rooms.secrets, "choice", side_effect=list(code + "ABCDEF")), patch.object(rooms, "lam", MagicMock()), patch.object(groups, "sns", MagicMock()):
        r_retry = app.handler(
            _ev(
                "POST",
                "/rooms",
                sub="sub-owner-2",
                name="Meera",
                email="meera@example.com",
                body={
                    "name": "Goa 2",
                    "tripStart": start_str,
                    "tripEnd": end_str,
                    "budgetPerPerson": 4000,
                },
            ),
            None,
        )
        assert r_retry["statusCode"] == 201
        assert json.loads(r_retry["body"])["roomCode"] == "ABCDEF"
