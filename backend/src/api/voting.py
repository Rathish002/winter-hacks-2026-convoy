"""Group voting, consensus locking, travel preparation, and monitor scheduling."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError
from converge_common import models, store

import app
import validation

lam = boto3.client("lambda")
scheduler = boto3.client("scheduler")


def _invoke_prepare_travel(group_id: str, choice: str) -> str | None:
    """Invoke PrepareTravelFunction synchronously. Returns an error string on failure, else None."""
    try:
        res = lam.invoke(
            FunctionName=os.environ["PREPARE_TRAVEL_FUNCTION_NAME"],
            Payload=json.dumps({"groupId": group_id, "choice": choice}),
        )
        if res.get("FunctionError"):
            raw = res["Payload"].read().decode("utf-8", errors="replace")
            return f"prepare_travel failed ({res['FunctionError']}): {raw[:300]}"
        return None
    except Exception as exc:
        return f"prepare_travel invoke error: {exc}"


def _create_monitor_schedule(group_id: str, group: dict[str, Any]) -> None:
    target_epoch = group.get("meetupTargetEpoch") or group["arriveToEpoch"]
    end = datetime.fromtimestamp(float(target_epoch), tz=timezone.utc) + timedelta(hours=12)
    try:
        scheduler.create_schedule(
            Name=f"converge-{group_id}",
            GroupName=os.environ["SCHEDULE_GROUP"],
            ScheduleExpression="rate(15 minutes)",
            EndDate=end,
            FlexibleTimeWindow={"Mode": "OFF"},
            Target={
                "Arn": os.environ["MONITOR_SM_ARN"],
                "RoleArn": os.environ["SCHEDULER_ROLE_ARN"],
                "Input": json.dumps({"groupId": group_id}),
            },
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConflictException":
            raise


def _lock_on_consensus(group_id: str, group: dict[str, Any], winner: str) -> dict[str, Any] | None:
    """Conditionally transition PLANS_READY -> LOCKED; only the winning caller prepares travel.
    Returns an error response dict if prepare_travel fails, else None."""
    try:
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.META},
            UpdateExpression="SET #s = :locked, lockedChoice = :winner",
            ConditionExpression="#s = :ready",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":locked": "LOCKED", ":ready": "PLANS_READY", ":winner": winner},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise

    prep_err = _invoke_prepare_travel(group_id, winner)
    if prep_err is not None:
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.META},
            UpdateExpression="SET #s = :ready, lastError = :err REMOVE lockedChoice",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":ready": "PLANS_READY", ":err": prep_err},
        )
        return app.err(500, "failed to prepare travel", details={"reason": prep_err})

    latest_group = app.get_item(group_id, models.SK.META) or group
    _create_monitor_schedule(group_id, latest_group)
    return None


def lock_room_on_finalize(group_id: str, group: dict[str, Any], winner: str) -> tuple[bool, dict[str, Any] | None]:
    """Conditionally lock a v2 room from FINALIZING -> LOCKED; only the winning caller prepares travel.
    Returns (did_lock_by_caller, error_response_if_any)."""
    prev_status = str(group.get("status") or "PLANS_READY")
    try:
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.META},
            UpdateExpression="SET #s = :locked, chatPhase = :locked, lockedChoice = :winner",
            ConditionExpression="attribute_exists(chatPhase) AND chatPhase = :finalizing",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":locked": "LOCKED", ":finalizing": "FINALIZING", ":winner": winner},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False, None
        raise

    prep_err = _invoke_prepare_travel(group_id, winner)
    if prep_err is not None:
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.META},
            UpdateExpression="SET #s = :prev, chatPhase = :finalizing, lastError = :err REMOVE lockedChoice",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":prev": prev_status, ":finalizing": "FINALIZING", ":err": prep_err},
        )
        return False, app.err(500, "failed to prepare travel", details={"reason": prep_err})

    latest_group = app.get_item(group_id, models.SK.META) or group
    _create_monitor_schedule(group_id, latest_group)
    return True, None


def vote(event: dict[str, Any], group_id: str, body: dict[str, Any]) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    ps_id = group.get("currentPlanSet")
    if not ps_id or group["status"] != "PLANS_READY":
        return app.err(409, "no plans open for voting")

    member_id = body.get("memberId")
    if not isinstance(member_id, str) or not member_id.strip():
        return app.err(400, "memberId is required")
    member = app.get_item(group_id, models.SK.member(member_id))
    if not member:
        return app.err(404, "unknown member")
    if member.get("status") != "SUBMITTED":
        return app.err(400, "member must finish preferences before voting")

    plan_set = app.get_item(group_id, models.SK.planset(ps_id)) or {}
    try:
        choice = validation.validate_vote_choice(body.get("choice"), plan_set)
    except ValueError as exc:
        return app.err(400, str(exc))

    app.put_item(
        group_id,
        models.SK.vote(ps_id, member_id),
        {"memberId": member_id, "choice": choice, "at": store.now()},
    )

    submitted_members = [m for m in app.query_prefix(group_id, "MEMBER#") if m.get("status") == "SUBMITTED"]
    submitted_ids = {m["memberId"] for m in submitted_members}
    votes = [v for v in app.query_prefix(group_id, f"VOTE#{ps_id}#") if v.get("memberId") in submitted_ids]

    tally: dict[str, int] = {}
    for v in votes:
        c = v["choice"]
        tally[c] = tally.get(c, 0) + 1

    vetoed = tally.get("veto", 0) > 0
    winner, count = max(((k, c) for k, c in tally.items() if k != "veto"), key=lambda kc: kc[1], default=(None, 0))
    total_members = len(submitted_members)
    consensus = bool(
        winner
        and not vetoed
        and total_members > 0
        and (count == total_members or (len(votes) == total_members and count > total_members / 2))
    )

    if consensus and winner:
        lock_err = _lock_on_consensus(group_id, group, winner)
        if lock_err is not None:
            return lock_err

    return app.resp(
        200,
        {
            "tally": tally,
            "votes": len(votes),
            "of": total_members,
            "locked": consensus,
            "winner": winner,
        },
    )
