"""Tests for Converge REST API (all 11 routes, validation, concurrency, and contract shapes)."""
from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError

import app
import groups
import members
import planning
import travel
import voting
from converge_common import models, store

FIXTURES = Path(__file__).resolve().parents[3] / "shared" / "contracts" / "fixtures"


@pytest.fixture(autouse=True)
def api_env(monkeypatch):
    monkeypatch.setenv("PLANNING_SM_ARN", "arn:aws:states:ap-south-1:123456789012:stateMachine:planning")
    monkeypatch.setenv("MONITOR_SM_ARN", "arn:aws:states:ap-south-1:123456789012:stateMachine:monitor")
    monkeypatch.setenv("SCHEDULER_ROLE_ARN", "arn:aws:iam::123456789012:role/scheduler")
    monkeypatch.setenv("SCHEDULE_GROUP", "converge-test")
    monkeypatch.setenv("AGENT_FUNCTION_NAME", "converge-agent")
    monkeypatch.setenv("PREPARE_TRAVEL_FUNCTION_NAME", "converge-prepare-travel")


def _ev(method: str, resource: str, *, path_params=None, body=None, headers=None, query=None):
    return {
        "httpMethod": method,
        "resource": resource,
        "pathParameters": path_params or {},
        "headers": headers or {},
        "queryStringParameters": query,
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {"domainName": "api.example.com", "stage": "test"},
    }


def _create_group(sns_mock=None):
    payload = {
        "name": "NYE in Goa",
        "destination": "GOA",
        "event": "New Year party",
        "arriveFrom": "2026-12-22T00:00:00+05:30",
        "arriveTo": "2026-12-24T23:00:00+05:30",
        "meetupTarget": "2026-12-23T20:00:00+05:30",
        "quorum": 2,
        "organiserEmail": "arjun@example.com",
        "organiserName": "Arjun",
        "frontendUrl": "https://converge.example.com/",
    }
    if sns_mock is None:
        sns_mock = MagicMock()
    with patch.object(groups, "sns", sns_mock):
        res = app.handler(_ev("POST", "/groups", body=payload), None)
    assert res["statusCode"] == 201
    data = json.loads(res["body"])
    return data["groupId"], data["inviteToken"], data


def _add_member(gid: str, token: str, name: str, origin: str = "MAA", **extra):
    body = {"name": name, "origin": origin, "budget": 5000, **extra}
    with patch.object(groups, "sns", MagicMock()):
        return app.handler(
            _ev(
                "POST",
                "/groups/{groupId}/members",
                path_params={"groupId": gid},
                headers={"x-invite-token": token},
                body=body,
            ),
            None,
        )


def _keys_shape(obj):
    if isinstance(obj, dict):
        return {k: _keys_shape(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_keys_shape(obj[0])] if obj else []
    return "scalar"


# ------------------------------------------------------------------ tests
def test_create_group_201_400_and_auth_403(ddb_table):
    sns_mock = MagicMock()
    gid, token, data = _create_group(sns_mock)
    assert len(gid) == 8
    assert data["inviteUrl"] == f"https://converge.example.com/g/{gid}?t={token}"
    sns_mock.subscribe.assert_called_once()
    sub_kwargs = sns_mock.subscribe.call_args.kwargs
    assert json.loads(sub_kwargs["Attributes"]["FilterPolicy"]) == {
        "groupId": [gid],
        "audience": ["group", "organiser"],
    }

    # 400 validation errors
    bad_payloads = [
        {"arriveFrom": "2026-12-22T00:00:00+05:30", "arriveTo": "2026-12-24T23:00:00+05:30", "organiserEmail": "a@b.com", "organiserName": "A", "frontendUrl": "http://localhost"},
        {"name": "t", "arriveFrom": "2026-12-24T00:00:00+05:30", "arriveTo": "2026-12-22T00:00:00+05:30", "organiserEmail": "a@b.com", "organiserName": "A", "frontendUrl": "http://localhost"},
        {"name": "t", "arriveFrom": "2026-12-10T00:00:00+05:30", "arriveTo": "2026-12-25T00:00:00+05:30", "organiserEmail": "a@b.com", "organiserName": "A", "frontendUrl": "http://localhost"},
        {"name": "t", "arriveFrom": "2026-12-22T00:00:00+05:30", "arriveTo": "2026-12-24T00:00:00+05:30", "organiserEmail": "not-an-email", "organiserName": "A", "frontendUrl": "http://localhost"},
    ]
    for bad in bad_payloads:
        r = app.handler(_ev("POST", "/groups", body=bad), None)
        assert r["statusCode"] == 400

    # 403 missing or wrong token
    r_missing = app.handler(_ev("GET", "/groups/{groupId}", path_params={"groupId": gid}), None)
    assert r_missing["statusCode"] == 403
    r_wrong = app.handler(_ev("GET", "/groups/{groupId}", path_params={"groupId": gid}, headers={"X-Invite-Token": "wrong"}), None)
    assert r_wrong["statusCode"] == 403

    # 200 with case-insensitive header & integer epochs
    r_ok = app.handler(_ev("GET", "/groups/{groupId}", path_params={"groupId": gid}, headers={"x-invite-token": token}), None)
    assert r_ok["statusCode"] == 200
    body = json.loads(r_ok["body"])
    assert body["group"]["groupId"] == gid
    assert isinstance(body["group"]["arriveFromEpoch"], int)
    assert "inviteToken" not in body["group"]
    assert "organiserEmail" not in body["group"]


def test_member_validation_agent_merge_and_13th_member_400(ddb_table):
    gid, token, _ = _create_group()

    # Invalid member inputs -> 400
    assert _add_member(gid, token, "Bob", origin="NYC")["statusCode"] == 400
    assert _add_member(gid, token, "Bob", budget=0)["statusCode"] == 400
    assert _add_member(gid, token, "Bob", budget=250000)["statusCode"] == 400
    assert _add_member(gid, token, "Bob", weights={"cost": 50, "time": 50, "comfort": 10})["statusCode"] == 400
    assert _add_member(gid, token, "Bob", freeText="x" * 1501)["statusCode"] == 400

    # Agent capture merge & followUp -> NEEDS_INFO (and member email SNS filter policy)
    agent_reply = json.dumps({
        "hard": {"noOvernight": True},
        "soft": {"weights": {"cost": 70, "time": 20, "comfort": 10}},
        "relaxable": ["budget+15%"],
        "followUp": "Are flights okay if trains are full?",
        "usedFallback": False,
    }).encode()
    lam_mock = MagicMock()
    lam_mock.invoke.return_value = {"Payload": io.BytesIO(agent_reply)}
    sns_member_mock = MagicMock()
    with patch.object(members, "lam", lam_mock), patch.object(groups, "sns", sns_member_mock):
        r_agent = app.handler(
            _ev(
                "POST",
                "/groups/{groupId}/members",
                path_params={"groupId": gid},
                headers={"x-invite-token": token},
                body={"name": "Sana", "email": "sana@example.com", "origin": "HYD", "budget": 5000, "noOvernight": False, "freeText": "no overnight please"},
            ),
            None,
        )
    assert r_agent["statusCode"] == 200
    sns_member_mock.subscribe.assert_called_once()
    assert json.loads(sns_member_mock.subscribe.call_args.kwargs["Attributes"]["FilterPolicy"]) == {
        "groupId": [gid],
        "audience": ["group", "sana"],
    }
    body = json.loads(r_agent["body"])
    assert body["status"] == "NEEDS_INFO"
    assert body["understood"]["hard"]["noOvernight"] is True
    assert body["understood"]["soft"]["weights"]["cost"] == 70
    assert body["understood"]["relaxable"] == ["budget+15%"]

    # Agent FunctionError falls back to form values
    lam_err = MagicMock()
    lam_err.invoke.return_value = {"FunctionError": "Unhandled", "Payload": io.BytesIO(b"{}")}
    with patch.object(members, "lam", lam_err):
        r_fb = _add_member(gid, token, "Sana", origin="HYD", noOvernight=False, relaxable=["noOvernight"], freeText="ok now")
    assert r_fb["statusCode"] == 200
    fb_body = json.loads(r_fb["body"])
    assert fb_body["status"] == "SUBMITTED"
    assert fb_body["understood"]["hard"]["noOvernight"] is False
    assert fb_body["understood"]["relaxable"] == ["noOvernight"]

    # Fill up to 12 members
    for i in range(2, 13):
        res = _add_member(gid, token, f"Friend {i}", origin="BOM")
        assert res["statusCode"] == 200

    # Updating an existing member still works at 12
    assert _add_member(gid, token, "Sana", origin="HYD")["statusCode"] == 200

    # 13th distinct member -> 400
    r_13 = _add_member(gid, token, "Friend 13", origin="DEL")
    assert r_13["statusCode"] == 400


def test_plan_waiting_for_and_double_start_409(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Arjun", origin="MAA")

    # Only 1 submitted -> 400 with waitingFor
    r1 = app.handler(_ev("POST", "/groups/{groupId}/plan", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={}), None)
    assert r1["statusCode"] == 400
    assert "waitingFor" in json.loads(r1["body"])["details"]

    # Add 2nd member with NEEDS_INFO -> still waitingFor ["rohan"]
    lam_mock = MagicMock()
    lam_mock.invoke.return_value = {"Payload": io.BytesIO(json.dumps({"hard": {}, "followUp": "Which mode?"}).encode())}
    with patch.object(members, "lam", lam_mock):
        _add_member(gid, token, "Rohan", origin="DEL", freeText="maybe train")

    r2 = app.handler(_ev("POST", "/groups/{groupId}/plan", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={}), None)
    assert r2["statusCode"] == 400
    assert json.loads(r2["body"])["details"]["waitingFor"] == ["rohan"]

    # Complete Rohan -> start planning succeeds (202)
    _add_member(gid, token, "Rohan", origin="DEL")
    sfn_mock = MagicMock()
    with patch.object(planning, "sfn", sfn_mock):
        r3 = app.handler(_ev("POST", "/groups/{groupId}/plan", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={}), None)
        assert r3["statusCode"] == 202
        run_id = json.loads(r3["body"])["runId"]
        sfn_mock.start_execution.assert_called_once()

        # Double start while PLANNING -> 409
        r4 = app.handler(_ev("POST", "/groups/{groupId}/plan", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={}), None)
        assert r4["statusCode"] == 409

    # GET /plans returns planSet with planSetId
    app.put_item(gid, models.SK.planset(run_id), {"feasible": True, "blocked": [], "plans": [], "offers": []})
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.META},
        UpdateExpression="SET #s = :s, currentPlanSet = :p",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "PLANS_READY", ":p": run_id},
    )
    r_plans = app.handler(_ev("GET", "/groups/{groupId}/plans", path_params={"groupId": gid}, headers={"X-Invite-Token": token}), None)
    assert r_plans["statusCode"] == 200
    plans_body = json.loads(r_plans["body"])
    assert plans_body["status"] == "PLANS_READY"
    assert plans_body["planSet"]["planSetId"] == run_id


def test_vote_consensus_race_locks_once_and_prepares_once(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Arjun", origin="MAA")
    _add_member(gid, token, "Rohan", origin="DEL")

    plans_ready = json.loads((FIXTURES / "plans_ready.json").read_text(encoding="utf-8"))["planSet"]
    ps_id = f"{gid}-100"
    app.put_item(gid, models.SK.planset(ps_id), {k: v for k, v in plans_ready.items() if k != "planSetId"})
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.META},
        UpdateExpression="SET #s = :s, currentPlanSet = :p",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "PLANS_READY", ":p": ps_id},
    )

    # First vote (not consensus yet)
    r_v1 = app.handler(
        _ev("POST", "/groups/{groupId}/votes", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={"memberId": "arjun", "choice": "safest"}),
        None,
    )
    assert r_v1["statusCode"] == 200
    assert json.loads(r_v1["body"])["locked"] is False

    # Simulate two concurrent final votes where both callers observed META.status == PLANS_READY before either wrote LOCKED.
    lam_mock = MagicMock()
    lam_mock.invoke.return_value = {"Payload": io.BytesIO(b'{"journeys": 2, "backups": 1, "meetupTargetEpoch": 1798036200}')}
    sched_mock = MagicMock()
    meta_snapshot = app.get_item(gid, models.SK.META)
    real_authorise = app.authorise

    def stale_authorise(ev, g):
        _, err_resp = real_authorise(ev, g)
        if err_resp:
            return None, err_resp
        return dict(meta_snapshot), None

    with patch.object(voting, "lam", lam_mock), patch.object(voting, "scheduler", sched_mock), patch.object(app, "authorise", side_effect=stale_authorise):
        r_race_1 = app.handler(
            _ev("POST", "/groups/{groupId}/votes", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={"memberId": "rohan", "choice": "safest"}),
            None,
        )
        r_race_2 = app.handler(
            _ev("POST", "/groups/{groupId}/votes", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={"memberId": "rohan", "choice": "safest"}),
            None,
        )

    assert r_race_1["statusCode"] == 200
    assert r_race_2["statusCode"] == 200
    assert json.loads(r_race_1["body"])["locked"] is True
    assert json.loads(r_race_2["body"])["locked"] is True
    lam_mock.invoke.assert_called_once()
    sched_mock.create_schedule.assert_called_once()
    assert app.get_item(gid, models.SK.META)["status"] == "LOCKED"


def test_vote_prepare_failure_reverts_to_plans_ready(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Arjun", origin="MAA")
    _add_member(gid, token, "Rohan", origin="DEL")

    plans_ready = json.loads((FIXTURES / "plans_ready.json").read_text(encoding="utf-8"))["planSet"]
    ps_id = f"{gid}-200"
    app.put_item(gid, models.SK.planset(ps_id), {k: v for k, v in plans_ready.items() if k != "planSetId"})
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.META},
        UpdateExpression="SET #s = :s, currentPlanSet = :p",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "PLANS_READY", ":p": ps_id},
    )

    app.handler(_ev("POST", "/groups/{groupId}/votes", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={"memberId": "arjun", "choice": "safest"}), None)
    lam_fail = MagicMock()
    lam_fail.invoke.return_value = {"FunctionError": "Unhandled", "Payload": io.BytesIO(b"boom")}
    with patch.object(voting, "lam", lam_fail):
        res = app.handler(_ev("POST", "/groups/{groupId}/votes", path_params={"groupId": gid}, headers={"X-Invite-Token": token}, body={"memberId": "rohan", "choice": "safest"}), None)
    assert res["statusCode"] == 500
    meta = app.get_item(gid, models.SK.META)
    assert meta["status"] == "PLANS_READY"
    assert "lastError" in meta


def test_live_keys_match_fixture_and_signal_validation(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Arjun", origin="MAA")
    _add_member(gid, token, "Rohan", origin="DEL")
    store.table().update_item(
        Key={"PK": store.pk(gid), "SK": models.SK.META},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "LOCKED"},
    )
    app.put_item(gid, models.SK.journey("arjun"), {
        "memberId": "arjun", "optionId": "MAA-flight-22-1", "origin": "MAA", "mode": "flight",
        "depart": 1797930360, "scheduledArrive": 1797936120, "arrivalPoint": "GOI/GOX airport",
        "status": "PLANNED", "fogLevel": 0.15,
        "estimator": {"delayMean": 720, "delayVar": 230400, "t": 1797914280, "stalenessMin": 4, "cancelled": False},
    })
    app.put_item(gid, models.SK.journey("rohan"), {
        "memberId": "rohan", "optionId": "DEL-train-21-4", "origin": "DEL", "mode": "train",
        "depart": 1797868080, "scheduledArrive": 1797968160, "arrivalPoint": "Madgaon station",
        "status": "TRAVELLING", "fogLevel": 0.9,
        "estimator": {"delayMean": 17400, "delayVar": 6656400, "t": 1797912240, "stalenessMin": 38, "cancelled": False},
    })

    # Booking update
    r_book = app.handler(
        _ev("PUT", "/groups/{groupId}/journeys/{memberId}", path_params={"groupId": gid, "memberId": "arjun"}, headers={"X-Invite-Token": token}, body={"optionId": "MAA-flight-22-1"}),
        None,
    )
    assert r_book["statusCode"] == 200

    # Signal future ts -> 400
    now = store.now()
    r_future = app.handler(
        _ev("POST", "/groups/{groupId}/journeys/{memberId}/signals", path_params={"groupId": gid, "memberId": "rohan"}, headers={"X-Invite-Token": token}, body={"type": "gps", "ts": now + 300}),
        None,
    )
    assert r_future["statusCode"] == 400

    # Valid signals transition LOCKED -> TRAVELLING
    r_gps = app.handler(
        _ev("POST", "/groups/{groupId}/journeys/{memberId}/signals", path_params={"groupId": gid, "memberId": "arjun"}, headers={"X-Invite-Token": token}, body={"type": "gps", "ts": now - 10}),
        None,
    )
    assert r_gps["statusCode"] == 202
    assert app.get_item(gid, models.SK.META)["status"] == "TRAVELLING"

    r_chk = app.handler(
        _ev("POST", "/groups/{groupId}/journeys/{memberId}/signals", path_params={"groupId": gid, "memberId": "rohan"}, headers={"X-Invite-Token": token}, body={"type": "checkin", "status": "crawling", "ts": now - 5}),
        None,
    )
    assert r_chk["statusCode"] == 202

    # Assessment (v1.1 shape, §7.4), alert, pending proposal
    live_fixture = json.loads((FIXTURES / "live_act.json").read_text(encoding="utf-8"))
    per_member = {
        j["memberId"]: {"pMiss": j["pMiss"], "etaEpoch": j["etaEpoch"],
                        "forecastDelayMin": j["forecast"]["delayMin"], "forecastSdMin": j["forecast"]["sdMin"],
                        "nextHub": j["nextHub"], "fogAhead": j["fogAhead"]}
        for j in live_fixture["journeys"] if j["memberId"] in ("arjun", "rohan")
    }
    app.put_item(gid, models.SK.assess(now), {
        "assessmentId": str(now), "worst": "rohan", "perMember": per_member, "estimates": {},
    })
    app.put_item(gid, models.SK.ALERT, {"level": "ACT", "sentAt": now})
    prop_fixture = live_fixture["pendingProposal"]
    app.put_item(gid, models.SK.proposal(prop_fixture["proposalId"]), prop_fixture)

    r_live = app.handler(_ev("GET", "/groups/{groupId}/live", path_params={"groupId": gid}, headers={"X-Invite-Token": token}), None)
    assert r_live["statusCode"] == 200
    live = json.loads(r_live["body"])

    # Recursive key comparison against shared/contracts/fixtures/live_act.json
    assert set(live.keys()) == set(live_fixture.keys())
    assert set(live["alert"].keys()) == set(live_fixture["alert"].keys())
    assert _keys_shape(live["pendingProposal"]) == _keys_shape(live_fixture["pendingProposal"])
    assert len(live["journeys"]) == 2
    assert _keys_shape(live["journeys"][0]) == _keys_shape(live_fixture["journeys"][0])
    assert _keys_shape(live["journeys"][1]) == _keys_shape(live_fixture["journeys"][1])
    assert live["journeys"][0]["scheduledArrive"] < live["journeys"][1]["scheduledArrive"]


def test_respond_twice_returns_410_and_confirm_302_location(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Arjun", origin="MAA")

    pid = "1797914490"
    cid = "9f8e7d6c5b4a"
    app.put_item(gid, models.SK.proposal(pid), {
        "proposalId": pid, "type": "planB", "member": "arjun", "status": "PENDING",
        "confirmId": cid, "createdAt": 1797914490,
    })
    app.put_item(gid, models.SK.confirm(cid), {"taskToken": "tok-1", "proposalId": pid})

    sfn_mock = MagicMock()
    with patch.object(travel, "sfn", sfn_mock):
        r1 = app.handler(
            _ev("POST", "/groups/{groupId}/proposals/{proposalId}/respond", path_params={"groupId": gid, "proposalId": pid}, headers={"X-Invite-Token": token}, body={"memberId": "arjun", "accept": True}),
            None,
        )
        assert r1["statusCode"] == 200
        assert json.loads(r1["body"]) == {"recorded": True}
        sfn_mock.send_task_success.assert_called_once()

        # Second respond -> 410
        r2 = app.handler(
            _ev("POST", "/groups/{groupId}/proposals/{proposalId}/respond", path_params={"groupId": gid, "proposalId": pid}, headers={"X-Invite-Token": token}, body={"memberId": "arjun", "accept": True}),
            None,
        )
        assert r2["statusCode"] == 410

    # Confirm GET -> 302 Location, second GET -> 410 HTML
    pid2 = "1797915000"
    cid2 = "abcdef123456"
    app.put_item(gid, models.SK.proposal(pid2), {
        "proposalId": pid2, "type": "shiftMeetup", "member": "arjun", "status": "PENDING",
        "confirmId": cid2, "createdAt": 1797915000,
    })
    app.put_item(gid, models.SK.confirm(cid2), {"taskToken": "tok-2", "proposalId": pid2})

    sfn_mock2 = MagicMock()
    with patch.object(travel, "sfn", sfn_mock2):
        r_conf = app.handler(_ev("GET", "/confirm", query={"g": gid, "c": cid2, "a": "yes"}), None)
        assert r_conf["statusCode"] == 302
        assert r_conf["headers"]["Location"] == f"https://converge.example.com/g/{gid}/trip?confirmed=yes"
        sfn_mock2.send_task_success.assert_called_once()

        r_conf_2 = app.handler(_ev("GET", "/confirm", query={"g": gid, "c": cid2, "a": "yes"}), None)
        assert r_conf_2["statusCode"] == 410

    # TaskTimedOut marks EXPIRED and returns 410
    pid3 = "1797916000"
    cid3 = "timedout1234"
    app.put_item(gid, models.SK.proposal(pid3), {
        "proposalId": pid3, "type": "planB", "member": "arjun", "status": "PENDING",
        "confirmId": cid3, "createdAt": 1797916000,
    })
    app.put_item(gid, models.SK.confirm(cid3), {"taskToken": "tok-3", "proposalId": pid3})
    sfn_timeout = MagicMock()
    sfn_timeout.send_task_success.side_effect = ClientError({"Error": {"Code": "TaskTimedOut", "Message": "expired"}}, "SendTaskSuccess")
    with patch.object(travel, "sfn", sfn_timeout):
        r_to = app.handler(
            _ev("POST", "/groups/{groupId}/proposals/{proposalId}/respond", path_params={"groupId": gid, "proposalId": pid3}, headers={"X-Invite-Token": token}, body={"memberId": "arjun", "accept": True}),
            None,
        )
        assert r_to["statusCode"] == 410
        assert app.get_item(gid, models.SK.proposal(pid3))["status"] == "EXPIRED"


def test_respond_and_confirm_alternative_index(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Rohan", origin="DEL")

    live_fixture = json.loads((FIXTURES / "live_act.json").read_text(encoding="utf-8"))
    prop = dict(live_fixture["pendingProposal"])
    pid1 = "1797917000"
    cid1 = "altconfirm11"
    prop["proposalId"] = pid1
    prop["confirmId"] = cid1
    app.put_item(gid, models.SK.proposal(pid1), prop)
    app.put_item(gid, models.SK.confirm(cid1), {"taskToken": "tok-alt-1", "proposalId": pid1})

    sfn_mock = MagicMock()
    with patch.object(travel, "sfn", sfn_mock):
        # Out-of-range index -> 400, proposal remains PENDING
        r_bad = app.handler(
            _ev(
                "POST",
                "/groups/{groupId}/proposals/{proposalId}/respond",
                path_params={"groupId": gid, "proposalId": pid1},
                headers={"X-Invite-Token": token},
                body={"memberId": "rohan", "accept": True, "alternativeIndex": 2},
            ),
            None,
        )
        assert r_bad["statusCode"] == 400
        assert app.get_item(gid, models.SK.proposal(pid1))["status"] == "PENDING"

        # Valid index 1 -> 200, stores chosenIndex=1 and passes alternativeIndex=1
        r_ok = app.handler(
            _ev(
                "POST",
                "/groups/{groupId}/proposals/{proposalId}/respond",
                path_params={"groupId": gid, "proposalId": pid1},
                headers={"X-Invite-Token": token},
                body={"memberId": "rohan", "accept": True, "alternativeIndex": 1},
            ),
            None,
        )
        assert r_ok["statusCode"] == 200
        saved = app.get_item(gid, models.SK.proposal(pid1))
        assert saved["status"] == "ACCEPTED"
        assert saved["chosenIndex"] == 1
        assert json.loads(sfn_mock.send_task_success.call_args.kwargs["output"]) == {
            "accepted": True,
            "alternativeIndex": 1,
        }

    # GET /confirm with i=2 -> 400, then i=1 -> 302 with chosenIndex=1
    pid2 = "1797917100"
    cid2 = "altconfirm22"
    prop2 = dict(live_fixture["pendingProposal"])
    prop2["proposalId"] = pid2
    prop2["confirmId"] = cid2
    app.put_item(gid, models.SK.proposal(pid2), prop2)
    app.put_item(gid, models.SK.confirm(cid2), {"taskToken": "tok-alt-2", "proposalId": pid2})

    sfn_mock2 = MagicMock()
    with patch.object(travel, "sfn", sfn_mock2):
        r_bad_q = app.handler(_ev("GET", "/confirm", query={"g": gid, "c": cid2, "a": "yes", "i": "2"}), None)
        assert r_bad_q["statusCode"] == 400

        r_ok_q = app.handler(_ev("GET", "/confirm", query={"g": gid, "c": cid2, "a": "yes", "i": "1"}), None)
        assert r_ok_q["statusCode"] == 302
        assert r_ok_q["headers"]["Location"] == f"https://converge.example.com/g/{gid}/trip?confirmed=yes"
        assert app.get_item(gid, models.SK.proposal(pid2))["chosenIndex"] == 1
        assert json.loads(sfn_mock2.send_task_success.call_args.kwargs["output"]) == {
            "accepted": True,
            "alternativeIndex": 1,
        }


def test_live_v1_backward_compatibility(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Rohan", origin="DEL")
    app.put_item(gid, models.SK.journey("rohan"), {
        "memberId": "rohan", "optionId": "DEL-train-21-4", "origin": "DEL", "mode": "train",
        "depart": 1797868080, "scheduledArrive": 1797968160, "arrivalPoint": "Madgaon station",
        "status": "TRAVELLING", "fogLevel": 0.9,
        "estimator": {"delayMean": 17400, "delayVar": 6656400, "t": 1797912240, "stalenessMin": 38, "cancelled": False},
    })
    now = store.now()
    # v1 Assessment without forecastDelayMin / forecastSdMin / nextHub / fogAhead
    app.put_item(gid, models.SK.assess(now), {
        "assessmentId": str(now),
        "worst": "rohan",
        "perMember": {"rohan": {"pMiss": 0.66, "etaEpoch": 1797985560}},
        "estimates": {},
    })
    # v1 Proposal without alternatives / chosenIndex
    app.put_item(gid, models.SK.proposal("1797914490"), {
        "proposalId": "1797914490",
        "type": "planB",
        "member": "rohan",
        "status": "PENDING",
        "confirmId": "legacyconf12",
        "message": {"subject": "Converge: plan change", "text": "Delay alert"},
        "createdAt": 1797914490,
    })

    r_live = app.handler(_ev("GET", "/groups/{groupId}/live", path_params={"groupId": gid}, headers={"X-Invite-Token": token}), None)
    assert r_live["statusCode"] == 200
    live = json.loads(r_live["body"])
    j = live["journeys"][0]
    assert j["forecast"] is None
    assert j["nextHub"] is None
    assert j["fogAhead"] == []
    assert live["pendingProposal"]["alternatives"] is None
    assert live["pendingProposal"]["chosenIndex"] is None


# --- SNS: one subscription per (topic, email) -> merge filters, never fail the API (fix #10) ---

def _sns_error(code: str, msg: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": msg}}, "Subscribe")


def test_subscribe_same_email_merges_filter_policy(monkeypatch):
    monkeypatch.setenv("ALERTS_TOPIC_ARN", "arn:aws:sns:ap-south-1:123456789012:alerts")
    sns_mock = MagicMock()
    sns_mock.subscribe.side_effect = [
        _sns_error("InvalidParameter", "Invalid parameter: Attributes Reason: Subscription already exists with different attributes"),
        {"SubscriptionArn": "arn:aws:sns:ap-south-1:123456789012:alerts:sub-1"},
    ]
    sns_mock.get_subscription_attributes.return_value = {
        "Attributes": {"FilterPolicy": json.dumps({"groupId": ["g1"], "audience": ["group", "organiser"]})}}
    with patch.object(groups, "sns", sns_mock):
        groups.subscribe_email("priya@example.com", "g1", audience="priya")
    assert "Attributes" not in sns_mock.subscribe.call_args_list[1].kwargs  # lookup call keeps existing attrs
    set_kwargs = sns_mock.set_subscription_attributes.call_args.kwargs
    assert set_kwargs["SubscriptionArn"].endswith("sub-1")
    assert json.loads(set_kwargs["AttributeValue"]) == {"groupId": ["g1"], "audience": ["group", "organiser", "priya"]}


def test_subscribe_other_sns_error_does_not_raise(monkeypatch):
    monkeypatch.setenv("ALERTS_TOPIC_ARN", "arn:aws:sns:ap-south-1:123456789012:alerts")
    sns_mock = MagicMock()
    sns_mock.subscribe.side_effect = _sns_error("Throttling", "Rate exceeded")
    with patch.object(groups, "sns", sns_mock):
        groups.subscribe_email("priya@example.com", "g1", audience="organiser")
    sns_mock.set_subscription_attributes.assert_not_called()


def test_subscribe_merge_failure_does_not_raise(monkeypatch):
    monkeypatch.setenv("ALERTS_TOPIC_ARN", "arn:aws:sns:ap-south-1:123456789012:alerts")
    sns_mock = MagicMock()
    sns_mock.subscribe.side_effect = [
        _sns_error("InvalidParameter", "Subscription already exists with different attributes"),
        {"SubscriptionArn": "arn:sub"},
    ]
    sns_mock.get_subscription_attributes.side_effect = _sns_error("NotFound", "gone")
    with patch.object(groups, "sns", sns_mock):
        groups.subscribe_email("priya@example.com", "g1", audience="priya")


def test_live_last_fix_is_newest_gps_with_coordinates(ddb_table):
    gid, token, _ = _create_group()
    _add_member(gid, token, "Rohan", origin="DEL")
    app.put_item(gid, models.SK.journey("rohan"), {
        "memberId": "rohan", "optionId": "DEL-train-21-4", "origin": "DEL", "mode": "train",
        "depart": 1797868080, "scheduledArrive": 1797968160, "arrivalPoint": "Madgaon station",
        "status": "TRAVELLING",
    })
    hdr = {"X-Invite-Token": token}
    pp = {"groupId": gid, "memberId": "rohan"}
    now = store.now()

    def post(body):
        r = app.handler(_ev("POST", "/groups/{groupId}/journeys/{memberId}/signals", path_params=pp, headers=hdr, body=body), None)
        assert r["statusCode"] == 202

    def live_rohan():
        r = app.handler(_ev("GET", "/groups/{groupId}/live", path_params={"groupId": gid}, headers=hdr), None)
        return json.loads(r["body"])["journeys"][0]

    post({"type": "gps", "ts": now - 600})                       # heartbeat only, no coordinates
    assert live_rohan()["lastFix"] is None

    post({"type": "gps", "ts": now - 300, "lat": 25.18, "lon": 75.83})   # Kota
    post({"type": "checkin", "status": "moving", "ts": now - 60})        # newer, but not a fix
    j = live_rohan()
    assert j["lastSignal"]["type"] == "checkin"
    assert j["lastFix"] == {"lat": 25.18, "lon": 75.83, "ts": now - 300}


def test_last_fix_ignores_stale_pings():
    from travel import _last_fix
    now = 1_800_000_000
    old = {"type": "gps", "ts": now - 7 * 3600, "lat": 1.0, "lon": 2.0}
    assert _last_fix([old], now) is None
    assert _last_fix([{"type": "gps", "ts": now - 60}, old], now) is None
