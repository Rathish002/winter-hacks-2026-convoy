# Demo runbook: 2 people, date conflict → negotiation → plan → GPS → fog alert → Plan B (record Sun 20 Dec, live part 22:15–23:30 IST)

Calibrated by running the real core code locally on the real data:
- `engine.solve` and `concessions.find_deals` for the conflict;
- `estimate` → `forecast_journey` → `p_miss` → `alert_level` for the alert, with the demo fog file below.

Expected numbers are in the tables.

**What's real and what's scripted (say this in the video):**
- Real: the AWS pipeline (Step Functions, Lambda, DynamoDB, SNS email, S3), the planner, the deal finder, the
  estimator and the alert logic.
- Scripted: the fog (`FogMode=demo`), the GPS position (Chrome Sensors) and the "board shows" delays.
- Mock: the timetables, which use real train numbers from datameet but are not live.
- Demo setting: the meetup time.

---------------------------------------------------------------------------------------------------------------------
## 0. Setup (≈ 10 min)

1. Upload tonight's scripted fog: a night fog window at Kota on Rohan's route. **Upload it before you deploy**,
   because Lambdas cache this file per container.
   ```powershell
   aws s3 cp tools/demo/fog_scenario_tonight.json s3://converge-rathish-databucket-yaga22b1tff0/data/fog_scenario.json
   ```
2. Deploy in demo fog mode. If Bedrock is still blocked, also use the stand-in LLM (key in SSM):
   ```powershell
   cd backend; sam build --use-container
   sam deploy --config-env rathish --parameter-overrides "StageName=rathish BedrockModelId=apac.amazon.nova-lite-v1:0 FogMode=demo LlmProvider=openai"
   ```
3. Set up two browsers.
   - **Rohan:** a normal Chrome window. Open DevTools (F12) → ⋮ → More tools → **Sensors**, and dock DevTools to the
     right.
   - **Sana:** a second Chrome profile or an incognito window.
   - Each person signs in with their own account.
   - Both emails must have **confirmed** the SNS subscription email.
4. Keep two AWS console tabs open:
   - **Step Functions** → `MonitorStateMachine-…`
   - **EventBridge** → Scheduler → Schedules

**Timing:**
- Finish sections 1–3 (planning) any time before 21:35, when Rohan's train leaves.
- Start the live part (section 5) at **22:15 or later**. Calibrated for 22:15–23:30.

---------------------------------------------------------------------------------------------------------------------
## 1. Room (Rohan)

Create the room with name **Goa Christmas** and trip dates **22 Dec → 26 Dec**, which means arrivals from Tuesday the
22nd to Friday the 25th. Send the room code to Sana, and Sana joins.

## 2. Interview: type these lines (answer any follow-up with the same facts)

**Rohan**
1. `Hi! I'm Rohan, travelling from Delhi.`
2. `Trains only, sleeper class is fine. Budget 1200 rupees. And please no overnight trains, I can never sleep on them.`
3. `I have to be in Goa by Tuesday the 22nd at noon, I'm collecting the villa keys.`
4. `If something goes wrong on the way, I'm OK to switch to a flight or a cab and stretch my budget a bit.`

Check that the summary shows: DEL, train, ₹1,200, **no overnight**, arrive by Tue 22 Dec 12:00, and could relax to
flight / bus / budget+15%.

**Sana**
1. `Hey, Sana here, coming from Mumbai.`
2. `Train only, my budget is 500 rupees, cheapest is best.`
3. `I'm in office till Tuesday, so I can only leave Mumbai on Wednesday the 23rd, from 9 am.`

Check that the summary shows: BOM, train, ₹500, leave after Wed 23 Dec 09:00.

If a detail is missing, correct it in plain words, for example: `Correction: I must reach Goa by Tuesday 22nd noon`.

## 3. Group chat: a date conflict plus an overnight ask

Two conflicts at once:
- **Dates:** Rohan must be in Goa by Tuesday noon; Sana can't leave Mumbai before Wednesday 9 am.
- **Overnight:** every train from Delhi to Goa runs overnight, and Rohan said no overnight trains.

So **no plan fits** (Rohan can't even reach Goa on his own terms). The deal finder (`concessions.find_deals`) tries
every change and re-plans after each one. Calibrated on the real data, its two best deals cost the same (4.5):

| Deal | Who is asked (privately) | Journeys |
|---|---|---|
| A | **Rohan**: travel overnight **and** arrive 2 days later | Rohan 12284 Tue 22 21:35 → Thu 24 01:08 (₹1,030); Sana Wed 23 17:49 → Thu 01:08 (₹370) |
| B | **Rohan**: travel overnight. **Sana**: leave 2 days earlier | Rohan 12284 **Sun 20 21:35 → Tue 22 01:08** (₹1,030); Sana 12284 **Mon 21 17:49 → Tue 22 01:08** (₹370) |

**Answer the asks with the buttons under them.** A typed "yes, overnight is fine" is also read as a new
preference and starts a fresh search, which skips the story.

| Step | Where | Who | Type / tap | What happens |
|---|---|---|---|---|
| 1 | Group | Agent | | "Hmm, no plan works for everyone just yet…" (no names, nothing about private asks) |
| 2 | Rohan's private chat | Agent | | Deal A: overnight train arriving Thursday 01:08. Would that work? |
| 3 | Rohan's private chat | Rohan | `No, I can't arrive on Thursday. I have to be in Goa by Tuesday noon for the villa keys.` (or tap **No, I'd rather not**) | The agent remembers he declined that journey and moves on |
| 4 | Group | Agent | | "Still no plan that works for everyone, but I'm not giving up…" |
| 5 | Rohan's private chat | Agent | | Deal B: "would you be okay with an overnight train?" Sunday 21:35 → Tue 01:08, ₹1,030 |
| 6 | Sana's private chat | Agent | | Deal B: "could you leave 2 days earlier?" Mon 17:49 → Tue 01:08, ₹370 |
| 7 | Rohan's private chat | Rohan | tap **Yes, that works** | Private: "Thanks, that really helps!" Group: nothing yet (Sana hasn't answered) |
| 8 | Sana's private chat | Sana | tap **Yes, that works** | Group: "Good news…" + the plan in plain sentences + "Does this work for everyone?" |
| 9 | Group | Sana | `Works for me 👍` | |
| 10 | Group | Rohan | `Perfect, let's lock it.` Then press **FINALIZE** | Plan locked; trip page opens |

- If the agent starts with deal B (same cost), you skip steps 2–4. Both kinds of ask still appear.
- Steps 7 and 8 can happen in either order. The plan reaches the group only after both have said yes.
- Final plan: both on train 12284, Rohan from Delhi (Sun 21:35), Sana from Mumbai (Mon 17:49), arriving at Madgaon
  at the same minute (Tue 01:08). For the fog part, use section 5b: it works with this plan at any time of day.

In the video: "Rohan boards the 21:35 from Delhi tonight. We'll follow him live."

## 4. After the lock (do a and b straight away)

a. Disable the automatic monitor so that you trigger every run yourself: EventBridge → Scheduler → Schedules →
   `converge-<groupId>` → **Disable**. The groupId is in the trip page URL `/g/<groupId>/trip`.

b. Set the meetup to arrival + 100 min (labelled as a demo setting) and clear any earlier estimate:
   ```powershell
   python tools/demo/set_meetup.py --stack converge-rathish --group <groupId> --name Rohan --slack-h 1.67 --reset
   ```
   It should print: `Meetup target … -> Tue 22 Dec 02:48 (DEMO SETTING)`.

   If you leave a long gap before section 5, run this command again just before it, to clear any automatic run.

## 5. Live part (22:15 or later): GPS, then fog, one monitor run per step

**GPS: Rohan is on time.** In Rohan's Sensors panel, set Location → Other… and enter the row for the current time.
These are points on the demo route Delhi → Kota where 12284 is scheduled to be.

| Clock (IST) | Latitude | Longitude | Around |
|---|---|---|---|
| 22:15 | 28.122 | 77.014 | Rewari side |
| 22:30 | 27.939 | 76.940 | |
| 22:45 | 27.756 | 76.866 | |
| 23:00 | 27.572 | 76.793 | Alwar side |
| 23:15 | 27.389 | 76.719 | |
| 23:30 | 27.206 | 76.645 | |

Use the row at or just before the current time.
1. In My journey, switch **Share location ON**. Within about 30 s the blue pulsing marker appears and the card shows
   "📍 GPS · just now".
2. Then **switch Share location OFF.** Story: "his phone loses signal in the fog". This matters: with sharing on, the
   app keeps sending this on-time position, which would contradict the delays reported next.

**Monitor runs:** after each step, go to Step Functions → `MonitorStateMachine-…` → **Start execution** → input
`{"groupId":"<groupId>"}`. Wait until it finishes (about 10–20 s; show the graph). The trip page refreshes every 15 s.

| # | Rohan does (My journey) | Run → expected level | What to point at |
|---|---|---|---|
| 1 | The GPS ping above | **WATCH**, pMiss ≈ 0.19–0.26 | Marker on the route; **Kota shown amber, "fog 60% (demo)"** ahead; forecast ≈ +1 h from the fog ahead |
| 2 | Tap **🐢 Crawling** | **WATCH**, pMiss ≈ 0.20–0.26 | Uncertainty grows (in fog the estimate's ± widens) |
| 3 | Under "Board or app shows a delay?" tap **+1 h** | **HEADS-UP**, pMiss ≈ 0.38–0.44 | Yellow banner + heads-up email; Moments: automatic "delay changed" post |
| 4 | Tap **+2 h** | **ACT**, pMiss ≈ 0.62–0.66 | The run **pauses at RequestConfirmation** (show the graph). Email to Rohan with choices. Trip page lists options: Stay / Shift meetup / Get off at **Vadodara** → flight BDQ→Goa / taxi |

Why GPS isn't the trigger here: GPS sets where Rohan is. Early in the trip his fix can't be more than about an hour
behind schedule. That raises the level to HEADS-UP at most (calibrated), so the larger delay comes from the station
board. Later in a real trip, a fix hours behind schedule is enough for ACT by itself.

### 5b. Live with the scheduler on (any time of day): "fast forward" → live GPS at Kota → HEADS-UP → ACT
MOCK fog and timetable shift (DEMO SETTING, say so on screen). Upload `tools/demo/fog_scenario_kota_now.json` to
`s3://<DataBucket>/data/fog_scenario.json` **before** the deploy (`FogMode=demo`). Keep the EventBridge schedule on.
To avoid waiting 15 min per step, either click **Start execution** on MonitorStateMachine (input `{"groupId":"<id>"}`)
after each step, or edit the schedule to `rate(1 minute)` while recording (put it back after).

| # | Do | Next run shows (calibrated) |
|---|---|---|
| 0 | `python tools/demo/fog_alert_demo.py --stack converge-rathish --group <groupId> --name Rohan --step setup` (shifts the timetable so Rohan passed Kota 75 min ago on paper; writes 3 earlier on-time GPS fixes; meetup = arrival + 2.4 h) | **WATCH**, pMiss ≈ 0.27 |
| 1 | Rohan: Sensors → Location → Other → **lat 25.18, lon 75.83** (Kota) *first*, then **Share location ON**. Within ~25 min of step 0 | **HEADS-UP**, pMiss ≈ 0.47–0.58: GPS pin at Kota, behind the timetable estimate, Kota 90 % fog, Panvel 60 % ahead |
| 2 | Rohan taps **Board shows +2 h** | **ACT**, pMiss ≈ 0.64: run pauses at RequestConfirmation, email, Plan B = get off at Panvel and fly |

No browser? `--step kota` and `--step board` send the same two signals from the script (`--run-monitor` also starts a run).

## 6. Resolve (Rohan)

1. Click **Choose** on ★ Recommended in the alert, or use the accept link in the email. The paused execution resumes
   (show it: Apply goes green).
2. Rohan's journey changes. Sana's page shows the new plan, and Moments gets an automatic "plan changed" post.
3. Show Sana's browser: she sees the update without doing anything.

## 7. Moments (Sana, 30 s, any time after the lock)

Click 📸 Moments → note `Packed and ready! 🎒`, stop `Mumbai CSMT`, attach a JPEG/PNG under 5 MB → Share. Point out
that the upload goes straight to S3 through a presigned POST.

## 8. Cleanup (after recording)

```powershell
aws s3 cp shared/contracts/fixtures/fog_scenario.json s3://converge-rathish-databucket-yaga22b1tff0/data/fog_scenario.json
```
- Keep the monitor schedule disabled (or delete it in the console).
- Redeploy with `FogMode=live` when you want real fog again.

---------------------------------------------------------------------------------------------------------------------
## If something doesn't match

- **Rohan isn't on 12284 / 21:35.** The calibration doesn't apply. Re-check Rohan's "by Tuesday noon" and Sana's
  "Wednesday 9 am" in the interview summaries.
- **The level is one step lower than the table.** Run the monitor again after a minute.
- **The level is one step higher at step 1.** You started before 22:15, or an automatic run happened. Re-run 4b with
  `--reset` and ping again.
- **Replies sound like templates.** The LLM isn't reachable (Bedrock blocked and `LlmProvider` not set). The logic
  still works; the wording comes from the fallbacks.
