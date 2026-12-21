# Converge integration contracts (v2)

This file is the single source of truth for every shape that crosses a module boundary.
`types.ts` (frontend) and `backend/layers/common/converge_common/models.py` (backend) mirror it.
**Changing anything here needs a `contracts/*` branch approved by both Vimal and Rathish.**

Conventions
- All times are **Unix epoch seconds (UTC)** in fields ending in `Epoch`, `ts`, `depart`, `arrive`, `sentAt`, `createdAt`.
  Display in IST (`Asia/Kolkata`) in the UI only.
- Money is **integer INR** (no paise). Durations are **seconds** unless the field name ends in `Min`.
- IDs: `groupId` = 8 hex chars; `memberId` = lowercase slug of the name (`a-z0-9-`, max 30); `runId` = `<groupId>-<epoch>`.
- JSON keys are camelCase. Enum values are UPPER_SNAKE except `mode`, `label`, `type` and city codes.

---------------------------------------------------------------------------------------------------
## 1. Enums and constants

| Name | Values |
|---|---|
| `CityCode` | `DEL` Delhi, `CCU` Kolkata, `BOM` Mumbai, `BLR` Bengaluru, `HYD` Hyderabad, `MAA` Chennai (see `cities.json`) |
| `Destination` | `GOA` (demo scope) |
| `Mode` | `flight`, `train`, `bus` |
| `Relaxation` | `noOvernight`, `budget+15%`, `modes+flight`, `modes+bus`, `modes+train` |
| `DealConcession` (C3) | every `Relaxation` + `budget+30%`, `dates-1d` (leave 1 day earlier), `dates-2d` (2 days earlier), `later+1d` / `later+2d` (arrive up to 1 / 2 days later) |
| `GroupStatus` | `COLLECTING`, `PLANNING`, `PLANS_READY`, `STALE_PLANS`, `PLANNING_FAILED`, `LOCKED`, `TRAVELLING`, `ARRIVED` |
| `MemberStatus` | `SUBMITTED`, `NEEDS_INFO`, `INTERVIEWING` (v2, rooms only) |
| `PlanLabel` | `tightest`, `cheapest`, `safest`, `fairest` |
| `JourneyStatus` | `PLANNED`, `BOOKED`, `TRAVELLING`, `REPLANNED`, `ARRIVED`, `CANCELLED` |
| `SignalType` | `gps`, `checkin`, `official`, `arrived`, `cancelled` |
| `CheckinStatus` | `moving`, `crawling`, `stuck` |
| `AlertLevel` | `WATCH`, `HEADS_UP`, `ACT` |
| `FogSource` (v1.1) | `metar`, `forecast`, `baseline`, `demo` |
| `AlternativeKind` (v1.1) | `stay`, `reroute`, `planB`, `shiftMeetup` |
| `ProposalType` | `planB`, `shiftMeetup`, `reroute`, `stay` (v1.1) |
| `ProposalStatus` | `PENDING`, `ACCEPTED`, `REJECTED`, `EXPIRED` |
| Limits | max 12 members per group; min 2 submitted members to plan; free text max 1500 chars |

Group status transitions (only these):
`COLLECTING → PLANNING → PLANS_READY | PLANNING_FAILED`; `PLANS_READY → STALE_PLANS` (member edits);
`STALE_PLANS | PLANNING_FAILED → PLANNING`; `PLANS_READY → LOCKED` (consensus, conditional write);
`LOCKED → TRAVELLING` (first gps/checkin/official signal); `TRAVELLING → ARRIVED` (all journeys arrived).

---------------------------------------------------------------------------------------------------
## 2. Domain objects

### Option (one journey from a city to Goa) — produced by `tools/mockdata`, stored in S3 `data/options.json`
```json
{ "optionId": "DEL-train-22-3", "origin": "DEL", "destination": "GOA", "mode": "train",
  "depart": 1766397840, "arrive": 1766493240, "departLocal": "2026-12-22T10:54:00+05:30",
  "arriveLocal": "2026-12-23T13:24:00+05:30", "duration": 95400, "price": 2510, "overnight": true,
  "arrivalPoint": "Madgaon station", "seatsLeft": 14,
  "risk": { "mu": 5.02, "sigma": 0.9, "pCancel": 0.046, "fogExposure": 0.9 } }
```
`risk` = delay model: with probability `pCancel` the journey is cancelled, else delay minutes ~ LogNormal(`mu`, `sigma`).
v2.4: optional `source`: `"api"` (real schedule and fare from the flights API), `"timetable"` (real train timetable from
datameet, fare estimated) or `"mock"` (synthetic dataset). Absent = treat as `"mock"`. The UI labels non-API options.

### Member
```json
{ "memberId": "rohan", "name": "Rohan", "email": "rohan@example.com", "origin": "DEL", "budget": 3000,
  "hard": { "modes": ["train"], "noOvernight": false },
  "soft": { "weights": { "cost": 60, "time": 20, "comfort": 20 } },
  "relaxable": ["modes+flight", "budget+15%"], "status": "SUBMITTED", "version": 1766300000 }
```
`soft.weights` are integers summing to 100. `hard.earliestDepart` / `hard.latestArrive` (epoch) are optional.
C3: optional `hard.avoid: [{ "mode": Mode, "date": "YYYY-MM-DD" }]` = journeys the member declined in the chat (that mode,
departing that IST day). The planner skips exactly those; other days and other modes stay allowed.

### Plan
```json
{ "label": "safest",
  "legs": { "<memberId>": Option, "...": Option },
  "window": { "start": 1766480000, "end": 1766490000, "span": 10000 },
  "target": 1766497200,
  "risk": { "pAllByTarget": 0.81, "pAnyCancelled": 0.06, "expectedWaitMin": 95.2 },
  "fair": { "regret": { "<memberId>": 0.41 }, "maxRegret": 0.62, "worstOff": "sana" },
  "totalCost": 21840 }
```

### Offer (negotiation)
```json
{ "member": "sana", "concession": "noOvernight", "gain": 3.4, "compensationPerOther": 0, "plan": Plan }
```
`concession` is a `DealConcession` (C3; it was `Relaxation`). C3 PlanSet field (optional, feasible plan sets): `"dayPlans": [{ "date": "YYYY-MM-DD", "score", "onTimePct", "tourism", "plan": Plan }]`
= the arrival days in the room's range ranked best first by `core/days.rank_days` (0.60 fog-adjusted on-time chance +
0.25 MOCK tourism calendar + 0.15 cheapness). The chat proposes `day:0` and moves to the next day when someone says no.

`gain` is a number, or the string `"unlocks a plan"` when the group had no plan before. `compensationPerOther` may be `null`.

C3 (optional, written by `core/concessions.find_deals`): `"concessions": [{ "member", "concession" }]` lists every change
the deal needs (one or two; the first equals `member`/`concession`), `"cost"` is the total ask (lower = smaller; budget
changes weigh most), and `"chipIn": [{ "member", "amountInr", "overBudgetInr" }]` is the exact share each other member is
asked to pay towards the extra cost of the people who concede (`overBudgetInr` = how far it takes them past their budget,
0 if not). `compensationPerOther` equals `amountInr` and is no longer null just because a share exceeds someone's budget.

### PlanSet (DynamoDB `PLANSET#<runId>`, returned by `GET /plans`)
```json
{ "planSetId": "a1b2c3d4-1766300000", "feasible": true, "blocked": [], "plans": [Plan, ...],
  "offers": [Offer, ...], "explanation": "Plain-language summary...", "explanationFallback": false,
  "weatherConfidence": "live", "createdAt": 1766300100 }
```

### Journey (DynamoDB `JOURNEY#<memberId>`) — created by `prepare_travel`, updated by the monitor
```json
{ "memberId": "rohan", "optionId": "DEL-train-22-3", "bookedOptionId": null, "origin": "DEL", "mode": "train",
  "depart": 1766397840, "scheduledArrive": 1766493240, "arrivalPoint": "Madgaon station",
  "status": "PLANNED", "fogLevel": 0.9,
  "estimator": { "delayMean": 0, "delayVar": 360000, "t": 1766397840, "stalenessMin": 0, "cancelled": false } }
```
`estimator.delayMean` seconds, `estimator.delayVar` seconds². `null` estimator = not started.

### Signal (DynamoDB `SIGNAL#<memberId>#<ts>#<rand4>`, TTL 3 days)
```json
{ "type": "checkin", "ts": 1766420000, "source": "checkin", "status": "crawling", "delaySec": null, "lat": null, "lon": null }
```
`source` ∈ `gps | checkin | official` (derived from `type`; `arrived`/`cancelled` use `official`).

### Assessment (DynamoDB `ASSESS#<epoch>`, TTL 7 days)
```json
{ "assessmentId": "1766421000", "worst": "rohan",
  "perMember": { "rohan": { "pMiss": 0.64, "etaEpoch": 1766511240 } },
  "estimates": { "rohan": { "delayMin": 300, "sdMin": 42, "stalenessMin": 35, "cancelled": false, "arrived": false } } }
```

### Proposal (DynamoDB `PROPOSAL#<epoch>`, TTL 7 days)
```json
{ "proposalId": "1766421005", "type": "planB", "member": "rohan", "option": Option, "newTargetEpoch": null,
  "status": "PENDING", "confirmId": "9f8e7d6c5b4a", "message": { "subject": "...", "text": "..." }, "createdAt": 1766421005 }
```

### Alert state (DynamoDB `ALERT`)
```json
{ "level": "HEADS_UP", "sentAt": 1766421000 }
```

---------------------------------------------------------------------------------------------------
## 3. DynamoDB single table

`PK = GROUP#<groupId>`; attribute `ttl` (epoch) enables expiry.

| SK | Object | Writer (owner) | Readers |
|---|---|---|---|
| `META` | Group (see §4 `GroupView` + `inviteToken`, `organiserEmail`, `apiBaseUrl`, `frontendUrl`, `currentPlanSet`, `lockedChoice`, `lastError`) | API (V2); status fields by Planning SM (R2) and prepare_travel / monitor (R3) | all |
| `MEMBER#<memberId>` | Member | API (V2) | R2, R3 |
| `RUN#<runId>#OPTIONS` | `{ "options": [Option] }` (TTL 14 d) | R2 | R2 |
| `PLANSET#<runId>` | PlanSet | R2 (+ `explanation` by R4 agent) | API |
| `VOTE#<planSetId>#<memberId>` | `{ memberId, choice, at }` | API (V2) | API |
| `LOCKED_PLAN` | `{ plan: Plan, choice, backups: { memberId: Option & { needsConcession?: Relaxation } } }` | R3 `prepare_travel` | R3 |
| `JOURNEY#<memberId>` | Journey | R3 (create/estimate/apply); API sets `status=ARRIVED`, `bookedOptionId` | API `/live` |
| `SIGNAL#<memberId>#<ts>#<rand4>` | Signal | API (V2) | R3 |
| `ASSESS#<epoch>` | Assessment | R3 | API `/live`, R4 |
| `NOTICE#TRAVEL_DAY` | `{ sentAt }` (v2.5, TTL 7 d): the travel-day email went out (written once, conditional put) | R3 monitor (Estimate) | R3 |
| `PROPOSAL#<epoch>` | Proposal | R3 | API `/live`, `/respond`, R4 |
| `CONFIRM#<confirmId>` | `{ taskToken, proposalId }` (TTL 2 d) | R3 | API `/confirm`, `/respond` |
| `ALERT` | Alert state | R3 | API `/live` |
| `LOCK` | `{ owner, expiresAt }` | R3 | R3 |
| `AGENT_USAGE` | `{ calls }` | R4 | R4 |

---------------------------------------------------------------------------------------------------
## 4. REST API (owner: Vimal, V2) — base URL = stack output `ApiUrl`

All `/groups/{groupId}/**` routes require header `X-Invite-Token`. Errors: `{ "error": "message", "details"?: any }` with
400 (validation), 403 (token), 404, 409 (wrong state), 410 (expired link). CORS `*`.

| # | Method & path | Request body | 2xx response |
|---|---|---|---|
| 1 | `POST /groups` | `{ name, destination?="GOA", event?, arriveFrom (ISO), arriveTo (ISO), meetupTarget? (ISO), quorum?, deadline? (ISO), organiserEmail, organiserName, frontendUrl }` | 201 `{ groupId, inviteToken, inviteUrl }` |
| 2 | `GET /groups/{groupId}` | – | 200 `{ group: GroupView, members: MemberSummary[] }` |
| 3 | `POST /groups/{groupId}/members` | `{ name, email?, origin, budget, modes?, noOvernight?, weights?, relaxable?, freeText? }` | 200 `{ memberId, status, followUp: string|null, understood: { hard, soft, relaxable } }` |
| 4 | `POST /groups/{groupId}/plan` | `{}` | 202 `{ runId }` · 400 `{ error, details: { waitingFor: memberId[] } }` · 409 if PLANNING |
| 5 | `GET /groups/{groupId}/plans` | – | 200 `{ status: GroupStatus, planSet: PlanSet|null, lastError?: string }` |
| 6 | `POST /groups/{groupId}/votes` | `{ memberId, choice }` where choice = PlanLabel \| `offer:<index>` \| `veto` | 200 `{ tally: {choice: n}, votes, of, locked, winner }` |
| 7 | `PUT /groups/{groupId}/journeys/{memberId}` | `{ optionId, arriveEpoch? }` | 200 `{ ok: true }` |
| 8 | `POST /groups/{groupId}/journeys/{memberId}/signals` | `{ type, ts?, status?, delaySec?, lat?, lon? }` | 202 `{ ok: true }` |
| 9 | `GET /groups/{groupId}/live` | – | 200 `LiveView` |
| 10 | `POST /groups/{groupId}/proposals/{proposalId}/respond` | `{ memberId, accept: boolean, alternativeIndex?: 0\|1 }` (v1.1) | 200 `{ recorded: true }` · 410 if already answered |
| 11 | `GET /confirm?g=&c=&a=yes\|no&i=0\|1` (v1.1: `i` = alternative index) | – | 302 redirect to `{frontendUrl}/g/{g}/trip?confirmed=yes\|no` (or 410 HTML page) |

`GroupView`
```json
{ "groupId": "a1b2c3d4", "name": "NYE Goa", "destination": "GOA", "event": "New Year party",
  "arriveFromEpoch": 1766341800, "arriveToEpoch": 1766601000, "meetupTargetEpoch": 1766500000,
  "quorum": 6, "deadlineEpoch": null, "status": "PLANS_READY", "organiserName": "Arjun",
  "currentPlanSet": "a1b2c3d4-1766300000", "lockedChoice": null, "createdAt": 1766290000 }
```
`MemberSummary` = `{ memberId, name, origin, status, version }` (never emails).

`LiveView`
```json
{ "status": "TRAVELLING", "meetupTargetEpoch": 1766500000,
  "alert": { "level": "ACT", "sentAt": 1766421000 },
  "journeys": [ { "memberId": "rohan", "name": "Rohan", "origin": "DEL", "mode": "train", "optionId": "DEL-train-22-3",
                  "depart": 1766397840, "scheduledArrive": 1766493240, "arrivalPoint": "Madgaon station", "status": "TRAVELLING",
                  "estimate": { "delayMin": 300, "sdMin": 42, "stalenessMin": 35, "cancelled": false },
                  "pMiss": 0.64, "etaEpoch": 1766511240,
                  "lastSignal": { "type": "checkin", "ts": 1766420000, "status": "crawling" } } ],
  "pendingProposal": Proposal | null,
  "updatedAt": 1766421000 }
```
`estimate.delayMin = round(estimator.delayMean/60)`, `sdMin = round(sqrt(estimator.delayVar)/60)`; `pMiss`/`etaEpoch` from the latest Assessment; `null` before monitoring starts.

---------------------------------------------------------------------------------------------------
## 5. Lambda-to-Lambda and Step Functions contracts

| Caller → callee | Input | Output |
|---|---|---|
| API (V2) → `PlanningStateMachine` (R2) | `{ "groupId", "runId" }` | writes PLANSET, sets META `status`, `currentPlanSet` |
| API (V2) → `AgentFunction` (R4), sync | `{ "mode": "capture", "groupId", "text", "form": <request body> }` | `{ hard, soft, relaxable, followUp, usedFallback }` |
| Planning SM → `AgentFunction` | `{ "mode": "mediate", "groupId", "planSetId" }` | `{ explanation, usedFallback }` **and** writes `explanation`, `explanationFallback` into PLANSET |
| Monitor SM → `AgentFunction` | `{ "mode": "compose_alert", "level", "groupId", "assessmentId", "proposalId"? }` | `{ subject, text }` |
| API (V2) → `PrepareTravelFunction` (R3), sync, on lock | `{ "groupId", "choice" }` | `{ journeys: n, backups: n, meetupTargetEpoch }`; writes LOCKED_PLAN, JOURNEY#*, META.meetupTargetEpoch |
| EventBridge Scheduler → `MonitorStateMachine` (R3) | `{ "groupId" }` | updates JOURNEY, ASSESS, ALERT, PROPOSAL, CONFIRM; may set META `ARRIVED` |
| API (V2) → Step Functions task token | `SendTaskSuccess(output={"accepted":true})` / `SendTaskFailure(error="Rejected")` | monitor continues |

Schedule (created by API on lock): name `converge-<groupId>`, group = env `SCHEDULE_GROUP`, `rate(15 minutes)`,
end date = `arriveToEpoch + 1 day`, target = Monitor SM with input `{"groupId": "<groupId>"}`.

SNS: one topic; every subscription has filter policy `{"groupId": ["<groupId>"]}`; every publish sets message attribute `groupId`.

---------------------------------------------------------------------------------------------------
## 6. Environment variables

Backend (set in `backend/template.yaml` Globals unless noted): `TABLE_NAME`, `DATA_BUCKET`, `ALERTS_TOPIC_ARN`, `STAGE`;
API only: `PLANNING_SM_ARN`, `MONITOR_SM_ARN`, `SCHEDULER_ROLE_ARN`, `SCHEDULE_GROUP`, `AGENT_FUNCTION_NAME`, `PREPARE_TRAVEL_FUNCTION_NAME`;
Agent only: `MODEL_ID`, `MAX_AGENT_CALLS_PER_GROUP`; AlertPolicy only: `CONFIRM_TIMEOUT_SECONDS`.

Frontend (`frontend/.env`): `VITE_API_URL`, `VITE_USE_MOCKS` (`true` = serve `shared/contracts/fixtures/*` instead of calling the API).

---------------------------------------------------------------------------------------------------
## 7. v1.1 — Forward delay forecast and in-transit replanning

Additive changes; nothing in §1–§6 was removed. Owners: R1/R3/R4/R5 Rathish, V1/V2/V5 Vimal.

### 7.1 Route hubs — `shared/contracts/hubs.json` (MOCK, owner R5)
`routes["<origin>-<mode>"]` = ordered hubs `{ code, name, lat, lon, progress (0..1 of scheduled duration), airport|null,
metarIcao|null, roadKmToGoa, transferMinToAirport|null, fogZone }`, plus `destination`, `taxi` (kmPerHour, pricePerKm,
pickupMin, risk), `fogDelayTable` (fog → extra minutes and sd per scheduled hour) and `fogNightBaseline`.
The seed script uploads it to S3 as `data/hubs.json` (Lambdas read it from there).
Hub airports may appear as `Option.origin` in `data/options.json` (e.g. `BDQ` flights to Goa). `Option.origin` is therefore
a CityCode **or** a hub airport code.

**v2.2 — real route stops (`data/routes.json`, owner R5, built by `tools/routes/build_routes.py`).** Same hub shape, keyed
`"train:<number>:<CITY>"` (real halts and timetable progress from datameet/railways, CC0), `"bus:<CITY>"` (OSRM road route,
OpenStreetMap ODbL, sampled every 1/8 of the distance, named after the nearest major station) and `"flight:<CITY>"`
(departure airport). `fogZone` there is a latitude heuristic. Which stops a journey uses (`fog.journey_hubs`):
`FOG_MODE=live` → its `routes.json` entry (key from `optionId` / origin / mode) if present, else `hubs.json`;
`FOG_MODE=demo` → always `hubs.json` (MOCK, so the scripted demo story is unchanged).
**Planning (live):** WeatherRisk sets each option's `risk.fogExposure` to the time-weighted Open-Meteo fog at its stops
at the hours they are passed (16-day forecast, baseline beyond it) and swaps it into the mock delay model with the
generator's coefficients (no double counting). The run item records `fogSource: "route"`; `fogForecast[city]` = mean
route fog of that city's options. Demo mode, or no routes.json: the v1 origin-city adjustment.
**Monitor:** `FogPoint` may carry `name`, `lat`, `lon` of the stop so the UI can draw the real route.

### 7.2 Segment and Alternative
```json
Segment     = { "mode": "train|flight|bus|taxi", "from": "BRC", "to": "GOA", "depart": 1766500000, "arrive": 1766505000,
                "price": 5400, "risk": Risk, "label": "Flight BDQ→GOI 17:40" }
Alternative = { "kind": "stay|reroute|planB|shiftMeetup", "via": "BRC"|null, "segments": [Segment],
                "arriveEpoch": 1766505000, "extraCost": 6200, "pOnTime": 0.85,
                "needsConcession": Relaxation|null, "newTargetEpoch": number|null, "score": 0.42,
                "summary": "Get off at Vadodara (14:50), fly 17:40, reach Goa 19:05" }
```
`stay` = keep the current journey (segments may be empty). `extraCost` is relative to the booked journey (≥ 0, refunds ignored).

### 7.3 Proposal (extended)
New optional fields: `alternatives: Alternative[]` (1–2, best first), `chosenIndex: 0|1|null`,
`message: { subject, text, travellerSubject, travellerText }`. `type` = kind of `alternatives[0]`.
For `planB`/`reroute`, `option` stays null in v1.1 (use `alternatives`). Old `planB` proposals with `option` remain valid.

### 7.4 Assessment and LiveView (extended)
`Assessment.perMember[m]` adds `forecastDelayMin`, `forecastSdMin`, `nextHub` (code|null) and
`fogAhead: [{ "hub": "BRC", "at": epoch, "fog": 0.85, "source": FogSource }]`.
`LiveJourney` adds `forecast: { delayMin, sdMin } | null`, `nextHub: string | null`, `fogAhead` (same shape).
`etaEpoch` and `pMiss` are now based on the **forecast** (delay so far + predicted delay ahead).
v2.3: `LiveJourney.lastFix: { lat, lon, ts } | null` = the member's newest `gps` signal with coordinates from the last 6 h
(null if none). The map draws the traveller there; without it the marker falls back to the timetable estimate.

### 7.5 Notifications
Every SNS publish sets attributes `groupId` and `audience` (`"group"` or a memberId).
Subscriptions use filter policy `{"groupId":["<g>"],"audience":["group","<memberId>"]}` (organiser: `["group","organiser"]`).
Act-now replans publish twice: group text (`audience=group`) and traveller text (`audience=<member>`).
Confirm links carry `i=<alternativeIndex>`; `/respond` takes `alternativeIndex` (default 0).
Applying an accepted proposal uses `alternatives[chosenIndex]`.

### 7.6 Fog source and demo override
Core functions read env `FOG_MODE` = `live` (default) or `demo`. In `demo`, fog comes from
`fixtures/fog_scenario.json` (uploaded by the seed script to S3 `data/fog_scenario.json`) → `fogOverride[hubCode]` = list of `{ "fromLocal": "HH:MM", "toLocal": "HH:MM", "fog": 0..1 }`
(IST, applied every day). In `live`: METAR for the next 2 h where `metarIcao` exists, else Open-Meteo hourly visibility,
else `fogNightBaseline`. Fog level = clamp((2000 − visibility m) / 1800, 0, 1).

---------------------------------------------------------------------------------------------------
## 8. v2 — Login, rooms and the chat-first planner

Additive: §1–§7 stay valid and the old flow (`POST /groups`, invite links, forms, votes) keeps working.
A **room** is a Group that has `roomCode` and `chatPhase`; a group without `chatPhase` is a v1 group.
Owners: auth, REST and UI = Vimal (V6/V7); interview and mediator agents = Rathish (R6/R7).

### 8.1 Auth
Cognito User Pool (email sign-in). The new `/rooms/**` and `/me/**` routes use a Cognito authorizer:
header `Authorization: Bearer <idToken>`. The caller is the token's `sub`, `name` (fallback: email local part) and `email`.
Old routes keep `X-Invite-Token`; `/confirm` stays unauthenticated. A caller who is not a member of the room gets 403.

### 8.2 Enums and constants
| Name | Values |
|---|---|
| `ChatPhase` | `INTERVIEW`, `GROUP_CHAT`, `FINALIZING`, `LOCKED` |
| `MessageKind` | `text`, `welcome`, `question`, `summary`, `suggestion`, `finalize`, `system` |
| `Stance` | `OK`, `NOT_OK`, `UNKNOWN` |
| `InterviewSlot` | `origin`, `modes`, `budget`, `availability`, `noOvernight`; `weights`, `relaxable` (optional). Free text first (R11): the welcome asks for everything in the member's own words, every reply is parsed for every slot, and only `origin`, `budget` and (if no date was given) `availability` are followed up. `modes` defaults to all; `noOvernight` is asked in the member's private chat only when a proposed plan puts them on an overnight journey |
| Room code | 6 chars from `ABCDEFGHJKMNPQRSTUVWXYZ23456789` (no 0/O/1/I/L), shown and stored upper-case |
| Limits | chat text max 1000 chars; trip length 1–10 days; max 12 members per room |

Chat phase transitions (only these): `INTERVIEW → GROUP_CHAT` (last member SUBMITTED, agent, conditional write);
`GROUP_CHAT → FINALIZING` (every stance OK on `currentProposal`, agent); `FINALIZING → GROUP_CHAT` (someone turns NOT_OK
or a constraint changes, agent; FINALIZE# items are cleared); `FINALIZING → LOCKED` (every member finalized, API).

### 8.3 Room fields on META (`GROUP#<groupId>`, SK `META`)
New: `roomCode`, `tripStartEpoch`, `tripEndEpoch` (00:00 IST of the start/end date), `budgetPerPerson` (int INR),
`chatPhase`, `currentProposal` = `{ "planSetId", "choice" }` | null (choice = PlanLabel | `offer:<i>` | `day:<i>`; `day:<i>` = `PlanSet.dayPlans[i]`, C3), `organiserSub`.
On create the API also sets the v1 fields so the engine is unchanged: `arriveFromEpoch = tripStartEpoch`,
`arriveToEpoch = tripEndEpoch` (everyone arrives by the start of the last day), `meetupTargetEpoch = arriveToEpoch`
(replaced by the plan's target on lock, as in v1), `quorum = 0` (= all members), `destination = "GOA"` (mock timetables
only cover Goa), `status = COLLECTING`, `organiserName` = creator's name, no `inviteToken` needed.

### 8.4 New items
| PK | SK | Item | Writer | Readers |
|---|---|---|---|---|
| `ROOMCODE#<code>` | `META` | `{ groupId }` (conditional put, retry on collision) | API | API |
| `USER#<sub>` | `ROOM#<groupId>` | `{ groupId, memberId, name, roomCode, joinedAt }` | API | API |
| `GROUP#<g>` | `MEMBER#<m>` | v1 Member + `userSub`; status `INTERVIEWING` on join, `SUBMITTED` when the interview is confirmed | API (join), agent R6 (prefs) | all |
| `GROUP#<g>` | `MSG#<msgId>` | ChatMessage (TTL 14 d) | API (user messages), agent R6/R7 (agent messages) | API |
| `GROUP#<g>` | `INTERVIEW#<m>` | Interview state | agent R6 | agent |
| `GROUP#<g>` | `STANCE#<m>` | Stance | agent R7 | agent, API (finalize check) |
| `GROUP#<g>` | `FINALIZE#<m>` | `{ at, proposal: { planSetId, choice } }` | API | API, agent (clears on FINALIZING → GROUP_CHAT) |

`memberId` in rooms = slug of the token name, made unique in the room with `-2`, `-3`, … The same `sub` always gets the same memberId.
`msgId` = `<epoch ms, 13 digits>-<rand4 hex>` (sorts by time); SK `MSG#<msgId>`.

### 8.5 Shapes
```json
ChatMessage = { "msgId": "1797683400123-a1f3", "ts": 1797683400, "channel": "group" | "private:<memberId>",
                "author": "<memberId>" | "agent", "kind": MessageKind, "text": "…", "data": object | null }
Interview   = { "slots": { "origin"?: CityCode, "modes"?: [Mode], "budget"?: int, "earliestDepart"?: epoch,
                           "latestArrive"?: epoch, "noOvernight"?: bool, "weights"?: Weights, "relaxable"?: [Relaxation] },
                "missing": [InterviewSlot], "done": bool, "turns": int, "lastAnsweredMsgId": string | null,
                "declinedChipIn"?: bool }   // C3: set in the group chat when the member says no to a chip-in
Stance      = { "stance": Stance, "proposal": { "planSetId", "choice" }, "reason": "…", "at": epoch }
```
`data` by kind: `question` → `{ "slot": InterviewSlot, "choices"?: [string] }` (quick-reply chips; a click sends the chip text);
`summary` (private) → `{ "member": Member }` + `choices: ["Looks right", "Change something"]`;
`summary` (group) → `{ "members": [{ memberId, name, origin, modes, budget, earliestDepart?, latestArrive?, noOvernight }] }`;
`suggestion` (private only) → `{ "offerIndex": int | null, "concession": Relaxation | null, "choice": PlanLabel | "offer:<i>" | null, "choices"?: [string], "chipInInr"?: int }` (`chipInInr` set = a chip-in request, C3);
`finalize` (group only) → `{ "planSetId", "choice" }`; other kinds → `null`.
Private channels are readable only by their member; the API resolves `channel=private` to the caller's own memberId.

### 8.6 REST (owner Vimal) — JSON, CORS `*`, errors as §4
| # | Method & path | Request body | 2xx response |
|---|---|---|---|
| 12 | `POST /rooms` | `{ name, destination?="GOA", tripStart: "YYYY-MM-DD", tripEnd: "YYYY-MM-DD", budgetPerPerson }` | 201 `{ groupId, roomCode }` (creator auto-joins) |
| 13 | `POST /rooms/join` | `{ roomCode }` | 200 `{ groupId, memberId }` · 404 unknown code · 409 chatPhase ≠ INTERVIEW or room full |
| 14 | `GET /me/rooms` | – | 200 `{ rooms: [{ groupId, name, roomCode, chatPhase, memberId }] }` |
| 15 | `GET /rooms/{groupId}` | – | 200 `RoomView` |
| 16 | `GET /rooms/{groupId}/messages?channel=group\|private&since=<msgId>` | – | 200 `{ messages: ChatMessage[] (oldest first, max 100, msgId > since), chatPhase }` |
| 17 | `POST /rooms/{groupId}/messages` | `{ channel: "group" \| "private", text }` | 202 `{ msgId }` · 409 `group` during INTERVIEW |
| 18 | `POST /rooms/{groupId}/finalize` | `{}` | 200 `{ finalizedBy: memberId[], of, locked }` · 409 chatPhase ≠ FINALIZING |

`RoomView`
```json
{ "group": GroupView, "roomCode": "K7M2QX", "tripStartEpoch": 1798050600, "tripEndEpoch": 1798309800,
  "budgetPerPerson": 5000, "chatPhase": "INTERVIEW", "currentProposal": null,
  "members": [ MemberSummary + { "finalized": false } ], "me": "rohan" }
```
Finalize: the API writes `FINALIZE#<caller>` with the current proposal. When every member has a FINALIZE# for the same
`currentProposal`, the API locks with `choice` through the v1 lock path (PrepareTravelFunction + monitor schedule, §5),
sets `status = LOCKED` and `chatPhase = LOCKED` (conditional write, so it happens once). The UI then opens `/g/<groupId>/trip`.

### 8.7 API → AgentFunction (async, `InvocationType=Event`; the API never waits)
| When | Event |
|---|---|
| after join, and after each `private` message while the caller's status is `INTERVIEWING` | `{ "mode": "interview", "groupId", "memberId" }` |
| after each `group` message, and each `private` message once the caller is `SUBMITTED` | `{ "mode": "chat_turn", "groupId", "memberId", "msgId" }` |
| end of PlanningStateMachine for a room (after Mediator) | `{ "mode": "plans_ready", "groupId", "planSetId" }` (R7, Rathish's state machine) |
The agent replies only by writing ChatMessages (and MEMBER / INTERVIEW# / STANCE# / META.chatPhase / META.currentProposal).
The agent starts PlanningStateMachine itself when the last member submits (`{ groupId, runId }`, as §5).
Events may repeat or arrive out of order: the agent answers each user msgId at most once.

### 8.8 Environment variables (v2)
API: `USER_POOL_ID` (authorizer), plus the v1 set. Agent: `PLANNING_SM_ARN_PARAM` = SSM parameter name `/converge/<stage>/planning-sm-arn` holding the PlanningStateMachine ARN (an SSM indirection avoids a CloudFormation circular dependency).
Frontend: `VITE_USER_POOL_ID`, `VITE_USER_POOL_CLIENT_ID`. With `VITE_USE_MOCKS=true` login is skipped (fake user) and
`/rooms/**` serves `fixtures/room.json` and `fixtures/messages.json` (filter by `channel`).

## 9. v2.1 — Moments feed (photos + updates while travelling)

A group feed shown on the trip page. **Manual** moments are posted by travellers (optional photo, note, current stop).
**Automatic** moments are written by the monitor (`assess_risk`, Rathish) when something notable happens.

### 9.1 Storage
| SK | What | Writer | Reader |
|---|---|---|---|
| `MOMENT#<ts>#<momentId>` | Moment (TTL 30 days) | API (manual), R3 `assess_risk` (auto) | API `GET /moments` |
| `MOMENTKEY#<memberId>#<eventKey>` | dedupe marker for auto moments, written with `attribute_not_exists(PK)` (TTL 30 days) | R3 | R3 |
| `MOMENTSTATE#<memberId>` | last reported `{ delayMin, nextHub, fog, status, optionId }` (TTL 30 days) | R3 | R3 |

Photos live in the private **MomentsBucket** (not DataBucket: it needs browser CORS, a 30-day expiry and its own
least-privilege policy) under `moments/<groupId>/<momentId>.<jpg|png>`. They are never public: the API returns a
presigned GET URL (`photoUrl`, valid 15 min) with each moment.

### 9.2 Shapes
```ts
type MomentSource = "member" | "converge";
type MomentEvent = "hub" | "delay" | "fog" | "reroute" | "arrived";      // auto moments only
Moment = { momentId, memberId, name, source, text, stop: string | null, ts,
           photoKey: string | null, photoUrl: string | null,             // photoUrl only in API responses
           event: MomentEvent | null }
```
Auto event keys (one moment per member per key): `hub:<hubCode>` (passed a hub), `delay:<15-min bucket>` (current delay
moved ≥ 15 min since the last delay moment), `fog:<hubCode>:<clear|moderate|dense>` (fog band at the next hub changed),
`reroute:<optionId>` (journey REPLANNED after an accepted Plan B), `arrived`. Text is templated, e.g.
"Rohan passed Vadodara, 40 min behind", "Fog clearing near Panvel".

### 9.3 REST (owner Vimal) — same auth as `/live` (invite token or room membership)
| # | Method + path | Request | Response |
|---|---|---|---|
| 19 | `GET /groups/{groupId}/moments` | – | 200 `{ moments: Moment[] }` newest first, max 100 |
| 20 | `POST /groups/{groupId}/moments/upload` | `{ memberId, contentType: "image/jpeg" \| "image/png" }` | 200 `{ momentId, photoKey, upload: { url, fields }, maxBytes: 5242880, expiresIn: 300 }` |
| 21 | `POST /groups/{groupId}/moments` | `{ memberId, text, stop?, momentId?, photoKey? }` | 201 `Moment` · 400 bad text / photo not uploaded |

Upload is a **presigned POST** (not PUT): only a POST policy lets S3 itself enforce the limits. Conditions:
`key` = photoKey exactly, `Content-Type` = contentType exactly, `content-length-range` 1..5 MB. The client posts
`fields` + `file` as multipart/form-data to `url`, then calls #21 with the same `momentId` and `photoKey`; the API
checks the object exists (HeadObject) before saving. `text` 0–140 chars (required if no photo), `stop` ≤ 60 chars.
In a room, the caller may only post as their own memberId.
