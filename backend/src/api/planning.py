"""Planning trigger and plan-set retrieval handlers."""
from __future__ import annotations

import json
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError
from converge_common import models, store

import app

sfn = boto3.client("stepfunctions")

PLAN_START_STATUSES = {"COLLECTING", "PLANS_READY", "STALE_PLANS", "PLANNING_FAILED"}


def start_planning(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    prev_status = group["status"]
    if prev_status not in PLAN_START_STATUSES:
        return app.err(409, f"cannot start planning while status is {prev_status}")

    members = app.query_prefix(group_id, "MEMBER#")
    submitted = [m for m in members if m.get("status") == "SUBMITTED"]
    quorum = int(group.get("quorum") or len(members))
    deadline = group.get("deadlineEpoch")
    deadline_passed = deadline is not None and store.now() > float(deadline)

    if len(submitted) < models.MIN_MEMBERS_TO_PLAN or (len(submitted) < quorum and not deadline_passed):
        waiting = [m["memberId"] for m in members if m.get("status") != "SUBMITTED"]
        return app.err(400, "waiting for members", details={"waitingFor": waiting})

    try:
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.META},
            UpdateExpression="SET #s = :planning",
            ConditionExpression="#s = :prev",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":planning": "PLANNING", ":prev": prev_status},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return app.err(409, "planning already running or group status changed")
        raise

    run_id = f"{group_id}-{store.now()}"
    try:
        sfn.start_execution(
            stateMachineArn=os.environ["PLANNING_SM_ARN"],
            name=run_id,
            input=json.dumps({"groupId": group_id, "runId": run_id}),
        )
    except Exception:
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.META},
            UpdateExpression="SET #s = :prev",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":prev": prev_status},
        )
        raise

    return app.resp(202, {"runId": run_id})


def get_plans(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    ps_id = group.get("currentPlanSet")
    plan_set = None
    if ps_id:
        item = app.get_item(group_id, models.SK.planset(ps_id))
        if item:
            plan_set = app.strip_keys(item)
            plan_set["planSetId"] = ps_id

    payload: dict[str, Any] = {"status": group["status"], "planSet": plan_set}
    if group.get("lastError"):
        payload["lastError"] = group["lastError"]
    return app.resp(200, payload)
