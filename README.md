# Converge

**Get the whole group there, even when winter doesn't cooperate.**

Converge plans a December trip to Goa for a group of friends who start in different Indian cities. Each friend gives
a budget, a starting city, the transport they accept and their comfort limits. Converge then picks one journey per
person so that everyone arrives together, and scores each plan against winter fog risk. When no plan works for
everyone, it finds the smallest fair concession and the group votes on it. During the trip, a scheduled monitor
estimates each journey's delay from patchy signals (phone pings, check-ins, official status). It decides when to alert
the group, proposes a Plan B by email and applies the change once the group confirms it. The backend is serverless on
AWS (SAM, Step Functions, Lambda, DynamoDB, SNS), with Strands agents on Amazon Bedrock for the language parts. Every
agent has a deterministic fallback. Built for AWS Winter Hacks 2026.

Read [AGENTS.md](AGENTS.md) before contributing. All shapes that cross module boundaries are defined in
[shared/contracts/CONTRACTS.md](shared/contracts/CONTRACTS.md).

## Repository map

```
AGENTS.md                         Ground rules, architecture, ownership, commands (read first)
shared/contracts/                 CONTRACTS.md, types.ts, cities.json, fixtures/*.json (single source of truth)
backend/template.yaml             AWS SAM template: all backend infrastructure (region ap-south-1)
backend/samconfig.toml            sam build / deploy defaults
backend/statemachines/            planning.asl.json, monitor.asl.json (Step Functions)
backend/layers/common/            CommonLayer: converge_common (models.py contracts, store.py DynamoDB/S3 helpers)
backend/src/api/                  REST API router Lambda
backend/src/core/                 engine.py (deterministic algorithms) + handlers.py (Lambda entry points)
backend/src/agents/               Strands agents: capture, mediate, compose_alert (with fallbacks)
backend/tests/                    pytest suites (api / core / agents) + conftest.py (moto fixtures)
tools/mockdata/                   make_mock_data.py: MOCK timetable/fare/delay dataset generator
tools/seed/seed_data.sh           Uploads the dataset to the stack's S3 bucket (data/options.json)
tools/simulator/simulate_fog.py   Demo replay of a fog-delayed train
frontend/                         React app (Amplify Hosting)
docs/                             demo runbook and other docs
```

## Quick start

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

Prerequisites: Python 3.12, AWS CLI, AWS SAM CLI, and Bedrock model access (`amazon.nova-lite-v1:0` in `ap-south-1`, enabled in the Amazon Bedrock console).
Email alerts only reach a subscriber after they click the SNS confirmation email once.

### One-time AWS Budget setup

Deploy the monthly USD 100 cost budget (alerts at 20%, 50%, 80% actual spend):

```bash
aws cloudformation deploy \
  --template-file backend/infra/budget.yaml \
  --stack-name converge-budget \
  --parameter-overrides AlertEmail=<your-email> \
  --region ap-south-1
```

### Frontend hosting (AWS Amplify Console)

`amplify.yml` at the repo root configures a monorepo build with `appRoot: frontend`:

1. In the **AWS Amplify Console**, choose **Create new app** → **GitHub** and connect this repository (`main` branch). Amplify will detect `amplify.yml` automatically.
2. Under **App settings → Environment variables**, set:
   - `VITE_API_URL` = the `ApiUrl` output from your deployed `converge-demo` (or `converge-vimal`) SAM stack
   - `VITE_USE_MOCKS` = `false`
3. Under **App settings → Rewrites and redirects**, add a SPA fallback rule:
   - Source address: `</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json)$)([^.]+$)/>`
   - Target address: `/index.html`
   - Type: `200 (Rewrite)`

## Data

Real APIs first, the bundled dataset only as a fallback (`backend/src/core/providers.py`):
- **Flights:** real schedules and fares from the [SerpApi](https://serpapi.com/) Google Flights API when the key is set
  (SSM SecureString `/converge/<stage>/flights-api-key`); otherwise, or if the call fails, **mock** flights.
- **Trains:** real timetables from datameet/railways (2016-17 snapshot), **estimated** fares. No public Indian rail API.
- **Buses:** **mock** (no public bus API).
- **Fog:** **live** (Open-Meteo, METAR) along the real route. **GPS and delays:** reported by the travellers themselves.
Every option carries `source` (`api` / `timetable` / `mock`) and the plan table labels it.

## Credits

| Dependency | Licence |
|---|---|
| [Strands Agents](https://github.com/strands-agents/sdk-python) | Apache-2.0 |
| [boto3](https://github.com/boto/boto3) | Apache-2.0 |
| [Pydantic](https://github.com/pydantic/pydantic) (capture schema; installed with Strands) | MIT |
| [Leaflet](https://leafletjs.com/) | BSD-2-Clause |
| [React Leaflet](https://react-leaflet.js.org/) | Hippocratic-2.1 |
| [Mantine](https://mantine.dev/) (`@mantine/core`, `@mantine/hooks`, `@mantine/notifications`) | MIT |
| [AWS Amplify JS & UI](https://ui.docs.amplify.aws/) (`aws-amplify`, `@aws-amplify/ui-react`) | Apache-2.0 |

LLM: Amazon Bedrock (Nova Lite) by default. While Bedrock was unavailable on our account, the agents could switch to an
OpenAI-compatible API (`LlmProvider=openai`, e.g. [Groq](https://groq.com/) running Llama 3.3 70B, Meta Llama 3.3 Community Licence)
through plain HTTP, with no extra dependency.

Weather data: [Open-Meteo](https://open-meteo.com/).
Flight schedules and fares: [SerpApi](https://serpapi.com/) Google Flights API (commercial API, used under its terms; free monthly allowance).
Train data: [datameet/railways](https://github.com/datameet/railways) (CC0): real Indian Railways train numbers, stations
and times to Goa (public snapshot from ~2016-17, so timings may have changed). Running days, fares and seats are
estimated; flights and buses are realistic mock data (`tools/mockdata/make_mock_data.py --realistic`).
Route stops (`tools/routes/build_routes.py` → `data/routes.json`): train halts and timetable from datameet/railways (CC0);
bus road routes from the [OSRM](https://project-osrm.org/) demo server (BSD-2-Clause software) on
[OpenStreetMap](https://www.openstreetmap.org/copyright) data (© OpenStreetMap contributors, ODbL); airport observations
from [aviationweather.gov](https://aviationweather.gov/data/api/) METAR (US NOAA, public domain). In live mode the fog at
every stop comes from Open-Meteo / METAR; demo mode uses the hand-made MOCK `hubs.json` and scripted fog.

## AI tools used

**Used to build the project**

| Tool | What we used it for |
|---|---|
| [Claude Code](https://claude.com/claude-code) (Anthropic, Claude Opus models), in VS Code | Coding assistant for both of us. Scaffolding, AWS/SAM plumbing, API handlers, the React frontend, tests and docs. It ran in a custom "Mentor" output style (`.claude/output-styles/mentor.md`) for Rathish: the core algorithms in `.claude/learning/LEARNING_PLAN.md` were written by us or built in pair mode, and Claude reviewed them. |
| [Claude](https://claude.ai) (claude.ai chat) | Planning, architecture discussion, and help drafting the write-up. |

We kept a private task-by-task log of what the AI generated and what we wrote (not published in this repo).
We used no AI image, video or voice generation: the UI uses emoji and CSS, and the map tiles come from OpenStreetMap.

**AI inside the product (runtime, not build tools)**

- Amazon Bedrock (Nova Lite) through Strands Agents: turns chat into preferences, explains plans, writes alerts.
- Groq-hosted Llama 3.3 70B (OpenAI-compatible API): stand-in while Bedrock was blocked on our account.
- Every agent has a deterministic fallback. The plan itself is always computed by plain Python (`backend/src/core/engine.py`), never by an LLM.
