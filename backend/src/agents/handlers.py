"""AgentFunction entry (template.yaml: CodeUri src/agents/, Handler handlers.handler). Strands agents on Amazon
Bedrock, three modes, each with a deterministic fallback so an LLM outage or a bad answer never breaks the flow:
  capture       (A1) free text -> structured hard/soft constraints + at most one follow-up   (capture.py)
  mediate       (A5) plain-language explanation of the plans and concessions                  (mediate.py)
  compose_alert (B4) group + traveller alert texts for a heads-up or an act-now replan        (compose.py)
  interview     (R6, v2 rooms) private chat -> Member; opens the group chat + starts planning (interview.py)
Prompts: prompts.py. Cost cap, injection guard, grounded-number check: guard.py. Bedrock wiring: llm.py.
The LLM never computes a plan (AGENTS.md rule 3): it only reads facts the engine produced and words them.
"""
from capture import capture
from compose import compose_alert
from interview import interview
from mediate import mediate

MODES = {"capture": capture, "mediate": mediate, "compose_alert": compose_alert, "interview": interview}


def handler(event, _ctx):
    mode = event.get("mode")
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    return MODES[mode](event)
