"""Converge REST API router and shared DynamoDB / JSON helpers."""
from __future__ import annotations

import base64
import json
import secrets
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Key
from converge_common import store

CORS_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type,X-Invite-Token,Authorization",
    "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
}


def _decimal_to_num(d: Decimal) -> int | float:
    return int(d) if d == d.to_integral_value() else float(d)


def normalize_ddb(obj: Any) -> Any:
    """Recursively convert DynamoDB Decimals to int (if whole) or float."""
    if isinstance(obj, Decimal):
        return _decimal_to_num(obj)
    if isinstance(obj, list):
        return [normalize_ddb(x) for x in obj]
    if isinstance(obj, dict):
        return {k: normalize_ddb(v) for k, v in obj.items()}
    return obj


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return _decimal_to_num(obj)
    return str(obj)


def resp(code: int, body: Any, headers: dict[str, str] | None = None) -> dict[str, Any]:
    hdrs = {**CORS_HEADERS, **(headers or {})}
    return {
        "statusCode": code,
        "headers": hdrs,
        "body": body if isinstance(body, str) else json.dumps(body, default=_json_default),
    }


def err(code: int, message: str, details: Any = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"error": message}
    if details is not None:
        payload["details"] = details
    return resp(code, payload)


def get_item(group_id: str, sk: str) -> dict[str, Any] | None:
    item = store.table().get_item(Key={"PK": store.pk(group_id), "SK": sk}).get("Item")
    return normalize_ddb(item) if item else None


def put_item(group_id: str, sk: str, data: dict[str, Any], ttl_days: int | None = None, condition: str | None = None) -> None:
    item = {"PK": store.pk(group_id), "SK": sk, **store.to_ddb(data)}
    if ttl_days:
        item["ttl"] = store.now() + ttl_days * 86400
    kwargs: dict[str, Any] = {"Item": item}
    if condition:
        kwargs["ConditionExpression"] = condition
    store.table().put_item(**kwargs)


def query_prefix(group_id: str, prefix: str, *, descending: bool = False, limit: int | None = None) -> list[dict[str, Any]]:
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(store.pk(group_id)) & Key("SK").begins_with(prefix),
        "ScanIndexForward": not descending,
    }
    if limit is not None:
        kwargs["Limit"] = limit
    items: list[dict[str, Any]] = []
    while True:
        res = store.table().query(**kwargs)
        items.extend(normalize_ddb(i) for i in res.get("Items", []))
        if limit is not None or "LastEvaluatedKey" not in res:
            break
        kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]
    return items


def strip_keys(item: dict[str, Any], *extra: str) -> dict[str, Any]:
    drop = {"PK", "SK", "ttl", *extra}
    return {k: v for k, v in item.items() if k not in drop}


def _bearer_sub(raw_headers: dict[str, Any]) -> str | None:
    auth_hdr = raw_headers.get("authorization")
    if not isinstance(auth_hdr, str) or not auth_hdr.lower().startswith("bearer "):
        return None
    token = auth_hdr.split(" ", 1)[1].strip()
    parts = token.split(".")
    if len(parts) < 2:
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        sub = claims.get("sub")
        return sub.strip() if isinstance(sub, str) and sub.strip() else None
    except Exception:
        return None


def authorise(event: dict[str, Any], group_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Validate X-Invite-Token (v1 groups) or Cognito room membership (v2 rooms)."""
    raw_headers = event.get("headers") or {}
    lower_headers = {str(k).lower(): v for k, v in raw_headers.items()}
    group = get_item(group_id, "META")
    if not group:
        return None, err(403, "invalid invite token")

    if group.get("roomCode") and not group.get("inviteToken"):
        claims_sub = (((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}).get("sub")
        sub = str(claims_sub).strip() if isinstance(claims_sub, str) and claims_sub.strip() else _bearer_sub(lower_headers)
        if not sub:
            return None, err(403, "missing room credentials")
        members = query_prefix(group_id, "MEMBER#")
        if any(m.get("userSub") == sub for m in members):
            return group, None
        return None, err(403, "you are not a member of this room")

    token = lower_headers.get("x-invite-token")
    if not isinstance(token, str) or not token:
        return None, err(403, "invalid invite token")
    if not secrets.compare_digest(token, str(group.get("inviteToken", ""))):
        return None, err(403, "invalid invite token")
    return group, None


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    import chat
    import groups
    import members
    import moments
    import planning
    import rooms
    import travel
    import voting

    method = event.get("httpMethod", "")
    if method == "OPTIONS":
        return {"statusCode": 204, "headers": CORS_HEADERS, "body": ""}
    resource = event.get("resource", "")
    p = event.get("pathParameters") or {}

    body: dict[str, Any] = {}
    if event.get("body"):
        try:
            parsed = json.loads(event["body"])
        except json.JSONDecodeError:
            return err(400, "invalid JSON")
        if not isinstance(parsed, dict):
            return err(400, "JSON body must be an object")
        body = parsed

    routes = {
        ("POST", "/groups"): lambda: groups.create_group(event, body),
        ("GET", "/groups/{groupId}"): lambda: groups.get_group(event, p["groupId"]),
        ("POST", "/groups/{groupId}/members"): lambda: members.submit_member(event, p["groupId"], body),
        ("POST", "/groups/{groupId}/plan"): lambda: planning.start_planning(event, p["groupId"]),
        ("GET", "/groups/{groupId}/plans"): lambda: planning.get_plans(event, p["groupId"]),
        ("POST", "/groups/{groupId}/votes"): lambda: voting.vote(event, p["groupId"], body),
        ("PUT", "/groups/{groupId}/journeys/{memberId}"): lambda: travel.record_booking(event, p["groupId"], p["memberId"], body),
        ("POST", "/groups/{groupId}/journeys/{memberId}/signals"): lambda: travel.add_signal(event, p["groupId"], p["memberId"], body),
        ("GET", "/groups/{groupId}/live"): lambda: travel.get_live(event, p["groupId"]),
        ("POST", "/groups/{groupId}/proposals/{proposalId}/respond"): lambda: travel.respond_proposal(event, p["groupId"], p["proposalId"], body),
        ("GET", "/confirm"): lambda: travel.confirm(event),
        ("GET", "/groups/{groupId}/moments"): lambda: moments.get_moments(event, p["groupId"]),
        ("POST", "/groups/{groupId}/moments/upload"): lambda: moments.create_upload(event, p["groupId"], body),
        ("POST", "/groups/{groupId}/moments"): lambda: moments.post_moment(event, p["groupId"], body),
        ("POST", "/rooms"): lambda: rooms.create_room(event, body),
        ("POST", "/rooms/join"): lambda: rooms.join_room(event, body),
        ("GET", "/me/rooms"): lambda: rooms.my_rooms(event),
        ("GET", "/rooms/{groupId}"): lambda: rooms.get_room(event, p["groupId"]),
        ("GET", "/rooms/{groupId}/messages"): lambda: chat.get_messages(event, p["groupId"]),
        ("POST", "/rooms/{groupId}/messages"): lambda: chat.post_message(event, p["groupId"], body),
        ("POST", "/rooms/{groupId}/finalize"): lambda: chat.finalize_room(event, p["groupId"]),
    }
    fn = routes.get((method, resource))
    return fn() if fn else err(404, "not found")
