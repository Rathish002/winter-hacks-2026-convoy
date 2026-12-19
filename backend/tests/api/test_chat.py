"""Tests for V7 room chat messages, private channel isolation, and finalize locking."""
from __future__ import annotations

import base64
import io
import json
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import boto3
import pytest
from converge_common import models, store
from moto import mock_aws

import app
import chat
import groups
import rooms
import voting


def _auth_ev(
    method: str,
    resource: str,
    *,
    sub: str,
    name: str,
    email: str,
    path_params: dict | None = None,
    query_params: dict | None = None,
    body: dict | None = None,
) -> dict:
    return {
        "httpMethod": method,
        "resource": resource,
        "pathParameters": path_params or {},
        "queryStringParameters": query_params or {},
        "headers": {},
        "requestContext": {
            "domainName": "api.example.com",
            "stage": "vimal",
            "authorizer": {
                "claims": {
                    "sub": sub,
                    "name": name,
                    "email": email,
                }
            },
        },
        "body": json.dumps(body) if body is not None else None,
    }


def _fake_jwt(sub: str) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{hdr}.{payload}.sig"


@pytest.fixture
def ddb_table():
    with mock_aws():
        os.environ["AWS_DEFAULT_REGION"] = "ap-south-1"
        os.environ["TABLE_NAME"] = "converge-chat-test"
        os.environ["ALERTS_TOPIC_ARN"] = "arn:aws:sns:ap-south-1:123456789012:alerts"
        os.environ["AGENT_FUNCTION_NAME"] = "converge-agent"
        os.environ["PREPARE_TRAVEL_FUNCTION_NAME"] = "converge-prepare"
        os.environ["MONITOR_SM_ARN"] = "arn:aws:states:ap-south-1:123456789012:stateMachine:Monitor"
        os.environ["SCHEDULER_ROLE_ARN"] = "arn:aws:iam::123456789012:role/SchedRole"
        os.environ["SCHEDULE_GROUP"] = "converge-schedules"
        ddb = boto3.resource("dynamodb", region_name="ap-south-1")
        ddb.create_table(
            TableName="converge-chat-test",
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        store._table = None
        yield ddb.Table("converge-chat-test")
        store._table = None


def _setup_two_member_room(ddb_table):
    ist = timezone(timedelta(hours=5, minutes=30))
    today = datetime.now(ist).date()
    trip_start = (today + timedelta(days=2)).isoformat()
    trip_end = (today + timedelta(days=5)).isoformat()

    with patch.object(groups, "sns", MagicMock()), patch.object(rooms, "lam", MagicMock()):
        res = app.handler(
            _auth_ev(
                "POST",
                "/rooms",
                sub="sub-a",
                name="Alice",
                email="alice@example.com",
                body={
                    "name": "Goa Crew",
                    "tripStart": trip_start,
                    "tripEnd": trip_end,
                    "budgetPerPerson": 5000,
                },
            ),
            None,
        )
        assert res["statusCode"] == 201
        created = json.loads(res["body"])
        gid = created["groupId"]
        code = created["roomCode"]

        res_b = app.handler(
            _auth_ev(
                "POST",
                "/rooms/join",
                sub="sub-b",
                name="Bob",
                email="bob@example.com",
                body={"roomCode": code},
            ),
            None,
        )
        assert res_b["statusCode"] == 200

    return gid


def test_private_channel_isolation_and_message_flows(ddb_table):
    gid = _setup_two_member_room(ddb_table)
    lam_mock = MagicMock()

    with patch.object(chat, "lam", lam_mock):
        # Alice posts to her private channel while INTERVIEWING -> interview mode
        r_a1 = app.handler(
            _auth_ev(
                "POST",
                "/rooms/{groupId}/messages",
                sub="sub-a",
                name="Alice",
                email="alice@example.com",
                path_params={"groupId": gid},
                body={"channel": "private", "text": "Delhi"},
            ),
            None,
        )
        assert r_a1["statusCode"] == 202
        msg_a1 = json.loads(r_a1["body"])["msgId"]
        first_payload = json.loads(lam_mock.invoke.call_args.kwargs["Payload"])
        assert first_payload == {"mode": "interview", "groupId": gid, "memberId": "alice"}

        # Group message is rejected with 409 during INTERVIEW
        r_grp_early = app.handler(
            _auth_ev(
                "POST",
                "/rooms/{groupId}/messages",
                sub="sub-a",
                name="Alice",
                email="alice@example.com",
                path_params={"groupId": gid},
                body={"channel": "group", "text": "hello?"},
            ),
            None,
        )
        assert r_grp_early["statusCode"] == 409

        # Bob posts to his own private channel
        r_b1 = app.handler(
            _auth_ev(
                "POST",
                "/rooms/{groupId}/messages",
                sub="sub-b",
                name="Bob",
                email="bob@example.com",
                path_params={"groupId": gid},
                body={"channel": "private", "text": "Mumbai secret"},
            ),
            None,
        )
        assert r_b1["statusCode"] == 202

    # Private channel isolation: Alice only sees Alice's private messages, never Bob's
    r_get_a = app.handler(
        _auth_ev(
            "GET",
            "/rooms/{groupId}/messages",
            sub="sub-a",
            name="Alice",
            email="alice@example.com",
            path_params={"groupId": gid},
            query_params={"channel": "private"},
        ),
        None,
    )
    assert r_get_a["statusCode"] == 200
    a_msgs = json.loads(r_get_a["body"])["messages"]
    assert len(a_msgs) == 1
    assert a_msgs[0]["channel"] == "private:alice"
    assert a_msgs[0]["text"] == "Delhi"

    # Client cannot override private channel with private:bob
    r_bad_chan = app.handler(
        _auth_ev(
            "GET",
            "/rooms/{groupId}/messages",
            sub="sub-a",
            name="Alice",
            email="alice@example.com",
            path_params={"groupId": gid},
            query_params={"channel": "private:bob"},
        ),
        None,
    )
    assert r_bad_chan["statusCode"] == 400

    # Non-member gets 403
    r_stranger = app.handler(
        _auth_ev(
            "GET",
            "/rooms/{groupId}/messages",
            sub="sub-stranger",
            name="Eve",
            email="eve@example.com",
            path_params={"groupId": gid},
            query_params={"channel": "group"},
        ),
        None,
    )
    assert r_stranger["statusCode"] == 403

    # Transition to GROUP_CHAT and mark Alice SUBMITTED -> next message triggers chat_turn
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.META},
        UpdateExpression="SET chatPhase = :gc",
        ExpressionAttributeValues={":gc": "GROUP_CHAT"},
    )
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.member("alice")},
        UpdateExpression="SET #s = :sub",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":sub": "SUBMITTED"},
    )

    with patch.object(chat, "lam", lam_mock):
        r_a2 = app.handler(
            _auth_ev(
                "POST",
                "/rooms/{groupId}/messages",
                sub="sub-a",
                name="Alice",
                email="alice@example.com",
                path_params={"groupId": gid},
                body={"channel": "private", "text": "actually train is fine"},
            ),
            None,
        )
        assert r_a2["statusCode"] == 202
        msg_a2 = json.loads(r_a2["body"])["msgId"]
        turn_payload = json.loads(lam_mock.invoke.call_args.kwargs["Payload"])
        assert turn_payload == {"mode": "chat_turn", "groupId": gid, "memberId": "alice", "msgId": msg_a2}

    # Paging with since=<msg_a1> returns strictly msg_a2
    r_since = app.handler(
        _auth_ev(
            "GET",
            "/rooms/{groupId}/messages",
            sub="sub-a",
            name="Alice",
            email="alice@example.com",
            path_params={"groupId": gid},
            query_params={"channel": "private", "since": msg_a1},
        ),
        None,
    )
    since_msgs = json.loads(r_since["body"])["messages"]
    assert [m["msgId"] for m in since_msgs] == [msg_a2]


def test_finalize_409_before_finalizing_and_last_finalize_locks_once(ddb_table):
    gid = _setup_two_member_room(ddb_table)

    # 409 during INTERVIEW
    r_early = app.handler(
        _auth_ev(
            "POST",
            "/rooms/{groupId}/finalize",
            sub="sub-a",
            name="Alice",
            email="alice@example.com",
            path_params={"groupId": gid},
            body={},
        ),
        None,
    )
    assert r_early["statusCode"] == 409

    # Set chatPhase=FINALIZING and currentProposal
    proposal = {"planSetId": f"{gid}-999", "choice": "safest"}
    target_epoch = 1798309800
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.META},
        UpdateExpression="SET chatPhase = :fin, #s = :ready, currentProposal = :prop, meetupTargetEpoch = :target",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":fin": "FINALIZING",
            ":ready": "PLANS_READY",
            ":prop": proposal,
            ":target": target_epoch,
        },
    )

    # Alice finalizes first -> not locked yet
    prep_mock = MagicMock()
    prep_mock.invoke.return_value = {"Payload": io.BytesIO(b'{"journeys": 2, "backups": 1}')}
    sched_mock = MagicMock()

    with patch.object(voting, "lam", prep_mock), patch.object(voting, "scheduler", sched_mock):
        r_f1 = app.handler(
            _auth_ev(
                "POST",
                "/rooms/{groupId}/finalize",
                sub="sub-a",
                name="Alice",
                email="alice@example.com",
                path_params={"groupId": gid},
                body={},
            ),
            None,
        )
        assert r_f1["statusCode"] == 200
        d1 = json.loads(r_f1["body"])
        assert d1 == {"finalizedBy": ["alice"], "of": 2, "locked": False}
        prep_mock.invoke.assert_not_called()

        # Simulate concurrent finalizes from Bob where both observe META.chatPhase == FINALIZING
        meta_snapshot = app.get_item(gid, models.SK.META)
        real_auth = chat._authorize_room_member

        def stale_auth(ev, g):
            grp, clr, mem, mid, err_resp = real_auth(ev, g)
            return dict(meta_snapshot), clr, mem, mid, err_resp

        with patch.object(chat, "_authorize_room_member", side_effect=stale_auth):
            r_f2 = app.handler(
                _auth_ev(
                    "POST",
                    "/rooms/{groupId}/finalize",
                    sub="sub-b",
                    name="Bob",
                    email="bob@example.com",
                    path_params={"groupId": gid},
                    body={},
                ),
                None,
            )
            r_f2_race = app.handler(
                _auth_ev(
                    "POST",
                    "/rooms/{groupId}/finalize",
                    sub="sub-b",
                    name="Bob",
                    email="bob@example.com",
                    path_params={"groupId": gid},
                    body={},
                ),
                None,
            )

    assert r_f2["statusCode"] == 200
    assert r_f2_race["statusCode"] == 200
    d2 = json.loads(r_f2["body"])
    assert d2["locked"] is True
    assert d2["of"] == 2
    assert set(d2["finalizedBy"]) == {"alice", "bob"}

    # PrepareTravelFunction and EventBridge schedule created exactly once!
    prep_mock.invoke.assert_called_once()
    prep_payload = json.loads(prep_mock.invoke.call_args.kwargs["Payload"])
    assert prep_payload == {"groupId": gid, "choice": "safest"}
    sched_mock.create_schedule.assert_called_once()
    expected_end = datetime.fromtimestamp(float(target_epoch), tz=timezone.utc) + timedelta(hours=12)
    assert sched_mock.create_schedule.call_args.kwargs["EndDate"] == expected_end

    meta = app.get_item(gid, models.SK.META)
    assert meta["chatPhase"] == "LOCKED"
    assert meta["status"] == "LOCKED"
    assert meta["lockedChoice"] == "safest"

    # Room member can also access /groups/{groupId}/live using Cognito Bearer JWT (no inviteToken)
    r_live = app.handler(
        {
            "httpMethod": "GET",
            "resource": "/groups/{groupId}/live",
            "pathParameters": {"groupId": gid},
            "headers": {"Authorization": f"Bearer {_fake_jwt('sub-a')}"},
            "body": None,
        },
        None,
    )
    assert r_live["statusCode"] == 200
