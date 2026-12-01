#!/usr/bin/env python3
"""PostToolUse: auto-format and lint-fix any Python file Claude just edited."""

import json
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    data = json.load(sys.stdin)
    path = (data.get("tool_input") or {}).get("file_path", "")
    if not path.endswith(".py") or not Path(path).exists() or not shutil.which("ruff"):
        return 0
    # Formatting never blocks; real lint errors surface in `make check`.
    subprocess.run(["ruff", "format", "--quiet", path], check=False)
    subprocess.run(["ruff", "check", "--fix", "--quiet", path], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
