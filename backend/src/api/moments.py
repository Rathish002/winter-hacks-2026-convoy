"""Moments feed (CONTRACTS.md §9.3): list, presigned photo upload, post a manual moment."""
from __future__ import annotations

import os
import re
import uuid
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from converge_common import models, store

import app

MOMENT_ID_RE = re.compile(r"^[a-f0-9]{12}$")

_s3 = None


def s3():
    """Regional, SigV4, virtual-hosted client: presigned URLs must point at the bucket's own region for browser CORS."""
    global _s3
    if _s3 is None:
        region = os.environ.get("AWS_REGION", "ap-south-1")
        _s3 = boto3.client("s3", region_name=region,
                           config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
    return _s3


def bucket() -> str:
    return os.environ["MOMENTS_BUCKET"]


def _caller_sub(event: dict[str, Any]) -> str | None:
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    if isinstance(claims.get("sub"), str) and claims["sub"].strip():
        return claims["sub"].strip()
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    return app._bearer_sub(headers)


def _member_for_post(event: dict[str, Any], group: dict[str, Any], group_id: str, member_id: Any):
    """(member, error). In a room the caller may only post as themselves; v1 invite-token groups trust the token."""
    if not isinstance(member_id, str) or not member_id:
        return None, app.err(400, "memberId is required")
    member = app.get_item(group_id, models.SK.member(member_id))
    if not member:
        return None, app.err(404, "unknown member")
    if group.get("roomCode") and not group.get("inviteToken"):
        if member.get("userSub") != _caller_sub(event):
            return None, app.err(403, "you can only post as yourself")
    return member, None


def _photo_url(key: str | None) -> str | None:
    if not key:
        return None
    try:
        return s3().generate_presigned_url("get_object", Params={"Bucket": bucket(), "Key": key},
                                           ExpiresIn=models.MOMENT_PHOTO_URL_EXPIRES_S)
    except Exception:                                   # noqa: BLE001 - a broken photo link must not hide the feed
        return None


def to_view(item: dict[str, Any]) -> dict[str, Any]:
    """Stored item -> Moment (every contract field present, photoUrl freshly signed)."""
    return {
        "momentId": item["momentId"], "memberId": item["memberId"], "name": item.get("name", item["memberId"]),
        "source": item.get("source", "member"), "text": item.get("text", ""), "stop": item.get("stop"),
        "ts": int(item["ts"]), "photoKey": item.get("photoKey"), "photoUrl": _photo_url(item.get("photoKey")),
        "event": item.get("event"),
    }


def get_moments(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    _group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err
    items = app.query_prefix(group_id, "MOMENT#", descending=True, limit=models.MOMENT_FEED_LIMIT)
    return app.resp(200, {"moments": [to_view(i) for i in items]})


def create_upload(event: dict[str, Any], group_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Presigned POST, not PUT: only a POST policy makes S3 itself enforce the type and the 5 MB limit."""
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err
    _member, m_err = _member_for_post(event, group, group_id, body.get("memberId"))
    if m_err:
        return m_err
    content_type = body.get("contentType")
    if content_type not in models.MOMENT_IMAGE_TYPES:
        return app.err(400, "contentType must be image/jpeg or image/png")

    moment_id = uuid.uuid4().hex[:12]
    key = models.moment_photo_key(group_id, moment_id, content_type)
    upload = s3().generate_presigned_post(
        Bucket=bucket(), Key=key,
        Fields={"Content-Type": content_type},
        Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, models.MOMENT_MAX_BYTES]],
        ExpiresIn=models.MOMENT_UPLOAD_EXPIRES_S,
    )
    return app.resp(200, {"momentId": moment_id, "photoKey": key, "upload": upload,
                          "maxBytes": models.MOMENT_MAX_BYTES, "expiresIn": models.MOMENT_UPLOAD_EXPIRES_S})


def post_moment(event: dict[str, Any], group_id: str, body: dict[str, Any]) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err
    member, m_err = _member_for_post(event, group, group_id, body.get("memberId"))
    if m_err:
        return m_err

    text = body.get("text", "")
    if not isinstance(text, str):
        return app.err(400, "text must be a string")
    text = text.strip()
    if len(text) > models.MOMENT_TEXT_MAX:
        return app.err(400, f"text must be at most {models.MOMENT_TEXT_MAX} characters")
    stop = body.get("stop")
    if stop is not None:
        if not isinstance(stop, str) or len(stop.strip()) > models.MOMENT_STOP_MAX:
            return app.err(400, f"stop must be a string of at most {models.MOMENT_STOP_MAX} characters")
        stop = stop.strip() or None

    photo_key = body.get("photoKey")
    moment_id = body.get("momentId")
    if photo_key is not None:
        # the key must be exactly the one /upload issued for this moment, and the upload must have happened
        if not isinstance(moment_id, str) or not MOMENT_ID_RE.match(moment_id):
            return app.err(400, "momentId from /moments/upload is required with a photo")
        allowed = {models.moment_photo_key(group_id, moment_id, ct) for ct in models.MOMENT_IMAGE_TYPES}
        if photo_key not in allowed:
            return app.err(400, "photoKey does not match this moment")
        try:
            s3().head_object(Bucket=bucket(), Key=photo_key)
        except ClientError:
            return app.err(400, "photo was not uploaded")
    elif not text:
        return app.err(400, "write a note or add a photo")
    if not isinstance(moment_id, str) or not MOMENT_ID_RE.match(moment_id):
        moment_id = uuid.uuid4().hex[:12]

    ts = store.now()
    item = {"momentId": moment_id, "memberId": member["memberId"], "name": member.get("name", member["memberId"]),
            "source": "member", "text": text, "stop": stop, "ts": ts, "photoKey": photo_key, "event": None}
    try:
        app.put_item(group_id, models.moment_sk(ts, moment_id), {k: v for k, v in item.items() if v is not None},
                     ttl_days=models.TTL_DAYS["MOMENT"], condition="attribute_not_exists(PK)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return app.err(409, "moment already posted")
        raise
    return app.resp(201, to_view(item))
