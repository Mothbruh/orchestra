#!/usr/bin/env python3
"""PreToolUse hook for Herdr reviewers and workers (wired in by `hrd`).

Nobody but the orchestrator publishes: `git push` and `gh pr ...` are refused for
every role. A reviewer additionally may not commit or write outside the task folder.
This matches commands by pattern: it is a guardrail against a misread brief, not a sandbox.
"""
import json
import os
import re
import sys

role = os.environ.get("HRD_ROLE", "worker")
task_dir = os.path.realpath(os.environ.get("HRD_TASK_DIR", "/nonexistent"))

try:
    call = json.load(sys.stdin)
except Exception:
    sys.exit(0)
tool = call.get("tool_name", "")
inp = call.get("tool_input") or {}


def deny(why):
    print(f"Blocked by the Herdr sign-off rules: {why}", file=sys.stderr)
    sys.exit(2)


if tool == "Bash":
    # Drop quoted text first, so a message that merely mentions "git push" is not refused.
    cmd = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", inp.get("command", ""))
    if re.search(r"\bgit\b[^\n;&|]*\bpush\b", cmd):
        deny("only the orchestrator pushes, after the user has reviewed the diff. Commit locally and report.")
    if re.search(r"\bgh\s+pr\s+(create|merge|ready|edit|close|reopen)\b", cmd):
        deny("only the orchestrator opens or changes pull requests, after the user's sign-off.")
    if role == "reviewer" and re.search(
            r"\bgit\b[^\n;&|]*\b(commit|add|checkout|switch|reset|restore|stash|merge|rebase|cherry-pick|apply|rm|mv|clean)\b", cmd):
        deny("a reviewer does not change the repo. Report findings only.")
elif tool in ("Edit", "Write", "NotebookEdit"):
    path = os.path.realpath(inp.get("file_path") or inp.get("notebook_path") or "")
    rules = os.path.dirname(os.path.realpath(__file__))
    if path.startswith(rules + os.sep):
        deny("the role files and this hook are the orchestrator's; nobody else edits them.")
    if role == "reviewer" and not (path == task_dir or path.startswith(task_dir + os.sep)):
        deny(f"a reviewer writes only its report under {task_dir}.")
sys.exit(0)
