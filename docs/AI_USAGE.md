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
| 2026-12-18 | R1 | negotiate hardening (compensation vs reference price, budget cap, dedupe, no-op skip, sort, max 5) + 14 tests | pair mode on request; Rathish reviews and explains | pair |
