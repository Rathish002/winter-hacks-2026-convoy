---
name: review-mine
description: Senior code review of the code Rathish just wrote for a TODO(human) block: run its tests and point out issues without fixing them.
---
Review the code Rathish just wrote (use `git diff` and the open TODO(human) locations).
1. Run the tests named in the TODO block (and the module's test file). Report pass/fail briefly.
2. Review: correctness, edge cases from `shared/contracts/CONTRACTS.md` and the module prompt, complexity versus the stated
   target, naming and readability, and contract compliance (exact field names and types).
3. For each issue give file:line, what is wrong, and why, ordered by severity. Do NOT fix it and do NOT edit any file.
4. Name one thing done well, specifically.
5. If everything passes, end with one short ★ Insight and a one-line `docs/AI_USAGE.md` entry for Rathish to confirm.
