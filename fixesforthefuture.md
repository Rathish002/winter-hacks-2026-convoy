# Fixes for the future

Suggestions and fixes to come back to after the current work. Newest at the bottom.

| # | Date | Area | Fix |
|---|---|---|---|
| 1 | 2026-12-18 | Mock data / risk model | Make `fogExposure` real data instead of hard-coded values |
| 2 | 2026-12-18 | Estimator inputs (API / R3 `estimate`) | Compute `delaySec` from GPS position so real pings correct the Kalman drift |
| 3 | 2026-12-18 | Estimator model (R1 `kalman_update`) | Better predict step: a train in fog may crawl or stop; drift is far too small |

---

## 1. Make `fogExposure` real data

**Now:** `fogExposure` is a hard-coded, made-up constant per origin city in `tools/mockdata/make_mock_data.py`
(`DEL 0.9, CCU 0.5, HYD 0.2, MAA 0.15, BOM 0.1, BLR 0.1`). It drives each option's base `mu` and `pCancel`, and
`weather_risk` (`backend/src/core/handlers.py`) multiplies the live fog level by it. So the baseline risk of every journey
rests on a guess.

**Want:** derive `fogExposure` from real historical weather, e.g. the share of December hours with low visibility
(< 1 km) at each origin city (and ideally along the route), averaged over several past winters.

**Notes / ideas:**
- Candidate source: Open-Meteo historical data (already used live for the forecast). Check first that the historical
  API actually provides `visibility` for these cities; if not, look for another source (e.g. airport METAR archives).
- Compute it once offline in `tools/mockdata/` and store the result (e.g. in `shared/contracts/cities.json` or a data
  file), with the source and licence credited in README → Credits.
- Changing where the value comes from or adding a field to `cities.json` touches `shared/contracts/**`, so it needs a
  `contracts/*` branch approved by both Vimal and Rathish.
- Until then, keep saying in the writeup that fog exposure is mocked.

**Findings so far (2026-12-18):**
- Open-Meteo `archive-api` has no `visibility` (units come back `"undefined"`).
- Open-Meteo `historical-forecast-api` has `visibility`, but before late 2024 it is a constant 24140 m placeholder
  (every hour, Delhi Dec 2021-2023); only Dec 2025 has real values. One winter is too little.
- **Best source found:** airport METAR archive from Iowa Environmental Mesonet, e.g.
  `https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?station=VIDP&data=vsby&...` returns half-hourly
  visibility in miles (Delhi VIDP Dec 2023 shows 0.4-0.75 mi = real fog). Stations: VIDP DEL, VECC CCU, VABB BOM,
  VOBL BLR, VOHS HYD, VOMM MAA. Check IEM's attribution terms before using.

---

## 2. Compute `delaySec` from GPS position

**Now:** the frontend GPS ping (`frontend/src/components/trip/MyJourney.tsx`) sends only `lat`/`lon`; nothing turns a
position into a delay. `kalman_update` only learns from a `delay` number, so real pings run the predict step only.
The predict step adds fog drift (`0.15 * fog` s/min), so with no real measurements an on-time train in fog 0.9 drifts
~8 min late per hour (~81 min after 10 h) -> inflated `pMiss` -> false HEADS_UP / ACT alerts.
Today only scripted signals (`tools/simulator/simulate_fog.py`, DemoPanel replaying `fog_scenario.json`) carry `delaySec`.

**Want:** derive `delaySec` from each GPS ping, so real pings feed the update step (GPS is the most trusted sensor,
r = (5 min)^2) and cancel the drift when the train is on time.

**Notes / ideas:**
- Simple version: progress fraction f = distance travelled from origin / total origin->Goa distance (great-circle);
  scheduled time at f = depart + f * duration; `delaySec = max(0, now - scheduled time at f)`. Label it an approximation
  (straight line != track; trains don't move at constant speed).
- Better: route polyline + intermediate station times in the mock dataset, then project the ping onto the route.
- Where: API on signal ingest (Vimal, `backend/src/api/travel.py`) or `estimate` (Rathish, R3). Agree first; the
  Signal shape already has `delaySec`, so no contract change is needed.
- Related: let check-ins carry a rough number ("+30 min / +1 h / +2 h") as a cheap extra sensor (frontend, Vimal).
- Consider also capping or dropping fog drift when there has been no real measurement for a long time.

---

## 3. Better predict step in `kalman_update`

**Now:** prediction is `mean += drift * dt_min` with `drift = 0.15 * fog` s/min -> at most ~9 min of delay per hour
(fog 1.0); a `stuck` check-in only raises fog to 0.8 (~7 min/h). But a stopped train loses 60 min per hour and a
crawling one ~30. The model has no notion that a train can stop.

**Want:** a prediction that reflects how trains actually lose time in fog.

**Options (smallest first):**
1. Speed-based drift: delay rate = 1 - actual/scheduled speed (stopped = 1.0 min/min, half speed = 0.5); make the
   fog -> rate mapping steeper (e.g. dense fog ~0.5). Tuning values; find real data if possible.
2. Check-in status sets the rate: `stuck` 1.0, `crawling` 0.5, `moving` ~0, none -> fog-based rate. No new state.
3. Mode-switching filter (IMM): probabilities of moving / crawling / stopped; fog raises switching odds;
   prediction = probability-weighted rate. Most principled, most work.
4. 2-D Kalman filter, state [delay, delayRate]: learns "still losing ~10 min/h" from recent readings.
   Adds `delayRate` to `Journey.estimator` -> contract change (`contracts/*` branch, both approve).
5. Per-journey prior: use the option's `risk.mu` / `fogExposure` to set its starting rate.

**Notes:**
- Recommended first step: options 1 + 2 (small, no contract change).
- R1 spec item 6 says "keep the current model", so this is a deliberate change to the spec.
- Do it together with fix #2 (GPS -> `delaySec`) or cap drift when there has been no real measurement for a while;
  a stronger drift without measurements makes false alerts come sooner.
- Update `backend/tests/core/test_kalman.py` (spec numbers will change).

## 4. Two-stage concession payment (conceder first, then a capped split)
**Suggested by Rathish, 18 Dec.** Today `negotiate` only suggests `compensationPerOther` (an even split of the
conceder's extra cost, or `null` if any share breaks someone's budget). Nothing is charged; friends decide by voting.

Wanted flow:
1. The conceding member is asked first: "accept the concession and pay the extra ₹X yourself?"
2. Only if they refuse to pay, the extra is split across the others.
3. A split never pushes anyone over budget: each member pays at most their headroom (budget − planned price);
   fill evenly, redistribute what capped members cannot pay (whole INR).
4. If the others' total headroom < extra, no split is possible: the conceder either pays or declines; if they
   decline, the concession is not used and the next offer is tried. The concession itself is never dropped by the engine.

Needs:
- Contract change (`contracts/*` PR, both approve): `Offer.extraCost` (int INR) and `Offer.compensationSplit`
  (`{memberId: int} | null`), replacing or alongside `compensationPerOther`.
- Engine (R1): compute `extraCost` and the capped split in `_compensation`; tests for capping and redistribution.
- API + voting UI (Vimal): two-stage step (conceder first, then group). Mediator text (R4) describes both stages.

## 5. Ask (or adapt) preferences at alert time in `score_alternative`
**Raised by Rathish, 19 Dec.** `score_alternative` ranks in-transit alternatives with the weights captured before the
trip (`member.soft.weights`, e.g. Rohan cost 60 / time 20 / comfort 20). It never asks the traveller at alert time,
although priorities shift under pressure (stuck in fog, friends waiting -> time matters more than cost).
Today the traveller still chooses between the top 1-2 alternatives (`alternativeIndex`), so no decision is automatic.

Options:
1. Emergency weights: during ACT, boost the time weight (e.g. x2) before scoring. Engine-only, small.
2. One-tap question in the alert ("Cheapest / Fastest / Safest?"), re-rank with matching weights; fall back to stored
   weights if no answer before the decision deadline. Needs API + UI (Vimal) and a contract field for the answer.
3. Always present a spread: best-by-score plus the most reliable or the cheapest as the second alternative (R3 replan).
Recommended first: 1 + 3 (no contract change).

## 6. Fog-aware risk for the alternative legs in `reroute_options`
**Raised by Rathish, 19 Dec.** When replanning, only the train-to-hub leg is fog-aware (forecast_arrival). The flight
leg uses the option's static mock `risk` from options.json and the taxi uses the fixed `hubs.json taxi.risk`, so fog at
the hub airport at departure time, or night fog on the highway, is ignored (a fogged-in BDQ flight still shows ~99%).

Fix:
- Pass `fog_at` into `reroute_options` (R3+ caller already builds it).
- Flight: fog = fog_at(hub, flight depart) (METAR where `metarIcao` exists) -> scale pCancel / mu with the same
  fog -> risk mapping as the planning WeatherRisk step (R2), before the Monte Carlo.
- Taxi: fog along the road at departure -> extra minutes via fog_delay_rate (or lower kmPerHour at night in fog).
- Tests: dense fog at BDQ at 15:30 -> flight pOnTime drops and stay/taxi can win; clear -> unchanged.

## 7. Multi-leg journeys and missed connections
**Raised by Rathish, 19 Dec.** Today every journey is ONE direct option (e.g. one DEL→Madgaon train). There is no
"train 1 → change at hub → train 2", so a missed connection is never detected or replanned. Backups
(`compute_backups`) only start from the origin, before departure; mid-trip rescue is `reroute_options`, which can only
leave the CURRENT train at a hub ahead and continue by flight or taxi.

Fix:
- Contract: Option/Journey get `legs: [ {mode, from, to, depart, arrive, optionId} ]` (a direct trip = 1 leg); mock
  data adds connecting itineraries (e.g. CCU→BOM train + BOM→Madgaon train) with a layover.
- Risk: P(miss connection) = P(arrival delay of leg k > layover − min transfer time) from the leg-k forecast (normal
  approx, as pMiss today); the journey's arrival distribution = later leg's, or the fallback's if missed.
- Monitor: forecast leg by leg; when P(miss connection) crosses the alert thresholds, `reroute_options` is run from the
  connection hub: next train on the same link, a flight from the hub's airport, or a taxi; "stay" means the later train.
- Tests: 2-leg itinerary, 3 h fog delay on leg 1 vs 90 min layover → ACT before arriving at the hub, alternative =
  flight from the hub airport.

## 8. General, parameterised concessions instead of five fixed codes
**Raised by Rathish, 19 Dec.** Concessions are a fixed enum (`noOvernight`, `budget+15%`, `modes+flight|bus|train`)
hard-coded in the contract, engine.RELAXATIONS, negotiate/compute_backups/reroute_options, API validation, the
capture prompt, the frontend and the agents' wording tables. Real travellers bend on many more things, by varying
amounts.

Fix (contracts/* PR, both approve):
- Relaxation becomes data: `{ field, op, amount|value }`, e.g. budget scale 1.10/1.15/1.25, modes add <mode>,
  latestArrive shift +2 h, earliestDepart shift −3 h, maxChanges add 1. Members' `relaxable` lists fields with a
  max amount they accept ("budget up to +20%").
- Engine: one generic `relax(member, r)`; negotiate searches a ladder per field and picks the SMALLEST amount that
  unlocks a plan (fairer than a fixed +15%); concession cost = normalised amount, so offers stay comparable.
- Agents: text generated from the structure (no wording tables); capture extracts new kinds from free text,
  validated against a whitelist of fields and bounded amounts.
- API/UI: validation per field; frontend renders sliders/chips from the field list.
- Tests: a budget ladder unlocks at +10% (not +15%); a time-shift concession unlocks a plan the old five can't.

## 9. Context-based cost sharing from members' own limits (planning AND in transit)
**Raised by Rathish, 19 Dec.** The budget concession is a fixed `budget+15%`, members only give a budget and a
yes/no checkbox, and mid-trip the reroute's extra cost (e.g. ₹6,200 Vadodara flight) is all the traveller's.
Only planning-time `compensationPerOther` is computed from real prices (even split, null if it breaks a budget).

Wanted: the percentage is computed at the moment from real prices and each member's own stated limits.
- Member input (contract + form + capture): `shareLimit` = max ₹ they will chip in for others and/or
  `maxOverBudgetPct` for themselves ("I can go 10% over", "I can add ₹1,000 if it saves the trip").
- At decision time (negotiate offer or reroute alternative): extra = new price − booked/reference price;
  headroom_i = min(limit_i, budget_i − current spend_i); conceder pays up to their own headroom first (fix #4),
  the rest is split in proportion to headroom, never above any limit (whole INR, redistribute capped remainders).
  If total headroom < extra → the alternative needs the conceder to pay fully, or is marked not shareable.
- Output: per-member amounts + "about N% more each" in the alert / mediation text (agents use only these numbers).
- In transit: everyone with a non-zero share must confirm (group confirm links with their amount), not only the
  traveller; ACT proposals carry `costSplit: {memberId: inr}` (contract change).
- Builds on fix #4 (two-stage payment) and fix #8 (parameterised concessions).
- Tests: ₹6,200 flight, Rohan headroom ₹2,000, five friends with ₹1,000/₹500/0/... limits -> exact split, nobody over
  limit; total headroom too small -> "not shareable".
- **Status (19 Dec):** parked by Rathish until after the first deploy + E2E test; then tackle #4 + #8 + #9 together
  as one "fair, context-based cost sharing" change (single contracts/* PR).

## 10. SNS subscribe crashes when one email is used twice (Vimal: `backend/src/api/groups.py`)
- Found by the E2E smoke test (19 Dec): organiser and a member share an email, so `POST /groups/{id}/members` returns 502
  with `InvalidParameter: Subscription already exists with different attributes`. SNS allows one subscription per
  email per topic, and organiser-is-also-a-traveller is the normal case.
- Fix: in `subscribe_email`, on that error find the existing subscription (`list_subscriptions_by_topic`), merge its
  FilterPolicy (union of `audience` lists) and `set_subscription_attributes`; never let SNS errors 502 the API
  (log + continue). Same email in two groups needs groupId and audience pairs, so either one topic per group or a
  combined attribute such as `target = "<groupId>:<audience>"`.
- **Status (19 Dec): FIXED** with Vimal's permission. `subscribe_email` tries the normal subscribe; on "already exists" it
  re-subscribes WITHOUT attributes (returns the existing ARN, even while pending, verified live), reads the FilterPolicy,
  unions groupId + audience and sets it. Any SNS error is logged and the API still answers. 3 tests in test_api.py.
- Remaining limit: the same email in TWO groups gets a cross-product filter (groupId [g1,g2] x audience [..]), so it
  could receive another group's organiser/member-id messages. Proper fix: one combined attribute
  `target = "<groupId>:<audience>"` (contracts/* change touching the publishers).

## 11. Frontend dependency vulnerabilities (Vimal: `frontend/package.json`)
- `npm audit` (19 Dec): esbuild <= 0.24.2 via vite (moderate: any website can read the dev server's responses) and
  react-router 6.x (high: open redirect / ReDoS advisories); 4 total incl. 1 critical.
- Fix needs major upgrades (`vite@8`, `react-router-dom@7`) -> breaking; do it on a branch with `npm run build` + a click
  through, before the public Amplify deploy. Do NOT run `npm audit fix --force` right before the freeze.
