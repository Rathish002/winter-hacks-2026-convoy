"""Automatic "moments" from the monitor (CONTRACTS.md §9): notable events become short templated feed posts.

detect() is pure: it compares what was last reported for a member (MOMENTSTATE#) with the current assessment and
returns the events worth posting. record() writes them, one moment per member per event key: a MOMENTKEY# marker is
put with attribute_not_exists first, so a retried or overlapping monitor run can never post the same event twice.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from botocore.exceptions import ClientError
from converge_common import models, store

IST = timezone(timedelta(hours=5, minutes=30))
DELAY_STEP_MIN = 15          # a delay moment needs the delay to move this much since the last delay moment
ON_TIME_MIN = 5              # below this, "on time"
FOG_BANDS = ("clear", "moderate", "dense")
MODE_WORD = {"flight": "flight", "train": "train", "bus": "bus", "taxi": "taxi"}


def fog_band(fog: float | None) -> str | None:
    """Same thresholds as the UI fog chips and map colours."""
    if fog is None:
        return None
    return "dense" if fog >= 0.8 else "moderate" if fog >= 0.4 else "clear"


def delay_phrase(delay_min: int) -> str:
    if delay_min < ON_TIME_MIN:
        return "on time"
    h, m = divmod(int(delay_min), 60)
    return f"{h} h {m} min behind" if h and m else f"{h} h behind" if h else f"{m} min behind"


def hub_names(*docs: dict | None, per: dict | None = None) -> dict[str, str]:
    """Stop code -> display name from hubs.json / routes.json docs and the names on this run's fogAhead points."""
    names: dict[str, str] = {"GOA": "Goa"}
    for doc in docs:
        for route in ((doc or {}).get("routes") or {}).values():
            for h in route:
                names.setdefault(h["code"], h["name"].removesuffix(" Jn"))
    for v in (per or {}).values():
        for fp in v.get("fogAhead") or []:
            if fp.get("name"):
                names.setdefault(fp["hub"], fp["name"])
    return names


def _event(kind: str, key: str, text: str, stop: str | None) -> dict:
    return {"event": kind, "key": key, "text": text, "stop": stop}


def detect(name: str, prev: dict | None, cur: dict, names: dict[str, str]) -> tuple[list[dict], dict]:
    """(events, new_state).

    prev: last MOMENTSTATE ({delayMin, nextHub, fogHub, fog, optionId}) or None on the first assessment.
    cur:  {arrived, status, optionId, mode, origin, depart, delayMin, nextHub, fogHub, fog}  (fog = band or None)
    """
    prev = prev or {}
    events: list[dict] = []
    state = {"delayMin": prev.get("delayMin", 0), "nextHub": cur.get("nextHub"), "fogHub": cur.get("fogHub"),
             "fog": cur.get("fog"), "optionId": cur.get("optionId")}

    if cur.get("arrived"):
        events.append(_event("arrived", "arrived", f"{name} arrived in Goa 🎉", "Goa"))
        return events, state

    if cur.get("status") == "REPLANNED" and cur.get("optionId") and cur["optionId"] != prev.get("optionId"):
        when = datetime.fromtimestamp(int(cur["depart"]), IST).strftime("%H:%M")
        where = names.get(cur.get("origin", ""), cur.get("origin", ""))
        events.append(_event("reroute", f"reroute:{cur['optionId']}",
                             f"{name} switched to the {when} {MODE_WORD.get(cur.get('mode'), 'journey')} from {where}",
                             where or None))

    delay = max(0, int(round(cur.get("delayMin") or 0)))
    passed = prev.get("nextHub")
    if passed and passed != cur.get("nextHub"):
        hub = names.get(passed, passed)
        events.append(_event("hub", f"hub:{passed}", f"{name} passed {hub}, {delay_phrase(delay)}", hub))

    last = int(prev.get("delayMin", 0))
    if abs(delay - last) >= DELAY_STEP_MIN:
        diff = delay - last
        text = (f"{name} is now {delay_phrase(delay)} (+{diff} min)" if diff > 0
                else f"{name} is back on time" if delay < ON_TIME_MIN
                else f"{name} made up {-diff} min, now {delay_phrase(delay)}")
        events.append(_event("delay", f"delay:{delay // DELAY_STEP_MIN}", text, None))
        state["delayMin"] = delay

    band, fog_hub = cur.get("fog"), cur.get("fogHub")
    if band and fog_hub:
        hub = names.get(fog_hub, fog_hub)
        same_hub = prev.get("fogHub") == fog_hub
        old = prev.get("fog") if same_hub else None
        if old and band != old:
            better = FOG_BANDS.index(band) < FOG_BANDS.index(old)
            text = (f"Fog clearing near {hub}" if better
                    else f"Dense fog ahead near {hub}" if band == "dense" else f"Fog building near {hub}")
            events.append(_event("fog", f"fog:{fog_hub}:{band}", text, hub))
        elif not old and band == "dense":                      # first look at this hub: only dense fog is news
            events.append(_event("fog", f"fog:{fog_hub}:{band}", f"Dense fog ahead near {hub}", hub))

    return events, state


def current(estimate: dict, assessed: dict, journey: dict | None) -> dict:
    """The detect() input for one member from the estimate, the assess_risk result and the JOURNEY# item."""
    j = journey or {}
    fog_ahead = assessed.get("fogAhead") or []
    first = fog_ahead[0] if fog_ahead else None
    return {"arrived": bool(estimate.get("arrived")), "status": j.get("status"), "optionId": j.get("optionId"),
            "mode": j.get("mode"), "origin": j.get("origin"), "depart": j.get("depart", 0),
            "delayMin": estimate.get("delayMin", 0), "nextHub": assessed.get("nextHub"),
            "fogHub": first["hub"] if first else None, "fog": fog_band(first["fog"]) if first else None}


def record(gid: str, member_id: str, name: str, events: list[dict], now: int) -> int:
    """Write each event once (MOMENTKEY# marker first). Returns how many moments were posted."""
    posted = 0
    ttl = models.TTL_DAYS["MOMENT"]
    for ev in events:
        try:
            store.put(gid, models.moment_key_sk(member_id, ev["key"]), {"ts": now}, ttl_days=ttl,
                      condition="attribute_not_exists(PK)")
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                continue                                             # already posted for this member + event
            raise
        moment_id = uuid.uuid4().hex[:12]
        item = {"momentId": moment_id, "memberId": member_id, "name": name, "source": "converge",
                "text": ev["text"], "ts": now, "event": ev["event"]}
        if ev.get("stop"):
            item["stop"] = ev["stop"]
        store.put(gid, models.moment_sk(now, moment_id), item, ttl_days=ttl)
        posted += 1
    return posted


def post_auto_moments(gid: str, estimates: dict, per: dict, journeys: dict, hubs_doc: dict | None, now: int) -> int:
    """Called from assess_risk. Never raises: the feed is a nice-to-have, the monitor must keep running."""
    total = 0
    try:
        import fog as fog_mod                                    # lazy: keeps detect() importable without boto3 config
        names = hub_names(hubs_doc, fog_mod.load_routes(), per=per)
        members = store.members(gid)
        for m, est in estimates.items():
            prev = store.get(gid, models.moment_state_sk(m))
            events, state = detect((members.get(m) or {}).get("name", m), prev,
                                   current(est, per.get(m) or {}, journeys.get(m)), names)
            total += record(gid, m, (members.get(m) or {}).get("name", m), events, now)
            store.put(gid, models.moment_state_sk(m), state, ttl_days=models.TTL_DAYS["MOMENT"])
    except Exception as exc:                                     # noqa: BLE001
        print(json.dumps({"msg": "auto moments failed", "groupId": gid, "error": repr(exc)[:200]}))
    return total
