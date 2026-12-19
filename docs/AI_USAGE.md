# AI usage log (for the hackathon writeup)

Tools: Claude Code (model: <fill in>) in a custom "Mentor" output style; Claude (claude.ai) for planning and design docs.
The rule we followed: Claude scaffolds and reviews; the core logic listed in `.claude/learning/LEARNING_PLAN.md` is written by us.

| Date (IST) | Module | Claude generated | Human wrote | Mode |
|---|---|---|---|---|
| 2026-12-17 | M0 | repo restructure, contracts, test harness | reviewed and committed | normal |
| 2026-12-18 | R1 | `alert_level` kept from the AI-generated starter + `test_alert_level.py` (17 cases) | approach (two thresholds per level); review | pair mode |
| 2026-12-18 | R1 | `smallest_windows` revealed (starter code, explained line by line) + `test_smallest_windows.py` (brute-force oracle) | approach (advance the min pointer); review | revealed |
| 2026-12-18 | R1 | `sample_delay` + `monte_carlo` hardened (defaults, n guard, rounding, JSON safety) + `test_monte_carlo.py` | review | pair mode |
| 2026-12-18 | R1 | `kalman_update` hardened (stuck/crawling fog, keeps `cancelled`, no clock rewind, null-delay check-ins) + `test_kalman.py` | review | pair mode |
| 2026-12-17 | V1 | SAM template updates, samconfig envs, budget.yaml, amplify.yml, CI workflow, README docs | reviewed, deploys and verifies stack | normal |
| 2026-12-17 | V2 | REST API router & 6 modular handlers + pytest/moto API test suite | reviewed, tests and curl-verifies deployed API | normal |
| 2026-12-17 | V3 | Vite+React+TS foundation, winter CSS theme, API client+mocks, session, onboarding pages | reviewed, verifies mock flow in browser | normal |
| 2026-12-17 | V4 | Plans page, animated checklist, AI summary, offers, PlanCards, SVG timeline, voting UI | reviewed, verifies mock infeasible->ready->lock flow | normal |
| 2026-12-17 | V5 | Live trip monitor, sticky AlertBanner, react-leaflet TripMap, JourneyList, MyJourney, DemoPanel | reviewed, verifies watch->ACT->accept flow | normal |
| 2026-12-18 | C1 | Applied v1.1 contract files as provided (diff-checked supersets), ran pytest + tsc, drafted PR text | reviewed diff, approved scope, commits and opens PR | normal |
| 2026-12-18 | R1 | negotiate hardening (compensation vs reference price, budget cap, dedupe, no-op skip, sort, max 5) + 14 tests | pair mode on request; Rathish reviews and explains | pair |
| 2026-12-18 | R1+ | fog_delay_rate, taxi_segment, transit test fixtures; TODO(human) stubs + tests for forecast_arrival, reroute_options, score_alternative | Rathish writes the three YOU WRITE functions | normal |
| 2026-12-18 | R1+ | forecast_arrival (segment walk, fog at time of passage, capped recovery, correlated sd) | pair mode on request; Rathish chose to hand it over | pair |
| 2026-12-19 | R1+ | reroute_options + score_alternative (hub ETAs from fogAhead, flight/taxi reroutes, constraint/concession check, Monte Carlo pOnTime, weighted score); fixture flight time fix | pair mode on request; Rathish chose to hand it over | pair |
| 2026-12-19 | R1+ | reroute timing rules: AIRPORT_LEAD_MIN (ride + 2 h before flight), BOOKING_LEAD_MIN decision deadline per hub + 2 tests | Rathish specified the rules | pair |
| 2026-12-19 | R1 | dominance_prune (+ used in solve), compute_backups, is_plausible_measurement + test_engine.py (19 tests) | pair mode on 'next'; Rathish reviews | pair |
| 2026-12-19 | R5+ | make_mock_data: --out/--seed/validate(), hub-airport flights, HYD day bus; seed_data uploads hubs + fog_scenario; simulator rewrite (scenario replay, --trigger-monitor, alternatives); test_mockdata | Rathish reviews | normal |
| 2026-12-18 | V1+ | FogMode parameter, FOG_MODE env on core monitor Lambdas, RiskFunction S3 read + 60s timeout, samconfig demo=demo | reviewed | normal |
| 2026-12-18 | V2+ | SNS audience filter policies, alternativeIndex on /respond & /confirm, v1.1 + compat API tests | reviewed | normal |
| 2026-12-18 | V5+ | Personal traveller banner, 2-option alternative cards, forecast/fog-ahead strip, hub map markers | reviewed, verifies rohan vs arjun views | normal |
| 2026-12-19 | R2 | planning_steps.py (load_options, fog mapping, batched Open-Meteo weather_risk, optimize/negotiate PLANSET + fallback explanation), handlers.py re-exports, planning.asl.json fixes, test_planning.py (11) | pair mode on request; Rathish reviews | pair |
| 2026-12-19 | R3+ | fog.py (make_fog_at: demo fogOverride / METAR / batched Open-Meteo / fogNightBaseline, FOGCACHE DynamoDB cache, hubs.json + scenario S3 loaders, route_hubs), test_fog.py (16) | mentor mode: Claude writes, explains, Rathish reviews | mentor |
| 2026-12-19 | R3 | travel_steps.py: prepare_travel (label/offer:<i> resolve, accepted concession applied to Plan B search, journeys then conditional LOCKED_PLAN, META update_item, idempotent) + lock (own-lock release); handlers re-exports; test_travel.py (7) | mentor mode: Claude writes, explains, Rathish reviews | mentor |
| 2026-12-19 | R3 | travel_steps.estimate: lognormal prior before depart, Kalman over new signals (plausibility gate off in FOG_MODE=demo, gps heartbeat, checkin status, cancelled), predict to now, update_item writes (no META/journey overwrite); 6 tests | mentor mode: Claude writes, explains, Rathish reviews | mentor |
| 2026-12-19 | R3+ | travel_steps.assess_risk (forecast_arrival with fog.py fog_at per route, drift fallback without hubs, pMiss/etaEpoch from forecast, minutesUntilFallbackCloses, ASSESS TTL 7 d); estimate now uses signals before depart; 7 tests | mentor mode: Claude writes, explains, Rathish reviews | mentor |
| 2026-12-19 | R3 | travel_steps.alert_policy (true level stored, routed level de-duplicated: HEADS_UP cooldown, pendingExists, 45-min cool-down after REJECTED/EXPIRED); fog_scenario replay tests (overnight 5 h slack, burst 3 h slack) + 4 policy tests; slack calibrated by probe | mentor mode: Claude writes, explains, Rathish reviews | mentor |
| 2026-12-19 | R3 | alert_policy: level step-downs never routed as warnings, `improved` flag for an all-clear after a warning (raised by Rathish: fog clears after he stays); 2 tests | mentor mode | mentor |
| 2026-12-19 | R3+ | travel_steps.replan: propose (reroute_options, top-2 with same-hub diversity, margin vs stay, cancelled -> stored Plan B), request_confirmation (CONFIRM, template fallback texts, group + traveller SNS with audience, per-alternative links), apply (reroute/planB/shiftMeetup/stay, legacy planB, idempotent); handlers.py re-exports only | Rathish asked to finish all remaining pieces; Claude wrote, Rathish reviews | mentor |
| 2026-12-19 | R3 | monitor.asl.json: pendingExists + all-clear routes, audience on every publish, organiser escalation, no-proposal -> heads-up, full agent message + template fallback state, MarkProposalExpired, ApplyPlan catch; template.yaml RiskFunction Crud policy (core block); 12 tests incl. moto SNS->SQS filter policies and ASL structure | as above | mentor |
