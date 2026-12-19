"""Group creation and retrieval handlers."""
from __future__ import annotations

import json
import os
import secrets
import uuid
from typing import Any

import boto3
from botocore.exceptions import ClientError
from converge_common import models, store

import app
import validation

sns = boto3.client("sns")


def _union(a: list, b: list) -> list:
    return a + [x for x in b if x not in a]


def subscribe_email(email: str | None, group_id: str, audience: str = "group") -> None:
    """Subscribe an email address to the group's SNS alert filter if configured.

    SNS keeps ONE subscription per (topic, email). When the address is already subscribed with a
    different filter (organiser who is also a traveller, or the same person in two groups), we merge
    the filters instead of failing. Verified on a live topic (19 Dec): subscribe() without Attributes
    returns the existing ARN even while it is pending confirmation, and set_subscription_attributes
    works on pending subscriptions. Alerts are best effort: an SNS error never fails the API call.
    """
    topic = os.environ.get("ALERTS_TOPIC_ARN", "")
    if not email or not topic:
        return
    audiences = ["group"] if audience == "group" else ["group", audience]
    policy = {"groupId": [group_id], "audience": audiences}
    try:
        sns.subscribe(
            TopicArn=topic,
            Protocol="email",
            Endpoint=email,
            ReturnSubscriptionArn=True,
            Attributes={"FilterPolicy": json.dumps(policy)},
        )
        return
    except ClientError as e:
        if "already exists" not in str(e):
            print(json.dumps({"level": "WARN", "msg": "sns subscribe failed", "groupId": group_id,
                              "code": e.response.get("Error", {}).get("Code")}))
            return
    try:
        arn = sns.subscribe(TopicArn=topic, Protocol="email", Endpoint=email,
                            ReturnSubscriptionArn=True)["SubscriptionArn"]
        attrs = sns.get_subscription_attributes(SubscriptionArn=arn).get("Attributes", {})
        current = json.loads(attrs.get("FilterPolicy") or "{}")
        merged = {
            "groupId": _union(current.get("groupId", []), policy["groupId"]),
            "audience": _union(current.get("audience", []), policy["audience"]),
        }
        sns.set_subscription_attributes(SubscriptionArn=arn, AttributeName="FilterPolicy",
                                        AttributeValue=json.dumps(merged))
    except ClientError as e:
        print(json.dumps({"level": "WARN", "msg": "sns filter merge failed", "groupId": group_id,
                          "code": e.response.get("Error", {}).get("Code")}))


def create_group(event: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    for field in ("name", "arriveFrom", "arriveTo", "organiserEmail", "organiserName", "frontendUrl"):
        val = body.get(field)
        if not isinstance(val, str) or not val.strip():
            return app.err(400, f"missing {field}")

    destination = body.get("destination", "GOA")
    if destination != "GOA":
        return app.err(400, "destination must be GOA")

    try:
        arrive_from = validation.parse_iso_epoch(body["arriveFrom"], "arriveFrom")
        arrive_to = validation.parse_iso_epoch(body["arriveTo"], "arriveTo")
        if arrive_to <= arrive_from:
            return app.err(400, "arriveTo must be after arriveFrom")
        if arrive_to - arrive_from > validation.MAX_WINDOW_SEC:
            return app.err(400, "arrival window cannot exceed 10 days")
        meetup_target = (
            validation.parse_iso_epoch(body["meetupTarget"], "meetupTarget")
            if body.get("meetupTarget")
            else arrive_to
        )
        deadline = (
            validation.parse_iso_epoch(body["deadline"], "deadline")
            if body.get("deadline")
            else None
        )
        organiser_email = validation.validate_email(body["organiserEmail"], "organiserEmail")
        frontend_url = validation.validate_url(body["frontendUrl"], "frontendUrl")
        quorum_raw = body.get("quorum", 0)
        quorum = validation.validate_int(0 if quorum_raw is None else quorum_raw, "quorum", 0, models.MAX_MEMBERS)
    except ValueError as exc:
        return app.err(400, str(exc))

    group_id = uuid.uuid4().hex[:8]
    invite_token = secrets.token_urlsafe(16)
    rc = event.get("requestContext") or {}
    domain = rc.get("domainName")
    stage = rc.get("stage")
    api_base_url = f"https://{domain}/{stage}" if domain and stage else ""

    meta = {
        "groupId": group_id,
        "name": body["name"].strip()[:80],
        "destination": destination,
        "event": str(body.get("event") or "")[:200],
        "arriveFromEpoch": arrive_from,
        "arriveToEpoch": arrive_to,
        "meetupTargetEpoch": meetup_target,
        "quorum": quorum,
        "deadlineEpoch": deadline,
        "organiserEmail": organiser_email,
        "organiserName": body["organiserName"].strip()[:40],
        "inviteToken": invite_token,
        "apiBaseUrl": api_base_url,
        "frontendUrl": frontend_url,
        "status": "COLLECTING",
        "currentPlanSet": None,
        "lockedChoice": None,
        "createdAt": store.now(),
    }
    app.put_item(group_id, models.SK.META, meta)
    subscribe_email(organiser_email, group_id, audience="organiser")

    invite_url = f"{frontend_url}/g/{group_id}?t={invite_token}"
    return app.resp(201, {"groupId": group_id, "inviteToken": invite_token, "inviteUrl": invite_url})


def get_group(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    member_items = app.query_prefix(group_id, "MEMBER#")
    members = [
        {
            "memberId": m.get("memberId"),
            "name": m.get("name"),
            "origin": m.get("origin"),
            "status": m.get("status"),
            "version": m.get("version"),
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
    return app.resp(200, {"group": group_view, "members": members})
