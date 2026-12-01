#!/usr/bin/env python3
"""Stop hook: before Claude ends a turn, run the fast unit tests if Python changed.

Exit 2 sends the failures back to Claude so it keeps fixing instead of stopping.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def changed_python(root: Path) -> bool:
    out = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return any(line.rstrip().endswith(".py") for line in out.splitlines())


def main() -> int:
    data = json.load(sys.stdin)
    # Already continuing because of this hook: let Claude stop to avoid a loop.
    if data.get("stop_hook_active"):
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", "."))
    backend = root / "backend"
    if not (backend / "tests").exists() or not changed_python(root):
        return 0
    try:
        result = subprocess.run(
            [
                "python3",
                "-m",
                "pytest",
                "-q",
                "-x",
                "-m",
                "not integration",
                "--no-header",
            ],
            cwd=backend,
            capture_output=True,
            text=True,
            timeout=150,
            check=False,
        )
    except subprocess.TimeoutExpired:
        print("Unit tests timed out after 150 s; check for a hang.", file=sys.stderr)
        return 2
    # 0 = passed, 5 = no tests collected yet (fine early on)
    if result.returncode in (0, 5):
        return 0
    tail = "\n".join((result.stdout + result.stderr).splitlines()[-40:])
    print(
        f"Unit tests are failing. Fix them before finishing:\n{tail}", file=sys.stderr
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
