#!/usr/bin/env python3
"""Create labels, milestones and one GitHub issue per task in tasks/tasks.yaml.

  python scripts/create_issues.py --dry-run   # print what would happen
  python scripts/create_issues.py             # create (skips issues whose title already exists)

Needs: gh CLI logged in (gh auth login), run from inside the repo.
Writes tasks/issue_map.json (task id -> issue number), used by next_task.py.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("PyYAML missing: pip install pyyaml")

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "tasks" / "tasks.yaml"
CASES = ROOT / "tests" / "cases.yaml"
MAP = ROOT / "tasks" / "issue_map.json"

LABELS = {
    "type:task": "1d76db",
    "risk:high": "d93f0b",
    "status:ready": "0e8a16",
    "area:infra": "c5def5",
    "area:engine": "5319e7",
    "area:graph": "0052cc",
    "area:worker": "006b75",
    "area:llm": "fbca04",
    "area:extract": "e99695",
    "area:read": "bfd4f2",
    "area:eval": "d4c5f9",
    "area:ui": "f9d0c4",
    "needs-human": "d93f0b",
    **{f"day:{d}": "ededed" for d in range(1, 10)},
}


def gh(args: list[str], dry: bool, capture: bool = False) -> str:
    if dry:
        print("DRY gh " + " ".join(a if " " not in a else repr(a) for a in args))
        return ""
    res = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        sys.exit(f"gh {' '.join(args[:3])} failed: {res.stderr.strip()}")
    return res.stdout


def issue_body(task: dict, cases: dict, issue_map: dict) -> str:
    deps = [
        f"#{issue_map[d]}" if d in issue_map else f"task {d}"
        for d in task.get("depends_on", [])
    ]
    lines = [
        f"Task: {task['id']}",
        "",
        f"**Goal:** {task['goal']}",
        "",
        f"**Spec sections** (`docs/spec.md`): {', '.join(task['spec'])}",
        "",
        f"**Done when:** `{task['done_when']}`",
        "",
        f"**Depends on:** {', '.join(deps) if deps else 'nothing'}",
    ]
    if task.get("fallback"):
        lines += ["", f"**Fallback if blocked:** {task['fallback']}"]
    lines += ["", "### Test cases (`tests/cases.yaml`)", ""]
    if task["cases"]:
        lines += ["| Case | Given | Then |", "| --- | --- | --- |"]
        for cid in task["cases"]:
            c = cases[cid]
            lines.append(f"| `{cid}` | {c['given']} | {c['then']} |")
    else:
        lines.append(
            "No automated cases: the done-when check is manual. Attach a screenshot or link to the PR."
        )
    lines += [
        "",
        "### Definition of done",
        "- [ ] Every case above has a test marked `@pytest.mark.case(...)`, and all pass",
        "- [ ] `make check` passes (and `make test-int` if the DB is touched)",
        "- [ ] Done-when output pasted in the PR",
        "- [ ] PR has an Explain-back section",
        "",
        "Run it with Claude Code: `/ship-task <this issue number>`",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    dry = args.dry_run

    spec = yaml.safe_load(TASKS.read_text())
    cases = yaml.safe_load(CASES.read_text())

    # Every case a task names must exist in the catalog.
    missing = [
        (t["id"], c) for t in spec["tasks"] for c in t["cases"] if c not in cases
    ]
    if missing:
        sys.exit(f"cases missing from tests/cases.yaml: {missing}")

    for name, color in LABELS.items():
        gh(["label", "create", name, "--color", color, "--force"], dry)

    existing_ms = (
        {}
        if dry
        else {
            m["title"]: m["number"]
            for m in json.loads(
                gh(
                    ["api", "repos/{owner}/{repo}/milestones?state=all&per_page=100"],
                    dry,
                )
                or "[]"
            )
        }
    )
    for ms in spec["milestones"].values():
        if ms["title"] not in existing_ms:
            gh(
                [
                    "api",
                    "repos/{owner}/{repo}/milestones",
                    "-f",
                    f"title={ms['title']}",
                    "-f",
                    f"due_on={ms['due']}T18:29:59Z",
                ],
                dry,
            )

    existing = (
        {}
        if dry
        else {
            i["title"]: i["number"]
            for i in json.loads(
                gh(
                    [
                        "issue",
                        "list",
                        "--state",
                        "all",
                        "--limit",
                        "300",
                        "--json",
                        "title,number",
                    ],
                    dry,
                )
                or "[]"
            )
        }
    )
    issue_map: dict[str, int] = json.loads(MAP.read_text()) if MAP.exists() else {}

    for task in spec["tasks"]:  # in order, so dependencies already have numbers
        title = task["title"]
        if title in existing:
            issue_map[task["id"]] = existing[title]
            print(f"exists  #{existing[title]}  {title}")
            continue
        day = task["id"].split(".")[0]
        labels = ["type:task", f"area:{task['area']}", f"day:{day}", "status:ready"]
        if task.get("risk") == "high":
            labels.append("risk:high")
        body = issue_body(task, cases, issue_map)
        label_args = [arg for lab in labels for arg in ("--label", lab)]
        out = gh(
            [
                "issue",
                "create",
                "--title",
                title,
                "--body",
                body,
                "--milestone",
                spec["milestones"][day]["title"],
                *label_args,
            ],
            dry,
        )
        if not dry:
            number = int(out.strip().rstrip("/").split("/")[-1])
            issue_map[task["id"]] = number
            print(f"created #{number}  {title}")

    if not dry:
        MAP.write_text(json.dumps(issue_map, indent=2) + "\n")
        print(
            f"wrote {MAP.relative_to(ROOT)}; commit it so next_task.py works everywhere"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
