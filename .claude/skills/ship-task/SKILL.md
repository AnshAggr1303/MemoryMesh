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
- Resume, do not restart: if a branch `task/<task-id>-*` already exists (`git branch -a --list "*task/<task-id>-*"`)
  with commits ahead of main, `git switch` to it, `git merge origin/main`, and continue from that work
  (read its commits and files first; fix what is broken, finish what is missing). Never discard it.
- Otherwise: `git switch main && git pull --ff-only`, then `git switch -c task/<task-id>-<short-slug>`.
- Read `CLAUDE.md`, then only the spec sections the issue lists in `docs/spec.md`,
  then each case for this task in `tests/cases.yaml`.

## 3. Tests first (red)

- Use the **test-designer** subagent, in the FOREGROUND (never `run_in_background`: a headless session that ends while a background agent runs loses its result). Give it the task id, the case IDs and the spec sections.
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

**UI tasks (screenshot in the done-when):** run `make dev-reset` first, so the graph is the clean
seed, then start the API (`USE_FAKES=1`) and `pnpm dev`, take the screenshot into
`docs/ui/screenshots/`, and stop the servers. If a screenshot is still impossible, do not STOP:
open the PR anyway with the line `Screenshot: pending (human)` in the body, label it
`needs-human`, and move on to the next task.

## 6. Self-review

- Use the **reviewer** subagent, in the FOREGROUND (never `run_in_background`), with: the issue number, `git diff main...HEAD`, and the spec sections.
- If it returns CHANGES_REQUESTED, fix every blocker, re-run step 4's checks, and ask again.
  At most 2 review rounds; still blocked → STOP and report the blockers.

## 7. Open the PR

- `git push -u origin HEAD`
- Fill `.github/pull_request_template.md` and create the PR:
  `gh pr create --title "<type>(<scope>): <summary>" --body-file <filled-template>`
  The body must contain `Closes #<N>` and a line `Task: <task-id>`.

## 8. Merge request (no CI polling)

Headless runs cannot poll CI, so do not run `gh pr checks --watch` or wait in Claude.
Write PR bodies to a file inside the repo (`.autopilot/pr-<N>.md`), never `/tmp`.

- If the args include `--no-merge`, or the issue has label `risk:high` → STOP here and tell
  the user: "PR #<n> is open and reviewed. Read it, then merge it with --squash --delete-branch."
  (autopilot labels it `needs-human` and moves on.)
- Otherwise request auto-merge right after creating the PR (branch protection still requires
  green CI): `gh pr merge <n> --auto --squash --delete-branch`. Then end the task with the report.
  In an interactive session you may watch CI with `gh pr checks --watch` and fix failures (max 3 rounds).

## 9. (merged into step 8)

## 10. Report

Finish with:
- PR link and final state (auto-merge requested, or waiting for the human)
- Cases covered (IDs) and any new cases added
- The done-when output (short)
- **Explain-back**: 3–6 bullets on what changed and why, in plain words
