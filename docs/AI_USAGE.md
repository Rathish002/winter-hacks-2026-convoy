# AI usage log (for the hackathon writeup)

Tools: Claude Code (model: <fill in>) in a custom "Mentor" output style; Claude (claude.ai) for planning and design docs.
The rule we followed: Claude scaffolds and reviews; the core logic listed in `.claude/learning/LEARNING_PLAN.md` is written by us.

| Date (IST) | Module | Claude generated | Human wrote | Mode |
|---|---|---|---|---|
| 2026-12-17 | M0 | repo restructure, contracts, test harness | reviewed and committed | normal |
| 2026-12-17 | V1 | SAM template updates, samconfig envs, budget.yaml, amplify.yml, CI workflow, README docs | reviewed, deploys and verifies stack | normal |
| 2026-12-17 | V2 | REST API router & 6 modular handlers + pytest/moto API test suite | reviewed, tests and curl-verifies deployed API | normal |
| 2026-12-17 | V3 | Vite+React+TS foundation, winter CSS theme, API client+mocks, session, onboarding pages | reviewed, verifies mock flow in browser | normal |
| 2026-12-17 | V4 | Plans page, animated checklist, AI summary, offers, PlanCards, SVG timeline, voting UI | reviewed, verifies mock infeasible->ready->lock flow | normal |
| 2026-12-17 | V5 | Live trip monitor, sticky AlertBanner, react-leaflet TripMap, JourneyList, MyJourney, DemoPanel | reviewed, verifies watch->ACT->accept flow | normal |
| 2026-12-18 | C1 | Applied v1.1 contract files as provided (diff-checked supersets), ran pytest + tsc, drafted PR text | reviewed diff, approved scope, commits and opens PR | normal |
| 2026-12-18 | V1+ | FogMode parameter, FOG_MODE env on core monitor Lambdas, RiskFunction S3 read + 60s timeout, samconfig demo=demo | reviewed | normal |
| 2026-12-18 | V2+ | SNS audience filter policies, alternativeIndex on /respond & /confirm, v1.1 + compat API tests | reviewed | normal |
| 2026-12-18 | V5+ | Personal traveller banner, 2-option alternative cards, forecast/fog-ahead strip, hub map markers | reviewed, verifies rohan vs arjun views | normal |
