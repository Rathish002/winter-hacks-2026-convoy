"""Request validation and normalisation helpers for the Converge REST API."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from converge_common import models

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
OFFER_RE = re.compile(r"^offer:(\d+)$")
MAX_WINDOW_SEC = 10 * 86400
MAX_BUDGET = 200000
MAX_DELAY_SEC = 172800


def parse_iso_epoch(value: object, field: str) -> int:
    """Parse an ISO-8601 datetime string into UTC epoch seconds."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty ISO datetime string")
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"invalid ISO datetime for {field}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def validate_email(value: object, field: str = "email") -> str:
    if not isinstance(value, str) or not EMAIL_RE.match(value.strip()):
        raise ValueError(f"invalid {field}")
    return value.strip()


def validate_url(value: object, field: str = "frontendUrl") -> str:
    if not isinstance(value, str) or not value.strip().startswith(("http://", "https://")):
        raise ValueError(f"{field} must be an http(s) URL")
    return value.strip().rstrip("/")


def slugify_member_id(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    slug = re.sub(r"[^a-z0-9-]+", "-", raw.strip().lower()).strip("-")
    return slug[:30]


def validate_int(value: object, field: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    if value < lo or value > hi:
        raise ValueError(f"{field} must be between {lo} and {hi}")
    return value


def validate_modes(modes: object) -> list[str]:
    if modes is None:
        return list(models.MODES)
    if not isinstance(modes, list) or not modes:
        raise ValueError("modes must be a non-empty list")
    out: list[str] = []
    for m in modes:
        if m not in models.MODES:
            raise ValueError(f"invalid mode: {m}")
        if m not in out:
            out.append(m)
    return out


def validate_weights(weights: object) -> dict[str, int]:
    if weights is None:
        return {"cost": 40, "time": 30, "comfort": 30}
    if not isinstance(weights, dict):
        raise ValueError("weights must be an object")
    keys = ("cost", "time", "comfort")
    out: dict[str, int] = {}
    for k in keys:
        v = weights.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ValueError(f"weights.{k} must be a non-negative integer")
        out[k] = v
    if sum(out.values()) != 100:
        raise ValueError("weights must sum to 100")
    return out


def validate_relaxable(relaxable: object) -> list[str]:
    if relaxable is None:
        return []
    if not isinstance(relaxable, list):
        raise ValueError("relaxable must be a list")
    out: list[str] = []
    for r in relaxable:
        if r not in models.RELAXATIONS:
            raise ValueError(f"invalid relaxable option: {r}")
        if r not in out:
            out.append(r)
    return out


def validate_vote_choice(choice: object, plan_set: dict) -> str:
    if not isinstance(choice, str) or not choice:
        raise ValueError("choice is required")
    if choice == "veto":
        return choice
    if choice in models.PLAN_LABELS:
        if not plan_set.get("plans"):
            raise ValueError("no feasible plans to vote for; vote for an offer or veto")
        return choice
    m = OFFER_RE.match(choice)
    if m:
        idx = int(m.group(1))
        offers = plan_set.get("offers") or []
        if 0 <= idx < len(offers):
            return choice
        raise ValueError(f"offer index out of range: {idx}")
    raise ValueError(f"invalid vote choice: {choice}")
