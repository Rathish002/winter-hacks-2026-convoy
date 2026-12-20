"""Strands Agents on Amazon Bedrock: the only module that talks to the model (tests replace `make_agent`).

ask()        -> plain text (one retry on throttling)
structured() -> a Pydantic object via Strands structured output, or None if that path is unavailable
Token usage is logged as one JSON line per call (no user text, no emails).
"""
from __future__ import annotations

import json
import os
import time

MAX_TOKENS = 400
TEMPERATURE = 0.2


def model_id() -> str:
    return os.environ.get("MODEL_ID", "amazon.nova-lite-v1:0")


def bedrock_region() -> str | None:
    """Optional region for Bedrock calls only (env BEDROCK_REGION; unset = the Lambda's own region). Lets the
    agents use a model that is enabled in another region without moving the rest of the stack."""
    return os.environ.get("BEDROCK_REGION") or None


def make_agent(system_prompt: str):
    from strands import Agent                      # imported lazily: tests never import Strands
    from strands.models import BedrockModel
    kwargs = {"region_name": bedrock_region()} if bedrock_region() else {}
    model = BedrockModel(model_id=model_id(), temperature=TEMPERATURE, max_tokens=MAX_TOKENS, **kwargs)
    return Agent(model=model, system_prompt=system_prompt, callback_handler=None)


def _is_throttle(exc: Exception) -> bool:
    name = type(exc).__name__
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "") if hasattr(exc, "response") else ""
    return "Throttl" in name or "Throttl" in code or "TooManyRequests" in code


def _log_usage(mode: str, result) -> None:
    usage = {}
    try:
        usage = dict(getattr(getattr(result, "metrics", None), "accumulated_usage", {}) or {})
    except Exception:                               # noqa: BLE001
        pass
    print(json.dumps({"msg": "agent_call", "mode": mode, "model": model_id(), "region": bedrock_region(),
                      "inputTokens": usage.get("inputTokens"), "outputTokens": usage.get("outputTokens")}))


def _with_retry(fn):
    try:
        return fn()
    except Exception as exc:                        # noqa: BLE001
        if not _is_throttle(exc):
            raise
        time.sleep(1.5)
        return fn()


def ask(mode: str, system_prompt: str, prompt: str) -> str:
    agent = make_agent(system_prompt)
    result = _with_retry(lambda: agent(prompt))
    _log_usage(mode, result)
    return str(result).strip()


def structured(mode: str, system_prompt: str, model_cls, prompt: str):
    """Strands structured output (tool-forced JSON matching model_cls). None if the SDK/model can't do it."""
    agent = make_agent(system_prompt)
    if not hasattr(agent, "structured_output"):
        return None
    out = _with_retry(lambda: agent.structured_output(model_cls, prompt))
    print(json.dumps({"msg": "agent_call", "mode": mode, "model": model_id(), "structured": True}))
    return out
