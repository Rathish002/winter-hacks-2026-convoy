# Problems we faced (and how we fixed them)

A running log for the writeup and the demo video. Newest at the bottom of each section.
Each entry lists the problem, its cause and the fix. Fixes that are still open live in `fixesforthefuture.md`.

## Design and algorithms (R3 travel pipeline)

| # | Problem | Cause | Fix |
|---|---|---|---|
| 1 | Open-Meteo fog looked up the wrong hour | Open-Meteo returns IST hourly slots, which fall on :30 UTC, not on the hour | Look up the slot that *contains* the epoch, not an exact hour match |
| 2 | Assessment record had an invented `createdAt` field | Field not in `CONTRACTS.md` | Removed it (golden rule: never invent a field) |
| 3 | `estimate` ignored signals sent before departure | Only signals after `depart` were applied | Signals before departure are used too, because the demo replays before the mock train date |
| 4 | The Kalman filter discounted the "burst" official delay reading | The plausibility gate rejected the jump as noise | Test expectation changed: demo mode must show delay above live + 45 min, not an exact value |
| 5 | Safest plan never triggered an alert (pMiss 0.002) | 10 h slack before the meetup, so fog never threatens arrival | Demo uses 3 h slack (burst) or 5 h (overnight); the simulator sets it and labels it as a DEMO SETTING |
| 6 | Wrong member flagged as worst in tests | Others hadn't "arrived" with a tight target | Added the `others_arrived()` test helper |
| 7 | Fog cleared after "stay", but members still got a warning email | Step-down in alert level was routed like a new alert | Step-downs route to WATCH (silent); an `improved` flag sends one all-clear message |
| 8 | Step Functions: traveller text dropped, a missing message crashed the run, the audience attribute was missing, ApplyPlan had no catch, "no proposal" escalated wrongly | ASL wiring bugs | Fixed in `monitor.asl.json`: ResultSelector into `$.composed`, UseTemplateMessage fallback, audience attributes, Retry/Catch → Escalate, MarkProposalExpired on timeout |
| 9 | RiskFunction couldn't write ASSESS and FOGCACHE items | It only had `DynamoDBReadPolicy` | Changed to `DynamoDBCrudPolicy` (Rathish block of the template) |
| 10 | AgentFunction couldn't read `hubs.json` | No S3 permission | Added `S3ReadPolicy` on DataBucket |

## Tests

| # | Problem | Cause | Fix |
|---|---|---|---|
| 11 | TTL float error in `store.put` | Test clock was a float | `int(store.now())` in handlers, `int(clock["t"])` in the fixture |
| 12 | `ALERTS_TOPIC_ARN` leaked between tests | Env var set globally | `monkeypatch.setenv` per test |
| 13 | `begins_with("")` query failed in a test | DynamoDB rejects an empty prefix | Query the table directly |
| 14 | Agent tests imported the wrong `handlers` module | Name clash between core and agents | Load agents' handlers via `importlib` |

## Deployment (Windows, first deploy)

| # | Problem | Cause | Fix |
|---|---|---|---|
| 15 | `aws` / `sam` "not recognized" right after install | VS Code terminal had a stale PATH, not the venv | Restart VS Code (or refresh `$env:Path`) |
| 16 | `sam build` failed: `PythonPipBuilder:ResolveDependencies - pywin32` | `strands` → `mcp` pulls in a Windows-only package, and Lambda runs Linux | `sam build --use-container` (builds inside a Linux Docker image) |
| 17 | `bash tools/seed/seed_data.sh` → `aws: command not found` | `bash` launched WSL, which has no AWS CLI | Run with Git Bash: `& "C:\Program Files\Git\bin\bash.exe" tools/seed/seed_data.sh converge-rathish` |
| 18 | Local `options.json` was stale (312 options, no BDQ) | Generated before the R5 hubs change | The seed script regenerates it (432 options) |
| 19 | Smoke test command gave a PowerShell parse error | `<ApiUrl>` placeholders typed literally; `<` is redirection in PowerShell | Use the real URL and email, without angle brackets |

## End-to-end smoke test (deployed stack)

| # | Problem | Cause | Fix |
|---|---|---|---|
| 20 | "Re-plan after concession" returned 409 | Spec mistake: voting `offer:0` locks the group immediately (`_lock_on_consensus`) | The smoke test makes the conceding member re-submit with the concession, then re-plans. Contract clarification still to do |
| 21 | `POST /groups/{id}/members` → **502** `InvalidParameter: Subscription already exists with different attributes` | SNS allows one subscription per email per topic; the organiser and Rohan used the same email with different filter policies, and `groups.subscribe_email` doesn't catch the error | Fixed in `groups.subscribe_email` (with Vimal's OK): on conflict, look up the existing subscription and merge the filters; SNS errors never 502 the API. Live probe showed you can't list a pending ARN but can re-subscribe without attributes to get it. The mocks never modelled this constraint |
| 22 | Smoke test died with `WinError 10054` (connection reset in TLS handshake) | Local network blip; the request never reached AWS (only create-group appears in the Lambda logs) | Smoke test retries connection-level errors with backoff; HTTP answers are not retried |
| 23 | Planning failed: `AccessDeniedException ... OptionsFunctionRole is not authorized to perform: dynamodb:PutItem` | R2 started writing `RUN#<runId>#OPTIONS`, but `OptionsFunction` kept `DynamoDBReadPolicy` and `WeatherRiskFunction` had no DynamoDB policy at all. Unit tests (moto) don't check IAM | Both -> `DynamoDBCrudPolicy`; audited every function in the Rathish block against its `store.*` calls |
| 24 | Replay hit ACT at step 1 and stopped with "ACT but no pending proposal"; the heads-up mail was about Sana | Demo setup set the meetup from Rohan's arrival only. In every real plan his fogged night train lands at 01:06, hours before the others (Sana's bus 08:30), so Sana had pMiss 1, became the worst member, and nothing could help her. The engine was right: with an honest meetup Rohan has ~9 h slack and a 4 h 50 min fog delay stays WATCH (that's why the plan is 'safest') | Demo setup now checks members who land after the meetup in as `arrived` through the real signals API (DEMO SETTING: "the other five are already in Goa"); smoke test picks the plan whose traveller route meets the scripted fog |
| 25 | Replay stopped at HEADS_UP: step 4 pMiss 0.57 (ACT needs 0.60) | Time compression: the replay sends signals seconds apart, so the Kalman predict step adds no uncertainty; the filter stayed at 121 +- 4 min and an official "290 min late" only moved it to 144 (gain ~0.14). In real time, 15 min of fog between signals adds ~18 min of sd | FOG_MODE=demo only: each replayed signal counts as >= 15 min (one monitor interval) after the previous one (`DEMO_SIGNAL_GAP_SEC`, travel_steps.py; engine untouched). Re-calibrated the demo slack: 4-4.5 h gives WATCH, WATCH, HEADS_UP, ACT -> default 4 h |
| 26 | ACT reached, but "ACT but no pending proposal": Replan returned hasProposal false | Proposal rule was score-only: the Vadodara flight took Rohan from 23% to 99% on time, but at Rs 5,240 on a Rs 3,000 budget its score beat "stay" by 0.043 (< PROPOSE_MARGIN 0.05), so the system stayed silent about a rescue | `pick_alternatives` also proposes an alternative that raises the on-time chance by >= 0.30 (`MIN_ON_TIME_GAIN`); order stays by score; the traveller decides about the money. Diagnosed by recomputing Replan read-only on the live data |
| 27 | Heads-up text said "about 321.0 min late" | DynamoDB numbers come back as Decimal/float | `compose._whole` rounds minutes in the alert facts |

**Result (19 Dec, 20:30 IST): `tools/e2e/smoke_test.py` PASSED on converge-rathish in 65 s** — group, 6 members, concession, plans, vote, lock, fog replay WATCH -> WATCH -> HEADS_UP -> ACT, proposal (Vadodara flight 99% / shift meetup 56%), accept, Rohan REPLANNED onto BDQ-flight-23-2.

## Lessons for the writeup
- Real AWS is stricter than mocks: SNS subscription rules and Linux-only Lambda packages only showed up on deploy.
- The deterministic engine was right; most bugs were in the *wiring* (ASL paths, IAM policies, env vars).
- Local tests can't see IAM: every time code starts writing a new item, check the function's policy.
- Replaying hours of signals in seconds changes the maths (filters trust what they think is fresh news); compensate explicitly and label it.
- A score with a margin can hide a rescue: at ACT, show options that materially raise the chance of making it, and let the person weigh the cost.
- A demo setting must be checked against the WHOLE group: tuning one member's slack hid that the safest plan absorbs the fog.
- Demo mode stays honest: fog is scripted only in demo mode, and the tight meetup slack is labelled as a DEMO SETTING.
