"""capture mode (A1): a traveller's free text -> {hard, soft, relaxable, followUp, usedFallback} (CONTRACTS.md §5).

Two-step design: the model PROPOSES, validate_capture DECIDES. Whatever the model returns (structured output, JSON in
text, prose with JSON inside, or something malicious) goes through the same strict whitelist validation.
"""
from __future__ import annotations

import json

import guard
import llm
import prompts
from converge_common import models

FOLLOW_UP_MAX = 200
WEIGHT_KEYS = ("cost", "time", "comfort")

try:   # Pydantic ships with Strands in the Lambda package; locally (tests) it may be absent -> JSON path only
    from typing import Literal, Optional

    from pydantic import BaseModel

    class CaptureHard(BaseModel):
        modes: Optional[list[Literal["flight", "train", "bus"]]] = None
        noOvernight: Optional[bool] = None

    class CaptureWeights(BaseModel):
        cost: int = 0
        time: int = 0
        comfort: int = 0

    class CaptureSoft(BaseModel):
        weights: CaptureWeights

    class CaptureModel(BaseModel):
        """Schema the model must fill (Strands forces it via a tool call). Only these four keys exist, so there is
        no place to put a budget or a city."""
        hard: CaptureHard = CaptureHard()
        soft: Optional[CaptureSoft] = None
        relaxable: list[str] = []
        followUp: Optional[str] = None
except ImportError:                                  # pragma: no cover - depends on the environment
    CaptureModel = None


def fallback() -> dict:
    return {"hard": {}, "soft": None, "relaxable": [], "followUp": None, "usedFallback": True}


# ------------------------------------------------------------------ validation (never trust model output)
def _weights(raw) -> dict | None:
    """Ints >= 0 for cost/time/comfort, normalised to sum exactly 100 (the API rejects anything else).
    None when absent, malformed or all zero."""
    if not isinstance(raw, dict):
        return None
    w = {}
    for k in WEIGHT_KEYS:
        v = raw.get(k, 0)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v < 0:
            return None
        w[k] = float(v)
    total = sum(w.values())
    if total <= 0:
        return None
    out = {k: int(round(100 * v / total)) for k, v in w.items()}
    out[max(out, key=out.get)] += 100 - sum(out.values())        # fix rounding so the sum is exactly 100
    return out


def validate_capture(raw) -> dict:
    """Whitelist validation of a model answer -> contract shape. Unknown keys (budget, origin, members, plans, ...)
    are dropped; invalid values are dropped, not guessed. Contradictions are resolved toward the hard constraint:
    a relaxation of something already allowed is meaningless and removed."""
    if not isinstance(raw, dict):
        return fallback()
    hard_in = raw.get("hard") if isinstance(raw.get("hard"), dict) else {}
    hard = {}
    modes = hard_in.get("modes")
    if isinstance(modes, list):
        clean = [m for m in dict.fromkeys(modes) if isinstance(m, str) and m in models.MODES]
        if clean:
            hard["modes"] = clean
    if isinstance(hard_in.get("noOvernight"), bool):
        hard["noOvernight"] = hard_in["noOvernight"]

    soft_in = raw.get("soft")
    weights = _weights(soft_in.get("weights")) if isinstance(soft_in, dict) else None
    soft = {"weights": weights} if weights else None

    relax_in = raw.get("relaxable") if isinstance(raw.get("relaxable"), list) else []
    relaxable = [r for r in dict.fromkeys(relax_in) if isinstance(r, str) and r in models.RELAXATIONS]
    if "modes" in hard:
        relaxable = [r for r in relaxable if not (r.startswith("modes+") and r[6:] in hard["modes"])]
    if hard.get("noOvernight") is False:
        relaxable = [r for r in relaxable if r != "noOvernight"]

    follow = raw.get("followUp")
    follow = follow.strip()[:FOLLOW_UP_MAX] if isinstance(follow, str) and follow.strip() else None
    return {"hard": hard, "soft": soft, "relaxable": relaxable, "followUp": follow, "usedFallback": False}


def parse_json_object(text: str):
    """First complete JSON object in the text (handles prose before/after and ```json fences). None if there is none."""
    decoder = json.JSONDecoder()
    i = text.find("{")
    while i != -1:
        try:
            obj, _ = decoder.raw_decode(text, i)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        i = text.find("{", i + 1)
    return None


# ------------------------------------------------------------------ mode entry
def _form_context(form) -> dict:
    form = form if isinstance(form, dict) else {}
    return {k: form[k] for k in ("modes", "noOvernight", "relaxable") if k in form}


def build_prompt(text: str, form) -> str:
    return (f"<form>{json.dumps(_form_context(form))}</form>\n"
            f"<message>{guard.sanitise_user_text(text)}</message>")


def capture(event) -> dict:
    gid, text = event.get("groupId", ""), event.get("text") or ""
    if not text.strip():
        return {**fallback(), "usedFallback": False}               # nothing to read is not a failure
    if guard.looks_like_injection(text):
        print(json.dumps({"msg": "possible prompt injection in capture text", "groupId": gid}))
    if not guard.allow_call(gid):
        return fallback()
    prompt = build_prompt(text, event.get("form"))
    raw = None
    if CaptureModel is not None:
        try:
            obj = llm.structured("capture", prompts.CAPTURE, CaptureModel, prompt)
            raw = obj.model_dump() if obj is not None else None
        except Exception as exc:                                 # noqa: BLE001 - fall back to the JSON path
            print(json.dumps({"msg": "structured output failed", "error": type(exc).__name__}))
    if raw is None:
        try:
            raw = parse_json_object(llm.ask("capture", prompts.CAPTURE, prompt))
        except Exception as exc:                                 # noqa: BLE001
            print(json.dumps({"msg": "capture failed", "error": type(exc).__name__}))
            return fallback()
    if raw is None:
        return fallback()
    return validate_capture(raw)
