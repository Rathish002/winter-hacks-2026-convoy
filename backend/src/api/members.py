"""Member preference submission and agent capture integration."""
from __future__ import annotations

import json
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError
from converge_common import models, store

import app
import groups
import validation

lam = boto3.client("lambda")


def _capture_from_agent(group_id: str, free_text: str, body: dict[str, Any]) -> dict[str, Any]:
    agent_fn = os.environ.get("AGENT_FUNCTION_NAME", "")
    if not free_text or not agent_fn:
        return {}
    try:
        res = lam.invoke(
            FunctionName=agent_fn,
            Payload=json.dumps({"mode": "capture", "groupId": group_id, "text": free_text, "form": body}),
        )
        if res.get("FunctionError"):
            return {}
        payload = json.loads(res["Payload"].read())
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def submit_member(event: dict[str, Any], group_id: str, body: dict[str, Any]) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    if group["status"] in ("LOCKED", "TRAVELLING", "ARRIVED"):
        return app.err(409, "plan already locked; ask the organiser to reopen")

    raw_name = body.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        return app.err(400, "name required")
    member_id = validation.slugify_member_id(body.get("memberId") or raw_name)
    if not member_id:
        return app.err(400, "name must contain alphanumeric characters")

    existing = app.query_prefix(group_id, "MEMBER#")
    if member_id not in {m["memberId"] for m in existing} and len(existing) >= models.MAX_MEMBERS:
        return app.err(400, f"group is limited to {models.MAX_MEMBERS} people")

    origin = body.get("origin")
    if origin not in models.CITY_CODES:
        return app.err(400, f"origin must be one of {list(models.CITY_CODES)}")

    try:
        budget = validation.validate_int(body.get("budget"), "budget", 1, validation.MAX_BUDGET)
        form_modes = validation.validate_modes(body.get("modes"))
        no_overnight = body.get("noOvernight", False)
        if not isinstance(no_overnight, bool):
            return app.err(400, "noOvernight must be a boolean")
        form_weights = validation.validate_weights(body.get("weights"))
        form_relaxable = validation.validate_relaxable(body.get("relaxable"))
        email = validation.validate_email(body["email"], "email") if body.get("email") else None
    except ValueError as exc:
        return app.err(400, str(exc))

    free_text = body.get("freeText")
    if free_text is not None:
        if not isinstance(free_text, str):
            return app.err(400, "freeText must be a string")
        if len(free_text) > models.FREE_TEXT_MAX:
            return app.err(400, f"freeText must be at most {models.FREE_TEXT_MAX} characters")
        free_text = free_text.strip()

    captured = _capture_from_agent(group_id, free_text or "", body)

    hard: dict[str, Any] = {"modes": form_modes, "noOvernight": no_overnight}
    agent_hard = captured.get("hard")
    if isinstance(agent_hard, dict):
        agent_modes = [m for m in (agent_hard.get("modes") or []) if m in models.MODES]
        if agent_modes:
            hard["modes"] = agent_modes
        if isinstance(agent_hard.get("noOvernight"), bool):
            hard["noOvernight"] = agent_hard["noOvernight"]
        for bound in ("earliestDepart", "latestArrive"):
            val = agent_hard.get(bound)
            if isinstance(val, int) and not isinstance(val, bool):
                hard[bound] = val

    agent_soft = captured.get("soft")
    if isinstance(agent_soft, dict) and isinstance(agent_soft.get("weights"), dict):
        try:
            soft = {"weights": validation.validate_weights(agent_soft["weights"])}
        except ValueError:
            soft = {"weights": form_weights}
    else:
        soft = {"weights": form_weights}

    agent_relax = [r for r in (captured.get("relaxable") or []) if r in models.RELAXATIONS]
    relaxable = agent_relax if agent_relax else form_relaxable

    raw_follow_up = captured.get("followUp")
    follow_up = raw_follow_up.strip()[:200] if isinstance(raw_follow_up, str) and raw_follow_up.strip() else None
    status = "NEEDS_INFO" if follow_up else "SUBMITTED"

    member = {
        "memberId": member_id,
        "name": raw_name.strip()[:40],
        "email": email,
        "origin": origin,
        "budget": budget,
        "hard": hard,
        "soft": soft,
        "relaxable": relaxable,
        "status": status,
        "version": store.now(),
    }
    app.put_item(group_id, models.SK.member(member_id), member)
    groups.subscribe_email(email, group_id, audience=member_id)

    if group["status"] == "PLANS_READY":
        try:
            store.table().update_item(
                Key={"PK": store.pk(group_id), "SK": models.SK.META},
                UpdateExpression="SET #s = :stale",
                ConditionExpression="#s = :ready",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":stale": "STALE_PLANS", ":ready": "PLANS_READY"},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    return app.resp(
        200,
        {
            "memberId": member_id,
            "status": status,
            "followUp": follow_up,
            "understood": {"hard": hard, "soft": soft, "relaxable": relaxable},
        },
    )
