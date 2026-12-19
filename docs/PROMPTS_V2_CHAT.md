# Converge v2: login, rooms and the chat-first planner. Work split and prompts

Decided changes (Sat 19 Dec): login → Create/Join room with a code → a private AI interview per member → a group chat with
the agent once everyone has submitted → private suggestions on the right → FINALIZE button (everyone presses it) → the
existing plan/travel section (lock → monitor → Plan B).

**Freeze is Sun 20 Dec 14:00.** Rules for this round:
- The old flow (`/new`, `/g/:id/join`, the smoke test) must keep working until J2 passes. Add new code; don't delete the old.
- Polling, not WebSockets (one GET every 2–3 s). Destination stays **Goa only**: the mock timetables only go to Goa (say so in the UI).
- The LLM never computes the plan. It extracts preferences, reads stances and words messages. The engine's plans/offers stay the source of truth.

## Order and dependencies

| ID | Piece | Owner | Branch | Needs | Target |
|---|---|---|---|---|---|
| C2 | Contracts v2 (shapes below) | both, together | `contracts/v2-rooms-chat` | – | Sat +45 min |
| V6 | UI kit + login + Create/Join room | Vimal | `vimal/V6-login-rooms` | C2 | Sat night |
| V7 | 3-pane room UI + messages/finalize API | Vimal | `vimal/V7-chat-ui` | C2 (mocks), V6 | Sun 10:00 |
| R6 | Interview agent (private chat → Member) | Rathish | `rathish/R6-interview` | C2 | Sat night |
| R7 | Group mediator (summary, conflicts, private suggestions, stances, FINALIZE) | Rathish | `rathish/R7-mediator` | C2, R6 | Sun 11:00 |
| J2 | Integration + E2E on AWS + demo rehearsal | both | `main` | all | Sun 13:00 |

**What we cut if late** (in this order): LLM stance reading → keyword fallback only. Private suggestions → one group message
with the engine's offer. Login → keep the room code but skip Cognito. Never cut: Create/Join code, interview, FINALIZE → trip.

**UI kit recommendation (for Vimal):** **Mantine** (MIT). Its `AppShell` already has navbar | main | aside, which is exactly
our members | chat | private AI layout, and it ships accessible components and dark mode. Use **Amplify UI `<Authenticator>`**
(Apache-2.0) on top of a Cognito User Pool for the login page: a polished login in about an hour, and it's visible AWS work for
the video. Free layout ideas: ui.mantine.dev (free components), ui.shadcn.com/blocks (if you prefer Tailwind + shadcn, also MIT).
Accessibility checklist: WCAG AA contrast, all actions keyboard-reachable, `aria-live="polite"` on the chat list, visible focus
rings, `prefers-reduced-motion`, 16 px minimum body text, labels on every input, and IST times with the date written out.

---

## C2 · Contracts v2: DONE (branch `contracts/v2-rooms-chat`, commit 86d1e45)

The real contract is **CONTRACTS.md §8** (+ `types.ts`, `models.py`, fixtures `room.json` and `messages.json`, test
`backend/tests/test_contracts_v2.py`). **Where this file and §8 differ, §8 wins.** Main points beyond the draft:
- Paging uses `since=<msgId>`. msgId = `<epoch ms, 13 digits>-<rand4>`, SK `MSG#<msgId>`; `ts` stays epoch **seconds**.
- New agent event `{ mode:"plans_ready", groupId, planSetId }` at the end of PlanningStateMachine for rooms (R7).
- Room trip dates fill the v1 fields (`arriveFromEpoch = tripStartEpoch`, `arriveToEpoch = tripEndEpoch`, `quorum = 0`), so
  the engine and monitor are unchanged.
- Python helpers: `models.sk_msg`, `new_msg_id`, `private_channel`, `pk_room_code`, `pk_user`, `sk_user_room`, `sk_interview`,
  `sk_stance`, `sk_finalize`, `is_room_code`, constants `CHAT_PHASES`, `MESSAGE_KINDS`, `MANDATORY_SLOTS`, `CHAT_TEXT_MAX`.

---

## V6 · UI kit, login, Create/Join room (Vimal)

=====
Read AGENTS.md, CONTRACTS.md §8 (it wins over this prompt) and docs/PROMPTS_V2_CHAT.md. Branch `vimal/V6-login-rooms` from main after C2 merges. Keep every existing route working.
1. Restyle with Mantine (MIT) + @mantine/notifications, plus a theme (one brand colour, AA contrast, dark mode toggle,
   Inter or the system font). Add a clean Landing page that explains Converge in 3 steps with a "Get started" CTA.
   Add every new dependency + licence to README → Credits.
2. Cognito: in backend/template.yaml (your part), add a UserPool (email sign-in, self sign-up, no MFA, `DeletionPolicy: Delete`),
   a UserPoolClient (no secret) and a Cognito authorizer on the API for the new /rooms and /me routes. Output `UserPoolId` and
   `UserPoolClientId`. Frontend: `aws-amplify` + `@aws-amplify/ui-react` `<Authenticator>` on `/login`, styled with the theme;
   send the idToken as `Authorization: Bearer` on new routes. Env: VITE_USER_POOL_ID, VITE_USER_POOL_CLIENT_ID.
3. After login, `/home` shows two big cards, **Create room** and **Join room**, plus "My rooms" (GET /me/rooms).
   Create form: room name, destination (Goa, locked, labelled "more destinations soon: demo timetables are mocked"),
   trip start/end dates (date pickers, end ≥ start, both in the future), approximate budget per person (INR).
   On success, show the room code large with Copy + share link `/join/<code>`, then "Enter room".
   Join: one 6-char input (auto-uppercase, paste-friendly) → POST /rooms/join → `/room/<groupId>`.
4. API (backend/src/api, new file rooms.py, routed from app.py): POST /rooms, POST /rooms/join, GET /me/rooms, GET /rooms/{id}
   exactly per §8. Code generation: retry on collision with a conditional put on ROOMCODE#. Join is idempotent per user
   (same sub → same memberId). memberId = slugified token `name`, made unique with a -2/-3 suffix. On join, write MEMBER
   (status INTERVIEWING, userSub) and USER#/ROOM#, then async-invoke AgentFunction `{mode:"interview", groupId, memberId}`.
5. Tests in backend/tests/api (moto): create → code works, join twice is idempotent, bad code 404, join after INTERVIEW 409,
   a non-member gets 403 on GET /rooms/{id}. `npm run build`, `cfn-lint`, `pytest backend/tests -q` green.
6. Mocks: with VITE_USE_MOCKS=true, login is bypassed with a fake user and /rooms serves fixtures/room.json (§8.8).
Never put real emails or tokens in the repo. Don't run sam deploy; print the command. Log a line in docs/AI_USAGE.md.
=====

## V7 · Room screen (3 panes), messages and FINALIZE (Vimal)

=====
Read CONTRACTS.md §8 (it wins over this prompt) and docs/PROMPTS_V2_CHAT.md. Branch `vimal/V7-chat-ui`. Build `/room/:groupId` with Mantine AppShell:
- **Left (navbar):** room name, code (copy), trip dates (IST), budget, destination; member list with avatar initials and a
  status badge (Interviewing / Ready / Finalized ✓), "you" marked, and an "X of N ready" progress bar.
- **Middle:**
  - chatPhase=INTERVIEW: the member's **private** chat with the agent (channel=private). Agent messages on the left, the user's on
    the right, quick-reply chips when `data.choices` is set, a typing indicator while waiting for the agent's reply
    (show it from the user's send until a newer agent message arrives, max 20 s), and a banner "Waiting for N friends to finish" once
    the user's status is SUBMITTED.
  - chatPhase ≥ GROUP_CHAT: the **group** chat. Render kind=summary as a card per member (origin, modes, budget, dates); kind=suggestion
    never appears here; kind=finalize shows a big **FINALIZE** button (POST /finalize). After the user presses it, show
    "You finalized · waiting for Rohan, Sana". On locked=true or chatPhase=LOCKED, navigate to the existing `/g/:groupId/plans`
    (or straight to `/g/:groupId/trip`).
- **Right (aside), visible from GROUP_CHAT on:** "Your private AI": the private channel (kind=suggestion as a highlighted card)
  with its own input, so the user can reply privately ("ok, I can take the night train").
- Polling: GET messages with `since=<last msgId>` (§8.6 #16) every 2.5 s for the open channel(s); GET /rooms/{id} every 5 s. Pause when the tab is hidden.
  Use `aria-live="polite"` on the message lists, auto-scroll only when the user is already at the bottom, and a stacked layout on mobile
  (tabs: Members / Chat / My AI).
- API (backend/src/api/chat.py): GET/POST /rooms/{id}/messages and POST /rooms/{id}/finalize per §8. `channel=private` always resolves to
  the caller's own memberId (never from the client). POST writes MSG then async-invokes the agent (mode interview while the member is
  INTERVIEWING, else chat_turn). Finalize: 409 unless FINALIZING; write FINALIZE#; when every member has finalized the same
  `currentProposal`, call the existing lock path (votes.py logic → PrepareTravelFunction + schedule) and set chatPhase=LOCKED.
  Add an `EndDate` = meetup target + 12 h to the monitor schedule while you are in voting.py (see fixesforthefuture).
- Tests: private channel isolation (A can't read B's private messages), finalize 409 before FINALIZING, the last finalize locks once.
- Mocks: fixtures/messages.json (both channels; filter by `channel`) + room.json drive the whole UI without a backend
  (interview → group summary → Sana's private suggestion → finalize).
Credits, AI_USAGE line, build/lint/tests green. Don't deploy; print the command.
=====

---

## R6 · Interview agent: private chat → Member (Rathish)

=====
Read AGENTS.md, CONTRACTS.md §5 + §8 (§8 wins over this prompt), docs/PROMPTS_V2_CHAT.md and backend/src/agents (capture.py, guard.py, llm.py, prompts.py).
Follow CLAUDE.local.md: first split this prompt into "Claude writes" / "Rathish writes" using LEARNING_PLAN.md and wait for OK.
Branch `rathish/R6-interview`. New mode `interview` in backend/src/agents/handlers.py, logic in backend/src/agents/interview.py.

Event `{ mode:"interview", groupId, memberId }` (async). Steps:
1. Load META (room data), MEMBER, INTERVIEW#<memberId> (create if missing) and the private channel history (last 30 msgs).
2. No history yet → post kind=welcome built from the room data, with **no LLM needed**: "Hi Rohan! <organiser> created '<room>':
   Goa, 24–27 Dec, about ₹<budget> each. I'll ask a few quick questions so we can plan a trip that works for everyone."
   Then ask the first question.
3. Otherwise take the user's newest message and **extract slots** with the LLM (Strands structured output), then validate
   with a whitelist exactly like capture.validate_capture: unknown keys are dropped and values are checked against enums/ranges.
   Slots → Member fields:
   mandatory: `origin` (DEL/CCU/BOM/BLR/HYD/MAA; map city names), `modes` (subset of flight/train/bus), `budget` (int INR, default =
   budgetPerPerson, must be confirmed), `availability` → `hard.earliestDepart` / `hard.latestArrive` (epoch, clamped to the trip window;
   "I have work on the 24th, can do 25–26" → earliestDepart = 25 Dec 00:00 IST), `noOvernight` (bool).
   optional (inferred, else defaults): `soft.weights` (ints summing to 100; default 34/33/33), `relaxable` (⊆ RELAXATIONS; ask once
   "where could you bend if it helps the group?").
4. **Next question is deterministic** (not the LLM): first missing mandatory slot in a fixed order; one question at a time;
   a follow-up when an answer is ambiguous or contradicts itself (e.g. "train only" + budget too low for any train from their city:
   check against options.json). Quick-reply `data.choices` where it helps (modes, yes/no). Max 8 turns, then fill defaults and say so.
5. All mandatory slots filled → post kind=summary (private) "Here's what I understood: …" + choices ["Looks right", "Change something"].
   On confirm → write MEMBER in the exact §2 Member shape, status SUBMITTED, version=now; set INTERVIEW.done.
6. When **every** member is SUBMITTED (conditional update on META so it happens exactly once): set chatPhase=GROUP_CHAT, post the
   group kind=summary (deterministic, data.members per §8) and start PlanningStateMachine `{groupId, runId}` (add states:StartExecution
   to AgentFunction in the Rathish block of template.yaml). R7 picks it up from there.
7. Fallback (Bedrock down, or the guard rejects the output): template questions + simple parsing (city names, mode words, numbers, dates
   like "25", "25th", "25 Dec"). The flow must complete with no LLM at all.
8. Idempotency: async events can repeat or arrive out of order. Process only if the newest user msgId hasn't been answered yet
   (store `lastAnsweredMsgId` in INTERVIEW#).
Tests (backend/tests/agents/test_interview.py, moto + a fake LLM): welcome uses room data; the Rohan example ("work on 24, train
only") sets earliestDepart and modes=[train]; an unknown city leads to a re-ask; the fallback path completes the interview;
the last member to submit flips GROUP_CHAT exactly once; no field outside the contract is written. Add 10 interview utterances to
the capture eval set. pytest + cfn-lint green. AI_USAGE line. Don't deploy; print the command.
=====

## R7 · Group mediator: summary → conflicts → private suggestions → stances → FINALIZE (Rathish)

=====
Read CONTRACTS.md §2 (Plan, Offer, PlanSet), §8, docs/PROMPTS_V2_CHAT.md, backend/src/agents/mediate.py, guard.py and the
negotiator in backend/src/core. Split the prompt per CLAUDE.local.md first. Branch `rathish/R7-mediator`. New mode `chat_turn`
(backend/src/agents/chat_turn.py), plus mode `plans_ready` `{ groupId, planSetId }` (§8.7): add a final state to
PlanningStateMachine that async-invokes it for rooms (META has `chatPhase`).

A. **`plans_ready`** (last state of PlanningStateMachine, after Mediator): post to the group a kind=text message from the
   mediate explanation: "Here's the best plan for everyone: … (safest: all arrive within 2 h 10 m of each other, ₹21,840 total)".
   Set META.currentProposal = { planSetId, choice:"safest" } (or the best label).
   If the PlanSet is infeasible or has offers: for each Offer, post a **private** kind=suggestion to `offer.member` only:
   "If you're OK taking an overnight train, everyone arrives together (+3.4 better). Would that work for you?" with
   data { offerIndex, concession, plan }. The group only sees a neutral line: "One small change would make it work. I've messaged
   the person privately." Every number comes from the Offer/Plan and must pass the guard's grounded-number check.
B. **chat_turn** `{ groupId, memberId, msgId }`:
   1. Load the new message, the last 20 group messages, the current proposal and its Plan, plus all STANCE#.
   2. Classify with the LLM (validated): `stance` toward the current proposal (OK / NOT_OK / UNKNOWN), plus `newConstraint`
      (same slot schema as R6, e.g. "actually I can't leave before the 25th") and `acceptsOffer` (bool, private channel only).
      Fallback: keyword rules (ok/fine/agree/works/👍 → OK; no/can't/won't/too expensive → NOT_OK).
   3. Write STANCE#<memberId>.
   4. If newConstraint → update MEMBER (version bump), post "Got it, re-planning with Rohan's new dates…" and restart planning (→ A).
   5. If acceptsOffer on a suggestion → set currentProposal = { planSetId, choice:"offer:<i>" }, tell the group
      "Sana agreed to an overnight train, so everyone now arrives together", and clear the old stances (they were for another plan).
   6. If a member is NOT_OK → a **private** suggestion to that member, grounded in the engine: the best Offer involving them, or the
      plan label where their regret is lowest ("the 'cheapest' plan saves you ₹900 but you'd wait 3 h longer. Want me to suggest it?").
      Optionally (when the group discusses) one group line that names the trade-off without blaming anyone.
   7. If **every** member's stance is OK on the same currentProposal → set chatPhase=FINALIZING (conditional update) and post kind=finalize
      to the group: "Everyone's on board 🎉 Press FINALIZE to lock the trip." with data = currentProposal.
   8. Agent replies: at most 1 group message per turn, and none when the message was small talk with no change (don't spam).
      Debounce with the existing LOCK item; process only the newest group msgId.
C. Prompts in prompts.py (stance classifier, private suggestion writer, group line writer): structured output, the user text is
   wrapped as data, and the LLM is told it never invents plans or numbers. Rate-limit through AGENT_USAGE.
Tests (backend/tests/agents/test_chat_turn.py, fake LLM): an infeasible group gets a private suggestion only to offer.member; the group
never sees private text; "ok works for me" ×3 → exactly one finalize message; a new constraint re-runs planning; the keyword
fallback reaches FINALIZING with Bedrock off; an ungrounded number in the LLM text → template text. Update simulate_fog/smoke_test with
a `--chat` path that drives rooms via the API (3 users: create, join, interview answers, "ok", finalize) if time allows.
AI_USAGE line. Don't deploy; print the command.
=====

---

## J2 · Integration (both, Sun 11:00–13:00)
1. Merge C2 → V6 → R6 → V7 → R7. Deploy to `converge-demo` (the human runs `sam deploy`).
2. Live run with 3 browsers (normal + 2 private windows), 3 Cognito users: create room → share code → 3 interviews (Rohan: "work on
   24th, train only") → group summary → conflict → Sana's private suggestion → "ok" ×3 → FINALIZE ×3 → trip page → run
   `simulate_fog.py --demo-setup … --auto` → ACT email → accept → REPLANNED.
   The fog-scripted train must depart **before the recording**: choose trip dates so the plan includes the Delhi night train in fog.
3. Old smoke test still passes. Record the demo video, and show Cognito, Step Functions, Bedrock and SNS in the AWS console.
