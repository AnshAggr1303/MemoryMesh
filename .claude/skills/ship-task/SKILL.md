---
name: ship-task
description: Take one GitHub issue from tasks/tasks.yaml through branch, tests-first implementation, checks, review, PR, CI and merge.
disable-model-invocation: true
argument-hint: "[issue-number | next] [--no-merge]"
allowed-tools: Bash(gh *) Bash(git *) Bash(make *) Bash(pytest *) Bash(python *) Bash(python3 *) Bash(uv *) Bash(docker compose *) Read Edit Write Grep Glob
---

Ship one task end to end. Arguments: `$ARGUMENTS`

Work through the steps in order. Do not skip a step, and stop with a clear report
whenever a step says STOP.

## 1. Pick the issue

- If the first argument is a number, that is the issue.
- If it is `next` (or empty), run `python scripts/next_task.py`. It prints an issue
  number, or nothing when no task is ready. Nothing → STOP: "No ready task".
- `gh issue view <N>` and read it fully. Note the **Task id** (e.g. `1.3`), the
  **Spec sections**, the **Cases**, the **Done when** check and the labels.
- If any issue in "Depends on" is still open → STOP and name it.

## 2. Prepare

- `git status` must be clean; otherwise STOP.
- `git switch main && git pull --ff-only`
- `git switch -c task/<task-id>-<short-slug>`
- Read `CLAUDE.md`, then only the spec sections the issue lists in `docs/spec.md`,
  then each case for this task in `tests/cases.yaml`.

## 3. Tests first (red)

- Use the **test-designer** subagent. Give it the task id, the case IDs and the spec sections.
  It writes tests only, one or more per case, each marked `@pytest.mark.case("<ID>")`.
- Run the new tests. They must fail because the code does not exist yet,
  not because of a typo or import error in the test. Fix the tests until that's true.
- Commit: `test(<scope>): cases for task <id>`

## 4. Implement (green)

- Write the smallest code that makes the tests pass and matches the spec sections.
- Respect the golden rules in CLAUDE.md (pure core, thresholds in config, no secrets).
- Run, and fix until all pass:
  - `make check`
  - `make test-int` if the task touches `graph/`, `write/apply.py`, `worker.py` or the golden replay
  - `make cases TASK=<task-id>`
- If you discover an edge case the spec missed, add a new case ID to `tests/cases.yaml`
  with a test, and mention it in the PR.
- Commit in small steps: `feat(<scope>): ...`, `fix(<scope>): ...`

## 5. Done-when check

Run the exact check from the issue's **Done when** and keep its output for the PR.
If it fails, go back to step 4. After 3 failed attempts → STOP and report what fails.

## 6. Self-review

- Use the **reviewer** subagent with: the issue number, `git diff main...HEAD`, and the spec sections.
- If it returns CHANGES_REQUESTED, fix every blocker, re-run step 4's checks, and ask again.
  At most 2 review rounds; still blocked → STOP and report the blockers.

## 7. Open the PR

- `git push -u origin HEAD`
- Fill `.github/pull_request_template.md` and create the PR:
  `gh pr create --title "<type>(<scope>): <summary>" --body-file <filled-template>`
  The body must contain `Closes #<N>` and a line `Task: <task-id>`.

## 8. CI

- `gh pr checks --watch`
- On failure: `gh run view --log-failed`, fix, commit, push, watch again. At most 3 rounds,
  then STOP with the failing job and the error.

## 9. Merge

- If the args include `--no-merge`, or the issue has label `risk:high` → STOP here and tell
  the user: "PR #<n> is green and reviewed. Read it, then run `gh pr merge <n> --squash --delete-branch`."
- Otherwise: `gh pr merge --auto --squash --delete-branch`, wait until merged
  (`gh pr view --json state`), then `git switch main && git pull --ff-only`.

## 10. Report

Finish with:
- PR link and final state (merged, or waiting for the human)
- Cases covered (IDs) and any new cases added
- The done-when output (short)
- **Explain-back**: 3–6 bullets on what changed and why, in plain words
