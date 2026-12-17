# AGENTS.md — read this first (for humans and AI coding assistants)

## What we are building
**Converge** — "Get the whole group there, even when winter doesn't cooperate." Built for AWS Winter Hacks 2026
(build window Thu 17 Dec 08:00 IST → Sun 20 Dec 23:59 IST). Team: **Vimal** and **Rathish**.

A group of friends in different Indian cities (DEL, CCU, BOM, BLR, HYD, MAA) plans a December trip to Goa.
1. Each friend submits budget, starting city, allowed transport modes, comfort limits and free text.
2. The system finds the travel plan (one journey per person) so everyone arrives together, scores it under winter
   fog risk, and, when no plan fits everyone, finds the smallest fair concession (negotiation). Friends vote; consensus locks it.
3. While they travel, an EventBridge-scheduled monitor estimates each journey's delay from patchy signals
   (phone pings, check-ins, official status), decides when to alert (watch / heads-up / act), proposes a Plan B,
   emails accept/reject links, and applies the change.

The hard part (say it this way in docs): choosing one journey per person so arrivals line up when constraints conflict
and fog can delay half the options by an unknown amount; then, when a train goes quiet in fog, deciding who should
change plans and when to tell them, without undoing what's already booked.

## Architecture (all backend infra in `backend/template.yaml`, AWS SAM, region ap-south-1)
Amplify-hosted React app → API Gateway (REST) → `ApiFunction` (Lambda router) → DynamoDB single table.
`PlanningStateMachine` (Step Functions): Options → WeatherRisk (Open-Meteo) → Optimizer → [Negotiator] → Mediator agent.
`MonitorStateMachine` (Step Functions, started every 15 min per locked group by EventBridge Scheduler):
Lock → Estimate → AssessRisk → DecideAlert → [Replan → ComposeAlert → RequestConfirmation (waitForTaskToken, SNS email) → Apply].
Agents: Strands Agents on Amazon Bedrock (`AgentFunction`, modes `capture`, `mediate`, `compose_alert`), always with a
deterministic fallback. Shared Python code ships in `CommonLayer` (`backend/layers/common/converge_common`).

## Golden rules
1. **Contracts first.** Every cross-module shape is in `shared/contracts/CONTRACTS.md` (+ `types.ts`, `converge_common/models.py`,
   `fixtures/*.json`). Never invent a field. If you need a change, stop and open a `contracts/<change>` PR (both approve).
2. **Stay in your lane.** Only edit paths your module owns (see `.github/CODEOWNERS` and the table below).
   If you need something from another module, write a TODO in your PR description, not a cross-module edit.
3. **The LLM never computes the plan.** Algorithms are deterministic Python in `backend/src/core/engine.py`.
4. **Everything has a fallback.** LLM failure → template text; weather API failure → historical baseline.
5. **Times are epoch seconds UTC; money is integer INR.** Display IST only in the UI.
6. **Mock data is labelled as mock.** Timetables/fares/delays come from `tools/mockdata`; weather is live.
7. **Small PRs, green CI.** `pytest backend/tests`, `cfn-lint backend/template.yaml`, `npm run build` in `frontend/`.
8. **Credit everything.** New open-source dependency → add it with its licence to README "Credits". List AI tools used.

## Ownership
| Path | Owner |
|---|---|
| `shared/contracts/**`, `backend/layers/common/**`, `AGENTS.md` | joint (both approve) |
| `backend/template.yaml`, `backend/samconfig.toml`, `backend/infra/**`, `.github/workflows/**`, `amplify.yml` | Vimal |
| `backend/src/api/**`, `backend/tests/api/**` | Vimal |
| `frontend/**`, `docs/video-script.md` | Vimal |
| `backend/statemachines/**`, `backend/src/core/**`, `backend/src/agents/**`, `backend/tests/core/**`, `backend/tests/agents/**` | Rathish |
| `tools/**`, `docs/writeup.md` | Rathish |

Rathish may add/modify Lambda resources inside the block marked `# >>> CORE & AGENT FUNCTIONS (Rathish)` in
`backend/template.yaml` via PR; everything else in that file is Vimal's.

## Commands
```bash
# backend
pip install -r backend/requirements-dev.txt
pytest backend/tests -q
cfn-lint backend/template.yaml
cd backend && sam build && sam deploy --config-env <rathish|vimal|demo>
python tools/mockdata/make_mock_data.py > tools/mockdata/data/options.json && tools/seed/seed_data.sh converge-<env>
# frontend
cd frontend && npm ci && npm run dev        # VITE_USE_MOCKS=true serves shared/contracts/fixtures
```

## Branches
`main` is always deployable. Work on `<owner>/<module>-<topic>` (e.g. `vimal/V2-live-endpoint`, `rathish/R3-estimator`).
Contract changes: `contracts/<topic>`. Squash-merge after CI passes; rebase on `main` at least twice a day.
