#!/usr/bin/env python3
"""Claude Code PreToolUse hook that protects the human's learning work.

Rules
1. DENY any Claude action that modifies the guard itself (override file, zone list, this script, personal settings).
2. DENY any Edit/Write/MultiEdit that would remove a `TODO(human)` marker (only the human completes those).
3. ASK (permission prompt) before Claude edits a file listed in .claude/learning/human-zones.txt.
4. ASK before a Bash command that appears to write to a protected file (redirect, sed -i, tee, cp/mv, python -c ...).

Override for one action (rules 2-4 only): the HUMAN creates .claude/learning/ALLOW_ONCE in their own terminal;
the hook deletes it after one use. Any internal error -> no decision (normal permission flow).
"""
import fnmatch
import json
import os
import re
import sys

MARK = "TODO(human)"
GUARDED = ("ALLOW_ONCE", "human-zones.txt", "learning_guard.py", "settings.local.json", "CLAUDE.local.md")
WRITE_RE = re.compile(r"(>|\bsed\s+-i|\btee\b|\bcp\b|\bmv\b|\bperl\s+-i|\bpython3?\s+-c|\btruncate\b|\brm\b|\btouch\b"
                      r"|Set-Content|Out-File|New-Item|Remove-Item)")


def emit(decision, reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                              "permissionDecision": decision,
                                              "permissionDecisionReason": reason}}))


def decide(data, root, zones):
    """Return (decision, reason, overridable) or None for 'no opinion'."""
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}

    def rel(p):
        try:
            return os.path.relpath(os.path.abspath(p), root).replace("\\", "/")
        except ValueError:
            return str(p).replace("\\", "/")

    if tool in ("Edit", "Write", "MultiEdit"):
        path = ti.get("file_path", "")
        if any(g in path for g in GUARDED):
            return ("deny", "Claude must not modify the learning guard or personal settings; Rathish edits these himself.", False)
        if tool == "Edit":
            before, after = ti.get("old_string", ""), ti.get("new_string", "")
        elif tool == "MultiEdit":
            edits = ti.get("edits") or []
            before = "".join(e.get("old_string", "") for e in edits)
            after = "".join(e.get("new_string", "") for e in edits)
        else:
            try:
                with open(path, encoding="utf-8") as f:
                    before = f.read()
            except (OSError, UnicodeDecodeError):
                before = ""
            after = ti.get("content", "")
        if before.count(MARK) > after.count(MARK):
            return ("deny", f"This edit would remove a {MARK} block in {rel(path)}. Those are Rathish's to implement: "
                            "offer a hint instead (he can override once with .claude/learning/ALLOW_ONCE).", True)
        r = rel(path)
        if any(fnmatch.fnmatch(r, z) for z in zones):
            return ("ask", f"{r} is a learning zone (Rathish writes the core logic here). Approve only if Claude is adding "
                           "a scaffold / TODO(human) stub or a fix you asked for.", True)
        return None

    if tool == "Bash":
        cmd = str(ti.get("command", "")).replace("\\", "/")
        if not WRITE_RE.search(cmd):
            return None
        if any(g in cmd for g in GUARDED):
            return ("deny", "Claude must not create or change the learning guard, its override file or personal settings.", False)
        for z in zones:
            stem = z.split("*")[0].rstrip("/")
            if stem and stem in cmd:
                return ("ask", f"This command may modify the learning zone '{z}'. Use the Edit tool so the change can be "
                               "reviewed, or leave this file to Rathish.", True)
    return None


def main():
    data = json.load(sys.stdin)
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    learning = os.path.join(root, ".claude", "learning")
    zones = []
    try:
        with open(os.path.join(learning, "human-zones.txt"), encoding="utf-8") as f:
            zones = [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
    except OSError:
        pass

    result = decide(data, root, zones)
    if result is None:
        return
    decision, reason, overridable = result
    allow_once = os.path.join(learning, "ALLOW_ONCE")
    if overridable and os.path.exists(allow_once):
        os.remove(allow_once)          # one-time human override: fall through to the normal permission flow
        return
    emit(decision, reason)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
