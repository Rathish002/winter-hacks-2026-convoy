"""Live trip routes: bookings, signals, live dashboard view, and proposal responses."""
from __future__ import annotations

import json
import math
import uuid
from typing import Any

import boto3
from botocore.exceptions import ClientError
from converge_common import models, store

import app
import validation

sfn = boto3.client("stepfunctions")

SIGNAL_TYPES = ("gps", "checkin", "official", "arrived", "cancelled")
CHECKIN_STATUSES = ("moving", "crawling", "stuck")


def record_booking(event: dict[str, Any], group_id: str, member_id: str, body: dict[str, Any]) -> dict[str, Any]:
    _group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    journey = app.get_item(group_id, models.SK.journey(member_id))
    if not journey:
        return app.err(404, "no journey for member")

    option_id = body.get("optionId")
    if not isinstance(option_id, str) or not option_id.strip():
        return app.err(400, "optionId is required")

    arrive_epoch = journey.get("scheduledArrive")
    if "arriveEpoch" in body and body["arriveEpoch"] is not None:
        try:
            arrive_epoch = validation.validate_int(body["arriveEpoch"], "arriveEpoch", 1, 2**32)
        except ValueError as exc:
            return app.err(400, str(exc))

    store.table().update_item(
        Key={"PK": store.pk(group_id), "SK": models.SK.journey(member_id)},
        UpdateExpression="SET bookedOptionId = :opt, scheduledArrive = :arr, #s = :st",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":opt": option_id.strip(),
            ":arr": store.to_ddb(arrive_epoch),
            ":st": "BOOKED",
        },
    )
    return app.resp(200, {"ok": True})


def add_signal(event: dict[str, Any], group_id: str, member_id: str, body: dict[str, Any]) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    if not app.get_item(group_id, models.SK.journey(member_id)):
        return app.err(404, "no journey for member")

    sig_type = body.get("type")
    if sig_type not in SIGNAL_TYPES:
        return app.err(400, f"type must be one of {SIGNAL_TYPES}")

    now = store.now()
    if body.get("ts") is None:
        ts = now
    else:
        if isinstance(body["ts"], bool) or not isinstance(body["ts"], int):
            return app.err(400, "ts must be an integer epoch")
        ts = body["ts"]
    if ts > now + 120 or ts < now - 86400:
        return app.err(400, "ts must be within the last 24 hours and not more than 120 s in the future")

    status = body.get("status")
    if sig_type == "checkin" or status is not None:
        if status not in CHECKIN_STATUSES:
            return app.err(400, f"status must be one of {CHECKIN_STATUSES}")

    delay_sec = body.get("delaySec")
    if delay_sec is not None:
        try:
            delay_sec = validation.validate_int(delay_sec, "delaySec", 0, validation.MAX_DELAY_SEC)
        except ValueError as exc:
            return app.err(400, str(exc))

    for coord in ("lat", "lon"):
        val = body.get(coord)
        if val is not None and (isinstance(val, bool) or not isinstance(val, (int, float))):
            return app.err(400, f"{coord} must be a number")

    source = sig_type if sig_type in ("gps", "checkin", "official") else "official"
    sig_data = {
        "type": sig_type,
        "ts": ts,
        "source": source,
        "status": status,
        "delaySec": delay_sec,
        "lat": body.get("lat"),
        "lon": body.get("lon"),
    }
    clean_sig = {k: v for k, v in sig_data.items() if v is not None}
    app.put_item(
        group_id,
        models.SK.signal(member_id, ts, uuid.uuid4().hex[:4]),
        clean_sig,
        ttl_days=models.TTL_DAYS["SIGNAL"],
    )

    if sig_type in ("arrived", "cancelled"):
        new_journey_status = "ARRIVED" if sig_type == "arrived" else "CANCELLED"
        store.table().update_item(
            Key={"PK": store.pk(group_id), "SK": models.SK.journey(member_id)},
            UpdateExpression="SET #s = :st",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":st": new_journey_status},
        )

    if sig_type in ("gps", "checkin", "official") and group["status"] == "LOCKED":
        try:
            store.table().update_item(
                Key={"PK": store.pk(group_id), "SK": models.SK.META},
                UpdateExpression="SET #s = :trav",
                ConditionExpression="#s = :locked",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":trav": "TRAVELLING", ":locked": "LOCKED"},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    return app.resp(202, {"ok": True})


def get_live(event: dict[str, Any], group_id: str) -> dict[str, Any]:
    group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    member_names = {m["memberId"]: m.get("name", m["memberId"]) for m in app.query_prefix(group_id, "MEMBER#")}
    journey_items = sorted(app.query_prefix(group_id, "JOURNEY#"), key=lambda j: j.get("scheduledArrive", 0))

    assess_items = app.query_prefix(group_id, "ASSESS#", descending=True, limit=1)
    per_member = (assess_items[0].get("perMember") or {}) if assess_items else {}

    alert_item = app.get_item(group_id, models.SK.ALERT)
    alert = (
        {"level": alert_item.get("level", "WATCH"), "sentAt": alert_item.get("sentAt", 0)}
        if alert_item
        else {"level": "WATCH", "sentAt": 0}
    )

    pending_proposal = None
    for p in app.query_prefix(group_id, "PROPOSAL#", descending=True):
        if p.get("status") == "PENDING":
            pid = p.get("proposalId") or p["SK"].split("#", 1)[1]
            pending_proposal = {
                "proposalId": pid,
                "type": p.get("type"),
                "member": p.get("member"),
                "option": p.get("option"),
                "newTargetEpoch": p.get("newTargetEpoch"),
                "status": p["status"],
                "confirmId": p.get("confirmId"),
                "message": p.get("message"),
                "createdAt": p.get("createdAt", 0),
                # v1.1 (§7.3): absent on old proposals -> defaults.
                "alternatives": p.get("alternatives"),
                "chosenIndex": p.get("chosenIndex"),
            }
            break

    journeys: list[dict[str, Any]] = []
    for j in journey_items:
        mid = j["memberId"]
        est = j.get("estimator")
        estimate = None
        if isinstance(est, dict):
            estimate = {
                "delayMin": round(est.get("delayMean", 0) / 60),
                "sdMin": round(math.sqrt(max(est.get("delayVar", 0), 0)) / 60),
                "stalenessMin": round(est.get("stalenessMin", 0)),
                "cancelled": bool(est.get("cancelled", False)),
            }

        # Newest signals first; the latest one is lastSignal, the newest GPS ping with coordinates is lastFix (v2.3).
        sig_items = app.query_prefix(group_id, f"SIGNAL#{mid}#", descending=True, limit=LAST_FIX_SCAN)
        last_signal = None
        if sig_items:
            s = sig_items[0]
            last_signal = {"type": s["type"], "ts": s["ts"]}
            if s.get("status") is not None:
                last_signal["status"] = s["status"]
        last_fix = _last_fix(sig_items, store.now())

        assess_m = per_member.get(mid) or {}
        # v1.1 (§7.4): forecast fields; absent on old Assessments -> null / [].
        forecast = None
        if assess_m.get("forecastDelayMin") is not None:
            forecast = {"delayMin": assess_m["forecastDelayMin"], "sdMin": assess_m.get("forecastSdMin")}
        journeys.append(
            {
                "memberId": mid,
                "name": member_names.get(mid, mid),
                "origin": j.get("origin"),
                "mode": j.get("mode"),
                "optionId": j.get("optionId"),
                "depart": j.get("depart"),
                "scheduledArrive": j.get("scheduledArrive"),
                "arrivalPoint": j.get("arrivalPoint"),
                "status": j.get("status"),
                "estimate": estimate,
                "pMiss": assess_m.get("pMiss"),
                "etaEpoch": assess_m.get("etaEpoch"),
                "lastSignal": last_signal,
                "lastFix": last_fix,
                "forecast": forecast,
                "nextHub": assess_m.get("nextHub"),
                "fogAhead": assess_m.get("fogAhead") or [],
            }
        )

    return app.resp(
        200,
        {
            "status": group["status"],
            "meetupTargetEpoch": group["meetupTargetEpoch"],
            "alert": alert,
            "journeys": journeys,
            "pendingProposal": pending_proposal,
            "updatedAt": store.now(),
        },
    )


LAST_FIX_SCAN = 25           # signals scanned per member (pings arrive every ~5 min, so this covers ~2 h)
LAST_FIX_MAX_AGE_S = 6 * 3600


def _last_fix(sig_items: list[dict[str, Any]], now: int) -> dict[str, Any] | None:
    """Newest gps signal that carries lat/lon and is at most 6 h old, else None (§7.4 v2.3)."""
    for s in sig_items:
        if s.get("type") != "gps" or s.get("lat") is None or s.get("lon") is None:
            continue
        if now - int(s["ts"]) > LAST_FIX_MAX_AGE_S:
            return None          # items are newest-first, so every later one is older still
        return {"lat": float(s["lat"]), "lon": float(s["lon"]), "ts": int(s["ts"])}
    return None


def _validate_alternative_index(raw_index: Any, proposal: dict[str, Any]) -> int:
    if raw_index is None:
        idx = 0
    elif isinstance(raw_index, bool) or not isinstance(raw_index, int):
        raise ValueError("alternativeIndex must be an integer")
    else:
        idx = raw_index

    alternatives = proposal.get("alternatives")
    if isinstance(alternatives, list) and len(alternatives) > 0:
        if idx < 0 or idx >= len(alternatives):
            raise ValueError("alternativeIndex out of range")
    elif idx != 0:
        raise ValueError("alternativeIndex out of range")
    return idx


def answer_proposal(
    group_id: str,
    *,
    accept: bool,
    proposal_id: str | None = None,
    confirm_id: str | None = None,
    alternative_index: Any = 0,
) -> tuple[int, dict[str, Any]]:
    """Shared confirmation handler for /proposals/{proposalId}/respond and /confirm."""
    if confirm_id:
        confirm_item = app.get_item(group_id, models.SK.confirm(confirm_id))
        if not confirm_item:
            return 410, {"error": "This link was already used or has expired."}
        proposal_id = confirm_item.get("proposalId")
        proposal = app.get_item(group_id, models.SK.proposal(proposal_id)) if proposal_id else None
        if not proposal:
            return 410, {"error": "This proposal has expired."}
    elif proposal_id:
        proposal = app.get_item(group_id, models.SK.proposal(proposal_id))
        if not proposal:
            return 404, {"error": "unknown proposal"}
        confirm_id = proposal.get("confirmId")
        if proposal.get("status") != "PENDING" or not confirm_id:
            return 410, {"error": "proposal already answered"}
        confirm_item = app.get_item(group_id, models.SK.confirm(confirm_id))
        if not confirm_item:
            return 410, {"error": "confirmation expired"}
    else:
        return 400, {"error": "proposalId or confirmId required"}

    if proposal.get("status") != "PENDING" or not proposal.get("confirmId"):
        return 410, {"error": "proposal already answered"}

    try:
        idx = _validate_alternative_index(alternative_index, proposal)
    except ValueError as exc:
        return 400, {"error": str(exc)}

    new_status = "ACCEPTED" if accept else "REJECTED"
    try:
        if accept:
            store.table().update_item(
                Key={"PK": store.pk(group_id), "SK": models.SK.proposal(proposal_id)},
                UpdateExpression="SET #s = :new, chosenIndex = :idx",
                ConditionExpression="#s = :pending",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":new": new_status, ":pending": "PENDING", ":idx": idx},
            )
        else:
            store.table().update_item(
                Key={"PK": store.pk(group_id), "SK": models.SK.proposal(proposal_id)},
                UpdateExpression="SET #s = :new",
                ConditionExpression="#s = :pending",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":new": new_status, ":pending": "PENDING"},
            )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return 410, {"error": "proposal already answered"}
        raise

    task_token = confirm_item["taskToken"]
    try:
        if accept:
            sfn.send_task_success(
                taskToken=task_token,
                output=json.dumps({"accepted": True, "alternativeIndex": idx}),
            )
        else:
            sfn.send_task_failure(taskToken=task_token, error="Rejected", cause="Member rejected the proposal")
    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        if code in ("TaskTimedOut", "InvalidToken"):
            store.table().update_item(
                Key={"PK": store.pk(group_id), "SK": models.SK.proposal(proposal_id)},
                UpdateExpression="SET #s = :exp",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":exp": "EXPIRED"},
            )
            store.table().delete_item(Key={"PK": store.pk(group_id), "SK": models.SK.confirm(confirm_id)})
            return 410, {"error": "This link has expired."}
        raise

    store.table().delete_item(Key={"PK": store.pk(group_id), "SK": models.SK.confirm(confirm_id)})
    return 200, {"recorded": True}


def respond_proposal(event: dict[str, Any], group_id: str, proposal_id: str, body: dict[str, Any]) -> dict[str, Any]:
    _group, auth_err = app.authorise(event, group_id)
    if auth_err:
        return auth_err

    member_id = body.get("memberId")
    if not isinstance(member_id, str) or not member_id.strip():
        return app.err(400, "memberId is required")
    if not app.get_item(group_id, models.SK.member(member_id)):
        return app.err(404, "unknown member")
    accept = body.get("accept")
    if not isinstance(accept, bool):
        return app.err(400, "accept must be a boolean")

    code, payload = answer_proposal(
        group_id,
        accept=accept,
        proposal_id=proposal_id,
        alternative_index=body.get("alternativeIndex"),
    )
    return app.resp(code, payload)


def _html_410(message: str) -> dict[str, Any]:
    html = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Converge</title></head>"
        f"<body><h2>Link expired</h2><p>{message}</p></body></html>"
    )
    return {
        "statusCode": 410,
        "headers": {"Content-Type": "text/html; charset=utf-8", "Access-Control-Allow-Origin": "*"},
        "body": html,
    }


def confirm(event: dict[str, Any]) -> dict[str, Any]:
    q = event.get("queryStringParameters") or {}
    group_id, confirm_id, action = q.get("g"), q.get("c"), q.get("a")
    if not group_id or not confirm_id or action not in ("yes", "no"):
        return _html_410("This confirmation link is invalid or expired.")

    raw_i = q.get("i")
    alternative_index = 0
    if raw_i is not None and raw_i != "":
        try:
            alternative_index = int(raw_i)
        except ValueError:
            return app.err(400, "invalid alternative index")

    group = app.get_item(group_id, models.SK.META)
    if not group:
        return _html_410("This confirmation link is invalid or expired.")

    code, payload = answer_proposal(
        group_id,
        accept=(action == "yes"),
        confirm_id=confirm_id,
        alternative_index=alternative_index,
    )
    if code == 400:
        return app.resp(400, payload)
    if code != 200:
        return _html_410("This link was already used or has expired.")

    frontend_url = (group.get("frontendUrl") or "").rstrip("/")
    location = f"{frontend_url}/g/{group_id}/trip?confirmed={action}"
    return {
        "statusCode": 302,
        "headers": {"Location": location, "Access-Control-Allow-Origin": "*"},
        "body": "",
    }
