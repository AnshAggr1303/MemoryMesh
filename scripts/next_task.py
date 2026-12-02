#!/usr/bin/env python3
"""Print the issue number of the next task to build, or nothing if none is ready.

Next = first task in tasks.yaml order whose issue is open and whose dependencies' issues are closed.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("PyYAML missing: pip install pyyaml")

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    tasks = yaml.safe_load((ROOT / "tasks" / "tasks.yaml").read_text())["tasks"]
    map_file = ROOT / "tasks" / "issue_map.json"
    if not map_file.exists():
        sys.exit(
            "tasks/issue_map.json missing: run python scripts/create_issues.py first"
        )
    issue_map = json.loads(map_file.read_text())
    out = subprocess.run(
        [
            "gh",
            "issue",
            "list",
            "--state",
            "all",
            "--limit",
            "300",
            "--json",
            "number,state",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    state = {i["number"]: i["state"] for i in json.loads(out)}

    # An issue whose PR waits for a human is not "ready": autopilot moves on.
    prs = subprocess.run(
        ["gh", "pr", "list", "--state", "open", "--label", "needs-human", "--limit", "100",
         "--json", "body"],
        capture_output=True, text=True, check=True,
    ).stdout
    waiting = {
        int(n)
        for pr in json.loads(prs)
        for n in re.findall(r"(?:Closes|Fixes|Resolves)\s+#(\d+)", pr["body"] or "", re.I)
    }

    def closed(task_id: str) -> bool:
        return state.get(issue_map.get(task_id, -1)) == "CLOSED"

    for t in tasks:
        num = issue_map.get(t["id"])
        if num is None or state.get(num) != "OPEN" or num in waiting:
            continue
        if all(closed(d) for d in t.get("depends_on", [])):
            print(num)
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
