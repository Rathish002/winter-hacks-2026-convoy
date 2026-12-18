# Converge — v1.1 addendum: forward delay forecast + in-transit replanning

What changes: the monitor no longer assumes "no more delay after now". It **forecasts** the delay still to come, segment
by segment, from fog at the hubs ahead at the hour the train will pass them. And when a journey is at risk mid-trip, it
compares **stay / get off at a hub and fly or take a taxi / shift the meetup**, proposes the best two, and messages the
traveller personally.

Order of work (each step needs the previous one):
1. **C1 — contracts PR** (Rathish, ~20 min, Vimal approves) — tonight
2. **R1+** paste into your current R1 Claude Code session (after the five core functions) — tonight / Sat morning
3. **V1+ / V2+** (Vimal) — Sat morning, in parallel with R1+
4. **R5+** data (Rathish, mostly Claude) — Sat morning
5. **R3+** then **R4+** (Rathish) — Saturday
6. **V5+** (Vimal) — Saturday, works on fixtures until R3+ is deployed

Rows to add to `.claude/learning/LEARNING_PLAN.md` (R1 table) before pasting R1+:
```
| YOU WRITE | `forecast_arrival`: segment-by-segment forecast with time-of-passage fog and correlated uncertainty | forecasting under uncertainty; error propagation |
| YOU WRITE | `reroute_options` + `score_alternative`: generate and rank stay / reroute / shift-meetup | multimodal search; multi-criteria scoring with constraints |
| CLAUDE WRITES | fog-table lookup, taxi segment builder, alternative test fixtures | — |
```

---

## C1 · Contracts PR v1.1 (Rathish, both approve)

=====
Read `AGENTS.md`, then apply the v1.1 contract update exactly as provided; do not redesign it.
The files from `converge-transit-update.zip` are unzipped in `converge-transit-update/` at the repo root.

1. Create branch `contracts/transit-replan`.
2. Replace these files with the versions in `converge-transit-update/` (they are supersets of v1; show me a diff first and
   stop if any of the targets has local changes that the update would lose):
   `shared/contracts/CONTRACTS.md`, `shared/contracts/types.ts`, `backend/layers/common/converge_common/models.py`,
   `shared/contracts/fixtures/live_act.json`, `shared/contracts/fixtures/live_watch.json`, `shared/contracts/fixtures/fog_scenario.json`.
3. Add the new file `shared/contracts/hubs.json` and `docs/PROMPTS_ADDENDUM.md`.
4. Run `pytest backend/tests -q` (must still pass) and `npx tsc --noEmit --strict shared/contracts/types.ts` if Node is installed.
5. Delete `converge-transit-update/`. Suggest the commit message `contracts: v1.1 forward forecast and in-transit replanning`
   and the PR description (summarise §7 of CONTRACTS.md). I will commit, push and open the PR myself.
=====

---

## R1+ · Engine additions (Rathish — paste into the current R1 session, after the five core functions pass)

=====
The contracts moved to v1.1. Read `shared/contracts/CONTRACTS.md` §7 and `shared/contracts/hubs.json` now.
R1 scope grows by three engine functions. Keep Mentor rules: the YOU WRITE items below are mine — scaffold them with
signature, docstring, tests and a TODO(human) block, explain the concept, ask for my approach, and stop.
Everything stays pure Python stdlib in `backend/src/core/engine.py`; no AWS calls, no file reads (callers pass data in).

CLAUDE WRITES (implement normally, short):
- `fog_delay_rate(fog, table) -> (min_per_hour, sd_per_hour)` from `fogDelayTable` (first row with fog >= minFog).
- `taxi_segment(hub, depart_epoch, taxi_cfg) -> Segment` (duration = pickupMin + roadKmToGoa / kmPerHour h,
  price = roadKmToGoa × pricePerKm, risk = taxi_cfg.risk, label "Taxi <hub name>→Goa HH:MM–HH:MM").
- Test fixtures: a Delhi-train journey from `fixtures/plans_ready.json` (safest plan, member rohan), the DEL-train hubs,
  a fake `fog_at` that returns dense fog 00:00–09:30 IST at KOTA and 0.1 elsewhere, and a few BDQ→GOA flight Options.

YOU WRITE 1 — `forecast_arrival(estimate, journey, hubs, fog_at, now, table, corr=0.5) -> dict`
- estimate: `{delayMean (s), delayVar (s²)}` from kalman_update; journey: `{depart, scheduledArrive}`;
  hubs: ordered list from hubs.json; `fog_at(hub_code, epoch) -> (fog 0..1, source)`.
- Current progress p = clamp((now − depart) / ((scheduledArrive − depart) + delayMean), 0, 1). Remaining segments =
  [current position → next hub → … → GOA], each with scheduled minutes = Δprogress × scheduled duration.
- Walk the segments in order: time the train enters a segment = now (first) or the previous segment's predicted end;
  fog for the segment = `fog_at(segment end hub, mid-time of the segment)`; extra delay = rate × scheduled hours;
  sd = sd_rate × scheduled hours. Predicted delay accumulates (later segments start later).
- Total: `delayMean_total = delayMean + Σ extra`; variance = delayVar + Σ sd_i² + corr × (Σ sd_i)² − corr × Σ sd_i²
  (i.e. partially correlated fog: corr=0 independent, corr=1 fully shared). Never return a delay below 0.
- Return `{forecastDelayMin, forecastSdMin, etaEpoch, nextHub, fogAhead: [{hub, at, fog, source}]}` (contract §7.4).
- Tests: clear weather ahead → forecast ≈ current delay (± a few minutes recovery); dense fog at KOTA at night with the
  train before KOTA → forecast > current delay by ≥ 60 min; same fog but the train already past KOTA → no KOTA effect;
  corr=1 gives a larger sd than corr=0; result JSON-safe.

YOU WRITE 2 — `reroute_options(journey, forecast, hubs, options, member, target_epoch, now, taxi_cfg, table) -> list[Alternative]`
- Always include `stay` (segments: [], arriveEpoch = forecast eta, extraCost 0) and `shiftMeetup`
  (newTargetEpoch = forecast eta + 30 min, pOnTime computed against the new target).
- For every hub AHEAD of the current position: hub ETA = depart + progress_h × scheduled duration + forecast delay up to
  that hub (reuse forecast_arrival's per-segment accumulation or recompute). Then:
  - flights: Options with `origin == hub.airport`, `mode == "flight"`, departing ≥ hub ETA + transferMinToAirport + 40 min
    and `seatsLeft > 0` → alternative `reroute` with segments [train to hub, flight].
  - taxi: one `taxi_segment` departing at hub ETA + 20 min → alternative `reroute` with segments [train to hub, taxi].
- Respect the member's constraints: an alternative using a mode not in `hard.modes` is allowed only if the matching
  `modes+<mode>` is in `relaxable` (set `needsConcession`); taxi counts as road (allowed if "bus" is allowed or via
  `modes+bus`). Over-budget alternatives are kept only if extraCost ≤ 15% of budget and `budget+15%` is relaxable.
- `pOnTime`: Monte Carlo over the segments (reuse `sample_delay`; a segment's delay pushes all later segments; a flight
  missed because the train arrives after `depart − transfer` counts as a miss) against `target_epoch`.
- Return at most 4 candidates sorted by `score_alternative` (lowest first); each with `summary` text (no LLM).

YOU WRITE 3 — `score_alternative(alt, member, target_epoch) -> float`
- Same spirit as `personal_cost`: weights from `member.soft.weights`; cost term = extraCost / budget; time term =
  (1 − pOnTime) plus lateness hours beyond target; comfort term = number of changes + taxi/overnight penalty;
  `shiftMeetup` gets a fixed group-inconvenience penalty (it moves everyone). Document the formula in the docstring.

Tests for 2 and 3: with dense fog ahead, the best alternative for rohan is a Vadodara flight with `needsConcession`
"modes+flight"; with clear weather `stay` ranks first; an alternative breaking a non-relaxable hard constraint never
appears; all outputs match the Alternative shape in CONTRACTS.md §7.2 and are JSON-safe.
=====

---

## R5+ · Data for hubs and fog (Rathish — mostly CLAUDE WRITES)

=====
Read `shared/contracts/CONTRACTS.md` §7.1 and §7.6 and `shared/contracts/hubs.json`. You own `tools/**`.
1. `tools/mockdata/make_mock_data.py`: add flights to GOA from the hub airports in hubs.json (BDQ, BBI, VGA, HBX; BOM
   flights already exist) for 20–31 Dec: 2–3 per day, 1h10–1h40 duration, price ₹4,000–7,500 with peak pricing, risk like
   other flights with the hub's fogZone. `validate()` must accept hub airport codes as `origin`.
   Ensure at least two BDQ→GOA flights depart between 14:00 and 20:00 IST on 22–24 Dec (demo reproducibility).
2. `tools/seed/seed_data.sh`: also upload `shared/contracts/hubs.json` → `s3://<bucket>/data/hubs.json` and
   `shared/contracts/fixtures/fog_scenario.json` → `s3://<bucket>/data/fog_scenario.json`.
3. `tools/simulator/simulate_fog.py`: print a reminder that the stack must run with `FOG_MODE=demo` for the scripted fog;
   after the last step, print the pending proposal's alternatives from `/live`.
4. `tools/e2e/smoke_test.py`: after the fog replay assert `pendingProposal.alternatives` has 1–2 entries, respond with
   `alternativeIndex: 0`, run the monitor, and assert rohan's journey is REPLANNED (reroute) or the meetup moved (shiftMeetup).
Acceptance: generator validates; `python tools/mockdata/make_mock_data.py --out /tmp/o.json` contains BDQ flights.
=====

---

## R3+ · Travel pipeline changes (Rathish)

=====
Read `shared/contracts/CONTRACTS.md` §7 fully. Mentor rules apply; the YOU WRITE items are mine.
You own `backend/src/core/**`, `backend/statemachines/**`, `backend/tests/core/**`.

CLAUDE WRITES:
- `backend/src/core/fog.py`: `make_fog_at(mode, hubs, now) -> callable(hub_code, epoch) -> (fog, source)`.
  `demo`: read `data/fog_scenario.json` from S3 and apply `fogOverride` windows (IST, every day).
  `live`: (a) for epochs within 2 h of now and hubs with `metarIcao`, METAR from
  `https://aviationweather.gov/api/site/metar?ids=<ICAO>&format=json` (inspect the JSON once and document the visibility
  field and its units in a comment; convert to metres); (b) otherwise Open-Meteo hourly `visibility` for all hubs in one
  batched call (comma-separated latitude/longitude, `forecast_days=2`, `timezone=Asia/Kolkata`); (c) otherwise
  `fogNightBaseline`. Cache API results in DynamoDB item `FOGCACHE#<yyyymmddhh>` (TTL 2 h, internal to R3).
  Use `converge_common.models.fog_level_from_visibility`. Timeouts 4 s; any failure falls to the next source.
- Load `data/hubs.json` from S3 (cache per container). Map a journey to its route key `"<origin>-<mode>"`; no route → no hubs.
- `request_confirmation`: publish twice — group text with attribute `audience=group`, traveller text with
  `audience=<memberId>`; links per alternative `...&a=yes&i=0`, `...&a=yes&i=1`, and `...&a=no`.
- Tests with moto + a fake fog_at.

YOU WRITE:
1. `assess_risk`: for each travelling journey, build `fog_at`, call `engine.forecast_arrival`, and base `pMiss`/`etaEpoch`
   on the forecast; store `forecastDelayMin`, `forecastSdMin`, `nextHub`, `fogAhead` in Assessment.perMember (§7.4).
   Journeys without hubs: fall back to the uniform-drift forward prediction (kalman predict to the forecast arrival).
2. `replan(action="propose")`: call `engine.reroute_options` for the worst member (options from S3 window + hub flights);
   keep the top 2 (if the best two are both reroutes via the same hub, take the next different kind as #2); write
   PROPOSAL with `alternatives`, `type = alternatives[0].kind`, `chosenIndex: null`. If no alternative beats `stay` by a
   margin, return `hasProposal: false` (alert only).
3. `replan(action="apply")`: use `alternatives[chosenIndex]`: `reroute` → update JOURNEY (mode/segments summary, new
   scheduledArrive = alt.arriveEpoch, status REPLANNED, estimator reset at the hub); `shiftMeetup` → META.meetupTargetEpoch;
   `stay` → nothing. Idempotent.
Tests: dense-fog replay yields ACT with a Vadodara flight alternative first; clear weather yields no proposal; apply
with chosenIndex 1 (shiftMeetup) moves the meetup target; traveller and group messages are published with the right audience.
=====

---

## R4+ · Notifier agent changes (Rathish)

=====
Read `shared/contracts/CONTRACTS.md` §7.3. Mentor rules: the prompt text is mine (YOU WRITE); wiring is Claude's.
`compose_alert` now returns `{subject, text, travellerSubject, travellerText}`.
- Input facts: worst member name, current delay and forecast (delay ± sd at Goa), staleness, `fogAhead` (hub names + fog
  label), and the 1–2 `alternatives` (summary, arrival time, extra cost, pOnTime %, needsConcession).
- Group text (≤ 600 chars): who is affected, forecast range, the options, "everyone else stays as planned".
- Traveller text (≤ 600 chars, second person): what to do and by when (e.g. "decide before 14:20 to make the 15:30 flight"),
  mention any concession ("this needs your OK to fly") and extra cost.
- Never invent numbers, times or stations: only the facts JSON. Fallback templates for both texts (CLAUDE WRITES).
Tests with the fake agent: both texts present and within limits; fallback when the agent raises; the deadline in the
traveller text equals the first alternative's latest decision time (alternative depart − transfer − 30 min).
=====

---

## V1+ · Infra changes (Vimal)

=====
Read `shared/contracts/CONTRACTS.md` §7.6. In `backend/template.yaml`:
1. Add parameter `FogMode` (AllowedValues `live`, `demo`; default `live`) and env `FOG_MODE: !Ref FogMode` on the core
   functions block (Estimator, Risk, AlertPolicy, Replanner) — coordinate the Rathish block edit in the same PR.
2. RiskFunction and ReplannerFunction need `S3ReadPolicy` on the data bucket (hubs.json, fog_scenario.json) and outbound
   HTTPS (default Lambda networking — no VPC). Raise RiskFunction timeout to 60 s.
3. `samconfig.toml`: `demo` env passes `FogMode=demo` (for recording); `rathish`/`vimal` default `live`.
Acceptance: cfn-lint clean; deploy succeeds; `aws lambda get-function-configuration` on RiskFunction shows FOG_MODE.
=====

---

## V2+ · API changes (Vimal)

=====
Read `shared/contracts/CONTRACTS.md` §4 rows 10–11 and §7.3–§7.5. You own `backend/src/api/**` and its tests.
1. SNS subscriptions: filter policy `{"groupId":[g],"audience":["group","<memberId>"]}` for members and
   `["group","organiser"]` for the organiser. Every publish the API itself does sets `audience`.
2. `POST /proposals/{proposalId}/respond`: accept optional `alternativeIndex` (0|1, default 0, must be < len(alternatives));
   on accept, conditionally set proposal `status=ACCEPTED` and `chosenIndex`, then `SendTaskSuccess` with
   `{"accepted":true,"alternativeIndex":i}`. `GET /confirm` reads `i` the same way.
3. `GET /live`: add per journey `forecast` (`forecastDelayMin`, `forecastSdMin` from the latest Assessment), `nextHub`,
   `fogAhead`; `pMiss`/`etaEpoch` unchanged in source (they are forecast-based now). `pendingProposal` passes
   `alternatives`, `chosenIndex` and the full `message` through.
4. Tests: `/live` keys match the updated `fixtures/live_act.json`; respond with index 1 stores chosenIndex 1; index 2 → 400.
=====

---

## V5+ · Live trip UI changes (Vimal)

=====
Read `shared/contracts/CONTRACTS.md` §7 and the updated `fixtures/live_act.json` and `shared/contracts/hubs.json`.
1. **Personal banner:** if `pendingProposal.member` is the current session member, show a prominent "Your train is
   running late" card with `message.travellerSubject`/`travellerText`; others see the group `subject`/`text`.
2. **Alternatives:** render 1–2 option cards from `pendingProposal.alternatives`: summary, a segment chain
   ("🚆 to Vadodara 12:41 → ✈ 15:30–16:50 → Goa"), arrival time, extra cost ₹, on-time %, and a concession badge
   ("needs OK to fly"). Buttons "Choose option 1/2" → `respondProposal({memberId, accept:true, alternativeIndex})` and
   "Keep current plan" → `accept:false`. Only the affected traveller (or the organiser) sees the buttons.
3. **Forecast line** on each journey card: "Now: +4 h 50 m · Forecast at Goa: +5 h 25 m ± 48 m".
4. **Fog ahead strip** for the journey: hubs from `fogAhead` with time and a fog chip (dense/moderate/clear) and a tiny
   source label (live obs / forecast / baseline / demo).
5. **Map:** hub markers for the journey's route from `hubs.json` coloured by fog; the uncertainty circle uses `forecast.sdMin`
   when present.
6. Mock mode: `live_act.json` already contains all fields; the DemoPanel's "Show ACT" must show both option cards.
Acceptance: typecheck/build pass; in mock mode as member "rohan" you see the personal card with two options; as "arjun"
you see the group text and no buttons.
=====
