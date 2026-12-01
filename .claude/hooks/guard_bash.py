#!/usr/bin/env python3
"""PreToolUse guard: block dangerous shell commands. Exit 2 = block, reason on stderr."""

import json
import re
import sys

BLOCKED = [
    (r"\bgit\s+push\b[^&;|]*(--force|\s-f\b)", "Force-push is not allowed."),
    (r"\bgit\s+push\b[^&;|]*\bmain\b", "Never push to main; open a PR from a task/ branch."),
    (r"\bgit\s+(commit|merge)\b.*--no-verify", "Don't skip hooks."),
    (r"\bgh\s+pr\s+merge\b(?!.*--auto)", "Merge only with --auto so CI must pass first."),
    (r"\brm\s+-rf\s+(/|~|\.|\*)(\s|$)", "Refusing a broad rm -rf."),
    # Only when .env itself is the file being read, not when text merely mentions it.
    (
        r"(^|[;&|]\s*)(cat|less|more|head|tail|bat|source|\.)(\s+-\S+(\s+\d+)?)*\s+(\S*/)?\.env(\.local|\.production)?(\s|$)",
        "Don't read .env; secrets stay out of the transcript.",
    ),
    (r"--admin\b", "Admin overrides bypass branch protection."),
]


def main() -> int:
    data = json.load(sys.stdin)
    cmd = (data.get("tool_input") or {}).get("command", "")
    for pattern, reason in BLOCKED:
        if re.search(pattern, cmd, re.MULTILINE):
            print(f"Blocked by guard_bash: {reason} Command: {cmd[:200]}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
