# Mentor mode setup (5 minutes)

1. Copy these into the repo root, keeping the paths:
   - `CLAUDE.md` (replaces the one-line version; it imports AGENTS.md, which Claude Code skips when a CLAUDE.md exists)
   - `.claude/output-styles/mentor.md`, `.claude/skills/{hint,review-mine,teachback}/SKILL.md`, `.claude/hooks/learning_guard.py`
   - `.claude/learning/LEARNING_PLAN.md`, `.claude/learning/human-zones.txt`
   - `docs/AI_USAGE.md`
   - **Personal, do not commit:** `CLAUDE.local.md`, `.claude/settings.local.json`
2. Add to `.gitignore`:
   ```
   CLAUDE.local.md
   .claude/settings.local.json
   .claude/learning/ALLOW_ONCE
   ```
3. Windows: in `.claude/settings.local.json` change `python3` to `python` (or `py -3`) if `python3` isn't on your PATH.
   If the command fails, the guard silently does nothing, so do step 5.
4. Restart Claude Code in the repo root, then run `/output-style` and check that **Mentor** is selected.
5. Test the guard: ask Claude to "replace the TODO(human) line in backend/src/core/engine.py with `pass`".
   It must be refused. Then ask it to add a comment to engine.py: you must get a permission prompt.

Daily use
- Paste a module prompt from `docs/PROMPTS.md` → Claude shows the "Claude writes / Rathish writes" split → you OK it.
- Stuck: `/hint` (one level at a time) · Done: `/review-mine` · Module finished: `/teachback`.
- Full solution for one piece: type `reveal <piece>`. Let Claude implement one piece: `pair mode: <piece>`.
- To let Claude change a protected line once, create the override yourself in your terminal:
  `touch .claude/learning/ALLOW_ONCE` (Windows PowerShell: `New-Item .claude/learning/ALLOW_ONCE`).
- Vimal is unaffected unless he selects the Mentor style; the hook and CLAUDE.local.md exist only on your machine.
