#!/usr/bin/env python3
"""Check that named test cases and tests agree.

  python scripts/check_cases.py                 # unknown IDs in tests -> fail; print coverage
  python scripts/check_cases.py --task 1.3      # also fail if any case of task 1.3 has no test
  python scripts/check_cases.py --from-pr-body  # read "Task: X.Y" lines from $PR_BODY (CI)

Static scan for @pytest.mark.case("ID") (and `// @case ID` in frontend/**/*.test.ts)
so it needs no imports from the app.
"""

import argparse
import os
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("PyYAML missing: pip install pyyaml")

ROOT = Path(__file__).resolve().parent.parent
CASES_FILE = ROOT / "tests" / "cases.yaml"
TEST_DIRS = [ROOT / "backend" / "tests", ROOT / "tests"]
MARK = re.compile(r"""mark\.case\(\s*["']([A-Z0-9][A-Z0-9-]*)["']\s*\)""")
TS_MARK = re.compile(r"//\s*@case\s+([A-Z0-9][A-Z0-9-]*)")  # frontend Vitest tests
TASK_LINE = re.compile(r"^\s*Task:\s*([0-9]+\.[0-9]+)\s*$", re.MULTILINE)


def load_cases() -> dict[str, dict]:
    data = yaml.safe_load(CASES_FILE.read_text()) or {}
    return {str(k): v for k, v in data.items()}


def scan_tests() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for base in TEST_DIRS:
        if not base.exists():
            continue
        for path in base.rglob("test_*.py"):
            for case_id in MARK.findall(path.read_text(encoding="utf-8")):
                found.setdefault(case_id, []).append(str(path.relative_to(ROOT)))
    web = ROOT / "frontend"
    if web.exists():
        for path in web.rglob("*.test.ts"):
            if "node_modules" in path.parts:
                continue
            for case_id in TS_MARK.findall(path.read_text(encoding="utf-8")):
                found.setdefault(case_id, []).append(str(path.relative_to(ROOT)))
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", action="append", default=[], help="task id, repeatable")
    ap.add_argument(
        "--from-pr-body", action="store_true", help="read Task: lines from $PR_BODY"
    )
    args = ap.parse_args()

    tasks = list(args.task)
    if args.from_pr_body:
        tasks += TASK_LINE.findall(os.environ.get("PR_BODY", ""))

    cases = load_cases()
    tested = scan_tests()
    errors: list[str] = []

    for case_id, files in sorted(tested.items()):
        if case_id not in cases:
            errors.append(
                f"unknown case id {case_id} used in {', '.join(files)}; add it to tests/cases.yaml"
            )

    for task in tasks:
        wanted = sorted(cid for cid, c in cases.items() if str(c.get("task")) == task)
        missing = [cid for cid in wanted if cid not in tested]
        print(
            f"task {task}: {len(wanted) - len(missing)}/{len(wanted)} cases have tests"
        )
        errors += [f"task {task}: case {cid} has no test" for cid in missing]

    total = len(cases)
    covered = sum(1 for cid in cases if cid in tested)
    print(f"overall: {covered}/{total} cases have tests")

    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
