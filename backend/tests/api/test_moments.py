"""Moments feed API (CONTRACTS.md §9.3): presigned POST limits, photo check, room ownership, feed order."""
from __future__ import annotations

import json

import boto3
import pytest

import app
import moments
from converge_common import models, store

GID = "momentsg1"
BUCKET = "converge-test-moments"


@pytest.fixture
def room(ddb_table, monkeypatch):
    """A v2 room with Rohan (sub-r) and Sana (sub-s), and a moto moments bucket."""
    monkeypatch.setenv("MOMENTS_BUCKET", BUCKET)
    monkeypatch.setattr(moments, "_s3", None)
    boto3.client("s3", region_name="ap-south-1").create_bucket(
        Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    store.put(GID, models.SK.META, {"groupId": GID, "roomCode": "K7M2QX", "name": "Goa"})
    for mid, name, sub in (("rohan", "Rohan", "sub-r"), ("sana", "Sana", "sub-s")):
        store.put(GID, models.SK.member(mid), {"memberId": mid, "name": name, "userSub": sub, "status": "SUBMITTED"})
    return GID


def _ev(method, resource, *, sub="sub-r", body=None):
    return {"httpMethod": method, "resource": resource, "pathParameters": {"groupId": GID}, "headers": {},
            "body": json.dumps(body) if body is not None else None,
            "requestContext": {"authorizer": {"claims": {"sub": sub}}}}


def _call(method, resource, **kw):
    res = app.handler(_ev(method, resource, **kw), None)
    return res["statusCode"], json.loads(res["body"]) if res.get("body") else None


def test_text_moment_round_trip_newest_first(room):
    code, first = _call("POST", "/groups/{groupId}/moments", body={"memberId": "rohan", "text": "On board!",
                                                                    "stop": "New Delhi"})
    assert code == 201 and first["source"] == "member" and first["stop"] == "New Delhi"
    assert set(first) == {"momentId", "memberId", "name", "source", "text", "stop", "ts", "photoKey", "photoUrl", "event"}
    store.put(GID, models.moment_sk(first["ts"] + 60, "auto00000001"),
              {"momentId": "auto00000001", "memberId": "rohan", "name": "Rohan", "source": "converge",
               "text": "Rohan passed Kota, on time", "ts": first["ts"] + 60, "event": "hub", "stop": "Kota"})
    code, feed = _call("GET", "/groups/{groupId}/moments")
    assert code == 200
    assert [m["momentId"] for m in feed["moments"]] == ["auto00000001", first["momentId"]]
    assert feed["moments"][0]["photoUrl"] is None and feed["moments"][0]["event"] == "hub"


def test_text_rules(room):
    assert _call("POST", "/groups/{groupId}/moments", body={"memberId": "rohan", "text": ""})[0] == 400
    assert _call("POST", "/groups/{groupId}/moments", body={"memberId": "rohan", "text": "x" * 141})[0] == 400
    assert _call("POST", "/groups/{groupId}/moments", body={"memberId": "rohan", "text": "hi", "stop": "y" * 61})[0] == 400


def test_room_member_can_only_post_as_themselves(room):
    assert _call("POST", "/groups/{groupId}/moments", sub="sub-s", body={"memberId": "rohan", "text": "hi"})[0] == 403
    assert _call("POST", "/groups/{groupId}/moments/upload", sub="sub-s",
                 body={"memberId": "rohan", "contentType": "image/png"})[0] == 403
    assert _call("GET", "/groups/{groupId}/moments", sub="stranger")[0] == 403


def test_upload_presigned_post_enforces_type_and_size(room):
    assert _call("POST", "/groups/{groupId}/moments/upload",
                 body={"memberId": "rohan", "contentType": "image/gif"})[0] == 400
    code, up = _call("POST", "/groups/{groupId}/moments/upload", body={"memberId": "rohan", "contentType": "image/jpeg"})
    assert code == 200
    assert up["photoKey"] == f"moments/{GID}/{up['momentId']}.jpg"
    assert up["maxBytes"] == 5 * 1024 * 1024 and up["upload"]["fields"]["key"] == up["photoKey"]
    policy = json.loads(__import__("base64").b64decode(up["upload"]["fields"]["policy"]))
    conds = policy["conditions"]
    assert ["content-length-range", 1, 5 * 1024 * 1024] in conds
    assert {"Content-Type": "image/jpeg"} in conds


def test_photo_moment_requires_the_uploaded_object(room):
    _, up = _call("POST", "/groups/{groupId}/moments/upload", body={"memberId": "rohan", "contentType": "image/png"})
    body = {"memberId": "rohan", "text": "", "momentId": up["momentId"], "photoKey": up["photoKey"]}
    assert _call("POST", "/groups/{groupId}/moments", body=body)[0] == 400          # not uploaded yet
    bad = {**body, "photoKey": f"moments/{GID}/other0000000.png"}
    assert _call("POST", "/groups/{groupId}/moments", body=bad)[0] == 400           # key not issued for this moment

    boto3.client("s3", region_name="ap-south-1").put_object(Bucket=BUCKET, Key=up["photoKey"], Body=b"\x89PNG")
    code, m = _call("POST", "/groups/{groupId}/moments", body=body)
    assert code == 201 and m["photoKey"] == up["photoKey"] and m["photoUrl"].startswith("https://")
