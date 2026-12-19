"""v2 room chat message and finalize endpoints (Cognito-authenticated)."""
from __future__ import annotations

import json
import os
import secrets
import time
from typing import Any

import boto3
from converge_common import models, store

import app
import rooms
import voting

lam = boto3.client("lambda")
_last_ms = 0


def _next_msg_id() -> tuple[str, int]:
    """Return a monotonic (<13-digit ms>-<rand4>, ts_sec) pair so messages sort strictly in order."""
    global _last_ms
    now_ms = int(time.time() * 1000)
    _last_ms = max(now_ms, _last_ms + 1)
    return models.new_msg_id(_last_ms, secrets.token_hex(2)), _last_ms // 1000


def _authorize_room_member(
    event: dict[str, Any], group_id: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, str, dict[str, Any] | None]:
    caller, auth_err = rooms.caller_from_event(event)
    if auth_err or not caller:
        return None, None, None, "", auth_err or app.err(401, "unauthorized")

    group = app.get_item(group_id, models.SK.META)
    if not group or not group.get("roomCode"):
        return None, None, None, "", app.err(404, "room not found")

    user_ref = rooms._get_raw(models.pk_user(caller["sub"]), models.sk_user_room(group_id))
    member_items = app.query_prefix(group_id, "MEMBER#")
    caller_member = next((m for m in member_items if m.get("userSub") == caller["sub"]), None)
    if not user_ref and not caller_member:
        return None, None, None, "", app.err(403, "you are not a member of this room")

    me_id = (user_ref or {}).get("memberId") or (caller_member or {}).get("memberId") or ""
    if not caller_member and me_id:
        caller_member = next((m for m in member_items if m.get("memberId") == me_id), None)
    return group, caller, caller_member, str(me_id), None


def _trigger_agent(payload: dict[str, Any]) -> None:
    agent_fn = os.environ.get("AGENT_FUNCTION_NAME", "")
    if not agent_fn:
        return
    try:
        lam.invoke(
            FunctionName=agent_fn,
            InvocationType="Event",
            Payload=json.dumps(payload),
        )
    except Exception:
        pass


def get_messages(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    group, _caller, _member, me_id, err_resp = _authorize_room_member(event, group_id)
    if err_resp or not group:
        return err_resp or app.err(403, "forbidden")

    qs = event.get("queryStringParameters") or {}
    raw_channel = (qs.get("channel") or "group").strip()
    if raw_channel not in ("group", "private"):
        return app.err(400, "channel must be 'group' or 'private'")

    target_channel = "group" if raw_channel == "group" else models.private_channel(me_id)
    since = (qs.get("since") or "").strip()

    all_msgs = app.query_prefix(group_id, "MSG#", descending=False)
    filtered = [
        app.strip_keys(m)
        for m in all_msgs
        if m.get("channel") == target_channel and (not since or str(m.get("msgId", "")) > since)
    ]
    filtered.sort(key=lambda m: str(m.get("msgId", "")))
    return app.resp(
        200,
        {
            "messages": filtered[:100],
            "chatPhase": group.get("chatPhase", "INTERVIEW"),
        },
    )


def post_message(event: dict[str, Any], group_id: str, body: dict[str, Any]) -> dict[str, Any]:
    group, _caller, member, me_id, err_resp = _authorize_room_member(event, group_id)
    if err_resp or not group:
        return err_resp or app.err(403, "forbidden")

    raw_channel = body.get("channel")
    if raw_channel not in ("group", "private"):
        return app.err(400, "channel must be 'group' or 'private'")

    raw_text = body.get("text")
    if not isinstance(raw_text, str) or not raw_text.strip():
        return app.err(400, "text is required")
    text = raw_text.strip()
    if len(text) > models.CHAT_TEXT_MAX:
        return app.err(400, f"text must be at most {models.CHAT_TEXT_MAX} characters")

    chat_phase = group.get("chatPhase", "INTERVIEW")
    if raw_channel == "group" and chat_phase == "INTERVIEW":
        return app.err(409, "group chat opens after every member finishes their interview")

    target_channel = "group" if raw_channel == "group" else models.private_channel(me_id)
    msg_id, ts = _next_msg_id()
    msg = {
        "msgId": msg_id,
        "ts": ts,
        "channel": target_channel,
        "author": me_id,
        "kind": "text",
        "text": text,
        "data": None,
    }
    app.put_item(group_id, models.sk_msg(msg_id), msg, ttl_days=models.TTL_DAYS["MSG"])

    member_status = (member or {}).get("status")
    if raw_channel == "private" and member_status == "INTERVIEWING":
        _trigger_agent({"mode": "interview", "groupId": group_id, "memberId": me_id})
    else:
        _trigger_agent({"mode": "chat_turn", "groupId": group_id, "memberId": me_id, "msgId": msg_id})

    return app.resp(202, {"msgId": msg_id})


def finalize_room(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    group, _caller, _member, me_id, err_resp = _authorize_room_member(event, group_id)
    if err_resp or not group:
        return err_resp or app.err(403, "forbidden")

    proposal = group.get("currentProposal")
    if group.get("chatPhase") != "FINALIZING" or not isinstance(proposal, dict):
        return app.err(409, "room is not ready to finalize")

    app.put_item(
        group_id,
        models.sk_finalize(me_id),
        {"at": store.now(), "proposal": proposal},
    )

    members = app.query_prefix(group_id, "MEMBER#")
    member_ids = [str(m["memberId"]) for m in members if m.get("memberId")]
    member_id_set = set(member_ids)

    finalize_items = app.query_prefix(group_id, "FINALIZE#")
    finalized_set = {
        f["SK"].split("#", 1)[1]
        for f in finalize_items
        if f.get("proposal") == proposal and f["SK"].split("#", 1)[1] in member_id_set
    }
    finalized_by = [mid for mid in member_ids if mid in finalized_set]

    locked = False
    if member_id_set and finalized_set == member_id_set:
        choice = str(proposal.get("choice") or "")
        _did_lock, lock_err = voting.lock_room_on_finalize(group_id, group, choice)
        if lock_err is not None:
            return lock_err
        latest = app.get_item(group_id, models.SK.META)
        locked = bool(latest and latest.get("chatPhase") == "LOCKED")

    return app.resp(
        200,
        {
            "finalizedBy": finalized_by,
            "of": len(member_ids),
            "locked": locked,
        },
    )
