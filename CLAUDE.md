@AGENTS.md

# Rules for Claude Code in this repo (both team members)

## Hackathon rules (AWS Winter Hacks 2026 — these are not optional)
- Build window: Thu 17 Dec 2026 08:00 IST → Sun 20 Dec 2026 23:59 IST. Never copy code from projects started before the
  window opened, even if asked to "reuse" something.
- Open-source libraries, public APIs, boilerplate and starter templates are allowed. Whenever you add a dependency, add it
  with its licence to README → "Credits" in the same change.
- The work must be ours. Anything we didn't write needs a credit and a licence that allows use. Never paste code from the
  web without saying where it came from.
- The project must use AWS, and the demo video must show it. Prefer solutions where AWS does visible work.
- AI coding tools are allowed but must be listed in the writeup. After each task, append one line to `docs/AI_USAGE.md`
  (see the format there): what you generated and what the human wrote.

## Team rules (from AGENTS.md, repeated because they matter)
- Only edit paths the current developer owns (see the Ownership table in AGENTS.md and `.github/CODEOWNERS`).
  If the task needs another owner's file, stop and write the request down instead.
- `shared/contracts/**` and `backend/layers/common/**` change only in a `contracts/*` branch, never as a side effect.
- Use the shapes in `shared/contracts/CONTRACTS.md` exactly. Never invent a field.

## Safety and cost
- Never run `sam deploy`, `sam delete`, `aws ... delete-*`, `git push`, `git push --force`, or anything that spends money or
  deletes data without asking first. Suggest the command; the human runs it.
- Never create always-on AWS resources (EC2, NAT Gateway, RDS, OpenSearch domains, SageMaker endpoints).
- Never write secrets, tokens or emails into the repo or logs.

## Mock data honesty
Timetables, fares and delays are mocked (`tools/mockdata`); weather is live (Open-Meteo). Say so wherever it matters.

## Guiding Rules
Always give explanation to any questions asked concisely and in short and excplain in deep only when asked.

You are very much welcome suggest enhancemenst or updates or better design choices apart from what's mentioned in the prompt
