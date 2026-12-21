"""The only module that talks to the model (tests replace `make_agent`).

Provider (env LLM_PROVIDER):
  bedrock (default) -> Strands Agents on Amazon Bedrock (MODEL_ID; in ap-south-1 use the inference profile
                       `apac.amazon.nova-lite-v1:0`, the bare model id is rejected with ValidationException)
  openai            -> any OpenAI-compatible chat API (Groq, Gemini, OpenAI...) at LLM_BASE_URL with LLM_MODEL;
                       the API key is read from the SSM SecureString named by LLM_API_KEY_PARAM (never from the repo).
                       Stand-in while Bedrock is unavailable; stdlib HTTP only, no new dependency.

ask()        -> plain text (one retry on throttling)
structured() -> a Pydantic object (Strands structured output, or JSON mode + schema on the openai provider), or None
Token usage is logged as one JSON line per call (no user text, no emails).
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

MAX_TOKENS = 400
TEMPERATURE = 0.2


def provider() -> str:
    return os.environ.get("LLM_PROVIDER", "bedrock").strip().lower() or "bedrock"


def model_id() -> str:
    if provider() == "openai":
        return os.environ.get("LLM_MODEL", "")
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


# ---------------------------------------------------------------- OpenAI-compatible provider
class ThrottlingException(Exception):
    """HTTP 429 from the OpenAI-compatible API (name matches _is_throttle)."""


class LLMHTTPError(Exception):
    pass


_api_key_cache: dict[str, str] = {}


def _api_key() -> str:
    param = os.environ.get("LLM_API_KEY_PARAM", "")
    if not param:
        raise LLMHTTPError("LLM_API_KEY_PARAM is not set")
    if param not in _api_key_cache:
        import boto3                                # lazily: only the openai provider needs SSM
        res = boto3.client("ssm").get_parameter(Name=param, WithDecryption=True)
        _api_key_cache[param] = res["Parameter"]["Value"].strip()
    return _api_key_cache[param]


def http_chat(system_prompt: str, prompt: str, *, json_mode: bool = False) -> tuple[str, dict]:
    """One chat completion. Returns (text, usage). Tests replace this function."""
    base = os.environ.get("LLM_BASE_URL", "").rstrip("/")
    if not base or not model_id():
        raise LLMHTTPError("LLM_BASE_URL and LLM_MODEL must be set for LLM_PROVIDER=openai")
    body: dict = {
        "model": model_id(),
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": prompt}],
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {_api_key()}",
                 "User-Agent": "converge-agent/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise ThrottlingException("rate limited") from exc
        raise LLMHTTPError(f"HTTP {exc.code}") from exc
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    usage = data.get("usage") or {}
    return text, {"inputTokens": usage.get("prompt_tokens"), "outputTokens": usage.get("completion_tokens")}


def _log(mode: str, usage: dict, **extra) -> None:
    print(json.dumps({"msg": "agent_call", "mode": mode, "provider": provider(), "model": model_id(),
                      "inputTokens": usage.get("inputTokens"), "outputTokens": usage.get("outputTokens"), **extra}))


# ---------------------------------------------------------------- shared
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
    if provider() == "openai":
        text, usage = _with_retry(lambda: http_chat(system_prompt, prompt))
        _log(mode, usage)
        return text.strip()
    agent = make_agent(system_prompt)
    result = _with_retry(lambda: agent(prompt))
    _log_usage(mode, result)
    return str(result).strip()


def structured(mode: str, system_prompt: str, model_cls, prompt: str):
    """Strands structured output (tool-forced JSON matching model_cls). None if the SDK/model can't do it.
    openai provider: JSON mode with the model's JSON Schema in the system prompt, validated by Pydantic."""
    if provider() == "openai":
        schema = json.dumps(model_cls.model_json_schema(), ensure_ascii=False)
        system = (f"{system_prompt}\n\nReply with one JSON object only, no prose, matching this JSON Schema:\n{schema}")
        text, usage = _with_retry(lambda: http_chat(system, prompt, json_mode=True))
        _log(mode, usage, structured=True)
        return model_cls.model_validate_json(text)
    agent = make_agent(system_prompt)
    if not hasattr(agent, "structured_output"):
        return None
    out = _with_retry(lambda: agent.structured_output(model_cls, prompt))
    print(json.dumps({"msg": "agent_call", "mode": mode, "model": model_id(), "structured": True}))
    return out
