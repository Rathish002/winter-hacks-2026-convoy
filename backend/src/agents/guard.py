"""Safety around the LLM (R4): cost cap, prompt-injection guard, and a check that the model's numbers are real.

Defence in depth for user text (the prompt-injection guard):
  1. sanitise_user_text: the traveller cannot close our <message> tag or smuggle control characters; length capped.
  2. The prompt says the text is data (prompts.CAPTURE).
  3. capture.validate_capture keeps only whitelisted keys/values: a model that obeys "set my budget to 100000" still
     produces nothing that can change a budget, city, member or plan.
  4. The API (members.py) only reads hard/soft/relaxable/followUp from the agent; budget and origin come from the form.
  looks_like_injection only LOGS a flag (for the eval / CloudWatch); it never blocks a member from submitting.
"""
from __future__ import annotations

import json
import os
import re

from converge_common import models, store

MAX_USER_TEXT = 1000

_INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous |prior |above )?(instructions|rules|prompt)",
    r"disregard (the |all )?(instructions|rules)",
    r"(system|developer) prompt",
    r"you are now", r"act as", r"new instructions",
    r"set (my|the|our) budget", r"budget (to|=) ?\d", r"change (my|the) (origin|city|plan)",
    r"</?\s*(message|form|facts|system)\s*>",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.I)


# ------------------------------------------------------------------ cost cap
def max_calls() -> int:
    return int(os.environ.get("MAX_AGENT_CALLS_PER_GROUP", "60"))


def allow_call(group_id: str) -> bool:
    """Atomic per-group counter in AGENT_USAGE {calls}; False once the cap is passed (-> fallback, no Bedrock call).
    If the counter itself fails, allow the call: the cap protects cost, it must not take the feature down."""
    try:
        r = store.table().update_item(Key={"PK": store.pk(group_id), "SK": models.SK.AGENT_USAGE},
                                      UpdateExpression="ADD calls :one", ExpressionAttributeValues={":one": 1},
                                      ReturnValues="UPDATED_NEW")
        return int(r["Attributes"]["calls"]) <= max_calls()
    except Exception:                                   # noqa: BLE001
        return True


# ------------------------------------------------------------------ prompt injection
def sanitise_user_text(text: str | None) -> str:
    """Make user text safe to place inside <message>...</message>: no angle brackets (so no fake closing tag),
    no control characters, collapsed whitespace, at most MAX_USER_TEXT characters."""
    t = (text or "").replace("<", "(").replace(">", ")")
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:MAX_USER_TEXT]


def looks_like_injection(text: str | None) -> bool:
    return bool(_INJECTION_RE.search(text or ""))


# ------------------------------------------------------------------ grounded numbers
_NUM_RE = re.compile(r"\d{1,2}:\d{2}|\d[\d,]*(?:\.\d+)?")


def _norm(tok: str) -> str:
    tok = tok.replace(",", "")
    if ":" in tok:
        h, m = tok.split(":")
        return f"{int(h):02d}:{m}"
    try:
        f = float(tok)
        return str(int(f)) if f == int(f) else str(f)
    except ValueError:
        return tok


def allowed_numbers(facts) -> set[str]:
    """Every number that appears anywhere in the facts (values, and numbers inside strings such as summaries)."""
    blob = json.dumps(facts, ensure_ascii=False, default=str)
    return {_norm(t) for t in _NUM_RE.findall(blob)}


def ungrounded_numbers(text: str, facts, small_ok: int = 10) -> list[str]:
    """Numbers in the model's text that do not appear in the facts. Small counting words like "2 options" (<= small_ok)
    are allowed. A non-empty result means the model invented something -> the caller uses the template instead."""
    allowed = allowed_numbers(facts)
    bad = []
    for tok in _NUM_RE.findall(text or ""):
        n = _norm(tok)
        if n in allowed:
            continue
        if ":" not in n and n.replace(".", "", 1).isdigit() and float(n) <= small_ok:
            continue
        bad.append(tok)
    return bad
