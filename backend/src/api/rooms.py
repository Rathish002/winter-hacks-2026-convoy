"""v2 room creation, joining, listing, and detail handlers (Cognito-authenticated)."""
from __future__ import annotations

import json
import os
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from converge_common import models, store

import app
import groups
import validation

lam = boto3.client("lambda")
IST = timezone(timedelta(hours=5, minutes=30))


def _get_raw(pk_val: str, sk_val: str) -> dict[str, Any] | None:
    item = store.table().get_item(Key={"PK": pk_val, "SK": sk_val}).get("Item")
    return app.normalize_ddb(item) if item else None


def _put_raw(pk_val: str, sk_val: str, data: dict[str, Any], condition: str | None = None) -> None:
    item = {"PK": pk_val, "SK": sk_val, **store.to_ddb(data)}
    kwargs: dict[str, Any] = {"Item": item}
    if condition:
        kwargs["ConditionExpression"] = condition
    store.table().put_item(**kwargs)


def _query_raw(pk_val: str, sk_prefix: str) -> list[dict[str, Any]]:
    res = store.table().query(
        KeyConditionExpression=Key("PK").eq(pk_val) & Key("SK").begins_with(sk_prefix)
    )
    return [app.normalize_ddb(i) for i in res.get("Items", [])]


def caller_from_event(event: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        return None, app.err(401, "unauthorized")
    email = claims.get("email")
    email_str = str(email).strip() if isinstance(email, str) and email.strip() else None
    raw_name = claims.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raw_name = email_str.split("@", 1)[0] if email_str and "@" in email_str else "Friend"
    return {"sub": sub.strip(), "email": email_str, "name": raw_name.strip()[:40] or "Friend"}, None


def _parse_ist_date(value: object, field: str) -> tuple[date, int]:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a YYYY-MM-DD date")
    try:
        d = date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"invalid date for {field}; expected YYYY-MM-DD") from exc
    epoch = int(datetime(d.year, d.month, d.day, tzinfo=IST).timestamp())
    return d, epoch


def _reserve_room_code(group_id: str, now: int) -> str:
    for _ in range(12):
        code = "".join(secrets.choice(models.ROOM_CODE_ALPHABET) for _ in range(models.ROOM_CODE_LENGTH))
        try:
            _put_raw(
                models.pk_room_code(code),
                models.SK.META,
                {"groupId": group_id, "createdAt": now},
                condition="attribute_not_exists(PK)",
            )
            return code
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    raise RuntimeError("could not allocate unique room code")


def _unique_member_id(name: str, existing_ids: set[str]) -> str:
    base = validation.slugify_member_id(name) or "member"
    if base not in existing_ids:
        return base
    suffix = 2
    while True:
        tag = f"-{suffix}"
        candidate = f"{base[: 30 - len(tag)]}{tag}"
        if candidate not in existing_ids:
            return candidate
        suffix += 1


def _trigger_interview(group_id: str, member_id: str) -> None:
    agent_fn = os.environ.get("AGENT_FUNCTION_NAME", "")
    if not agent_fn:
        return
    try:
        lam.invoke(
            FunctionName=agent_fn,
            InvocationType="Event",
            Payload=json.dumps({"mode": "interview", "groupId": group_id, "memberId": member_id}),
        )
    except Exception:
        pass


def _join_member(
    group: dict[str, Any],
    caller: dict[str, Any],
    *,
    is_organiser: bool = False,
) -> tuple[str, dict[str, Any] | None]:
    group_id = group["groupId"]
    sub = caller["sub"]

    existing_ref = _get_raw(models.pk_user(sub), models.sk_user_room(group_id))
    if existing_ref and isinstance(existing_ref.get("memberId"), str):
        return existing_ref["memberId"], None

    if group.get("chatPhase") != "INTERVIEW":
        return "", app.err(409, "room has already started planning and is closed to new members")

    existing_members = app.query_prefix(group_id, "MEMBER#")
    if len(existing_members) >= models.MAX_MEMBERS:
        return "", app.err(409, f"room is full (max {models.MAX_MEMBERS} members)")

    existing_ids = {str(m["memberId"]) for m in existing_members if m.get("memberId")}
    member_id = _unique_member_id(caller["name"], existing_ids)
    now = store.now()

    member = {
        "memberId": member_id,
        "name": caller["name"],
        "email": caller["email"],
        "origin": None,
        "budget": int(group.get("budgetPerPerson") or 5000),
        "hard": {"modes": list(models.MODES), "noOvernight": False},
        "soft": {"weights": {"cost": 34, "time": 33, "comfort": 33}},
        "relaxable": [],
        "userSub": sub,
        "status": "INTERVIEWING",
        "version": now,
    }
    app.put_item(group_id, models.SK.member(member_id), member)
    _put_raw(
        models.pk_user(sub),
        models.sk_user_room(group_id),
        {
            "groupId": group_id,
            "memberId": member_id,
            "name": group["name"],
            "roomCode": group["roomCode"],
            "joinedAt": now,
        },
    )

    if caller["email"]:
        groups.subscribe_email(caller["email"], group_id, audience=member_id)
        if is_organiser:
            groups.subscribe_email(caller["email"], group_id, audience="organiser")

    _trigger_interview(group_id, member_id)
    return member_id, None


def create_room(event: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    caller, auth_err = caller_from_event(event)
    if auth_err or not caller:
        return auth_err or app.err(401, "unauthorized")

    raw_name = body.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        return app.err(400, "missing name")

    destination = body.get("destination", "GOA")
    if destination != "GOA":
        return app.err(400, "destination must be GOA")

    try:
        start_date, start_epoch = _parse_ist_date(body.get("tripStart"), "tripStart")
        end_date, end_epoch = _parse_ist_date(body.get("tripEnd"), "tripEnd")
        today_ist = datetime.now(IST).date()
        if start_date < today_ist or end_date < today_ist:
            return app.err(400, "trip dates must be today or in the future")
        if end_date < start_date:
            return app.err(400, "tripEnd must be on or after tripStart")
        if (end_date - start_date).days > models.TRIP_DAYS_MAX:
            return app.err(400, f"trip length cannot exceed {models.TRIP_DAYS_MAX} days")
        budget = validation.validate_int(
            body.get("budgetPerPerson"), "budgetPerPerson", 1, validation.MAX_BUDGET
        )
    except ValueError as exc:
        return app.err(400, str(exc))

    now = store.now()
    group_id = uuid.uuid4().hex[:8]
    room_code = _reserve_room_code(group_id, now)

    rc = event.get("requestContext") or {}
    domain = rc.get("domainName")
    stage = rc.get("stage")
    api_base_url = f"https://{domain}/{stage}" if domain and stage else ""

    meta = {
        "groupId": group_id,
        "name": raw_name.strip()[:80],
        "destination": "GOA",
        "event": "",
        "roomCode": room_code,
        "tripStartEpoch": start_epoch,
        "tripEndEpoch": end_epoch,
        "budgetPerPerson": budget,
        "chatPhase": "INTERVIEW",
        "currentProposal": None,
        "organiserSub": caller["sub"],
        "organiserEmail": caller["email"],
        "organiserName": caller["name"],
        "arriveFromEpoch": start_epoch,
        "arriveToEpoch": end_epoch,
        "meetupTargetEpoch": end_epoch,
        "quorum": 0,
        "deadlineEpoch": None,
        "apiBaseUrl": api_base_url,
        "frontendUrl": "",
        "status": "COLLECTING",
        "currentPlanSet": None,
        "lockedChoice": None,
        "createdAt": now,
    }
    app.put_item(group_id, models.SK.META, meta)
    _join_member(meta, caller, is_organiser=True)
    return app.resp(201, {"groupId": group_id, "roomCode": room_code})


def join_room(event: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    caller, auth_err = caller_from_event(event)
    if auth_err or not caller:
        return auth_err or app.err(401, "unauthorized")

    code = str(body.get("roomCode") or "").strip().upper()
    if not models.is_room_code(code):
        return app.err(404, "unknown room code")

    code_item = _get_raw(models.pk_room_code(code), models.SK.META)
    if not code_item or not code_item.get("groupId"):
        return app.err(404, "unknown room code")

    group = app.get_item(code_item["groupId"], models.SK.META)
    if not group or not group.get("roomCode"):
        return app.err(404, "unknown room code")

    member_id, join_err = _join_member(group, caller, is_organiser=False)
    if join_err:
        return join_err
    return app.resp(200, {"groupId": group["groupId"], "memberId": member_id})


def my_rooms(event: dict[str, Any]) -> dict[str, Any]:
    caller, auth_err = caller_from_event(event)
    if auth_err or not caller:
        return auth_err or app.err(401, "unauthorized")

    refs = _query_raw(models.pk_user(caller["sub"]), "ROOM#")
    rooms_out: list[dict[str, Any]] = []
    for ref in refs:
        gid = ref.get("groupId")
        if not gid:
            continue
        meta = app.get_item(gid, models.SK.META)
        if not meta or not meta.get("roomCode"):
            continue
        rooms_out.append(
            {
                "groupId": gid,
                "name": meta["name"],
                "roomCode": meta["roomCode"],
                "chatPhase": meta.get("chatPhase", "INTERVIEW"),
                "memberId": ref.get("memberId"),
            }
        )
    return app.resp(200, {"rooms": rooms_out})


def get_room(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    caller, auth_err = caller_from_event(event)
    if auth_err or not caller:
        return auth_err or app.err(401, "unauthorized")

    group = app.get_item(group_id, models.SK.META)
    if not group or not group.get("roomCode"):
        return app.err(404, "room not found")

    user_ref = _get_raw(models.pk_user(caller["sub"]), models.sk_user_room(group_id))
    member_items = app.query_prefix(group_id, "MEMBER#")
    caller_member = next((m for m in member_items if m.get("userSub") == caller["sub"]), None)
    if not user_ref and not caller_member:
        return app.err(403, "you are not a member of this room")

    me_id = (user_ref or {}).get("memberId") or (caller_member or {}).get("memberId") or ""
    current_proposal = group.get("currentProposal")
    finalize_items = app.query_prefix(group_id, "FINALIZE#")
    finalized_ids = {
        f["SK"].split("#", 1)[1]
        for f in finalize_items
        if current_proposal and f.get("proposal") == current_proposal
    }

    members = [
        {
            "memberId": m.get("memberId"),
            "name": m.get("name"),
            "origin": m.get("origin"),
            "status": m.get("status"),
            "version": m.get("version"),
            "finalized": m.get("memberId") in finalized_ids,
        }
        for m in member_items
    ]

    group_view = {
        "groupId": group["groupId"],
        "name": group["name"],
        "destination": group.get("destination", "GOA"),
        "event": group.get("event", ""),
        "arriveFromEpoch": group["arriveFromEpoch"],
        "arriveToEpoch": group["arriveToEpoch"],
        "meetupTargetEpoch": group["meetupTargetEpoch"],
        "quorum": group.get("quorum", 0),
        "deadlineEpoch": group.get("deadlineEpoch"),
        "status": group["status"],
        "organiserName": group.get("organiserName", ""),
        "currentPlanSet": group.get("currentPlanSet"),
        "lockedChoice": group.get("lockedChoice"),
        "createdAt": group["createdAt"],
    }

    return app.resp(
        200,
        {
            "group": group_view,
            "roomCode": group["roomCode"],
            "tripStartEpoch": group["tripStartEpoch"],
            "tripEndEpoch": group["tripEndEpoch"],
            "budgetPerPerson": group["budgetPerPerson"],
            "chatPhase": group.get("chatPhase", "INTERVIEW"),
            "currentProposal": current_proposal,
            "members": members,
            "me": me_id,
        },
    )
