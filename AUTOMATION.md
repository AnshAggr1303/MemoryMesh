# MemoryMesh build automation

Issue → branch → tests first → code → checks → review → PR → CI → merge, one task at a time,
driven by Claude Code. You stay in charge at two points: before shipping each task (autopilot asks)
and before merging `risk:high` tasks (the engine, golden replay, extraction, retrieval, deploy).

```text
tasks/tasks.yaml ──create_issues.py──► GitHub issues (labels, milestones, cases, done-when)
                                              │
                         /ship-task next ◄────┘  (Claude Code skill)
                               │
   branch task/1.3-engine ─► test-designer subagent writes failing tests (one per case ID)
                               ─► implement until green ─► make check / test-int / cases
                               ─► done-when check ─► reviewer subagent (APPROVE?)
                               ─► gh pr create ─► CI: lint · unit · integration · cases
                               ─► Claude PR review comments ─► auto-merge (squash)
                                  └─ risk:high → stops, you read and merge
```

## What's in the kit

| Path | What it does |
| --- | --- |
| `CLAUDE.md` | Project rules Claude Code reads every session (pure core, tests first, case markers, commit style) |
| `docs/spec.md` | The implementation spec, exported from the design doc |
| `.claude/skills/ship-task/SKILL.md` | `/ship-task <issue or next>`: the whole pipeline for one task |
| `.claude/agents/test-designer.md` | Subagent that writes the failing tests from the case IDs |
| `.claude/agents/reviewer.md` | Read-only subagent that reviews the branch against spec and cases |
| `.claude/settings.json` | Permission allow/deny lists and three hooks |
| `.claude/hooks/guard_bash.py` | Blocks force-push, pushing to main, merging without `--auto`, reading `.env` |
| `.claude/hooks/format_py.py` | Runs `ruff format` + `ruff check --fix` on every Python file Claude edits |
| `.claude/hooks/stop_tests.py` | Before Claude stops, runs unit tests; if red, sends failures back so it keeps fixing |
| `tasks/tasks.yaml` | All 22 build tasks: spec sections, done-when, dependencies, case IDs, risk |
| `tests/cases.yaml` | ~100 named test cases (given / when / then), e.g. `ENG-R6-REJECT-WEAK-LATER-CLAIM` |
| `scripts/create_issues.py` | Creates labels, day milestones and one issue per task |
| `scripts/next_task.py` | Prints the next open issue whose dependencies are closed |
| `scripts/check_cases.py` | Fails if a task's case has no test, or a test uses an unknown case ID |
| `scripts/setup_repo.sh` | Squash-only, auto-merge, branch protection requiring lint/unit/integration/cases |
| `scripts/autopilot.sh` | Loops `/ship-task` headless over ready issues |
| `.github/workflows/ci.yml` | lint · unit · integration (Neo4j service) · cases (+ PR title and `Task:` line) |
| `.github/workflows/claude-review.yml` | Claude reviews each PR with inline comments |
| `.github/workflows/claude.yml` | `@claude` in any issue/PR comment |
| `.github/pull_request_template.md`, `ISSUE_TEMPLATE/task.yml` | PR and issue shapes |
| `Makefile` | `make check`, `make test-int`, `make cases TASK=1.3` |

## Setup (about 15 minutes, once)

1. **Copy the kit into your repo root** and commit it on a branch:
   `git switch -c chore/automation && git add -A && git commit -m "chore(infra): automation kit"`.
   Open a PR with body `Task: none`, merge it. (Branch protection isn't on yet, so this one goes in freely.)
2. **Tools:** `gh auth login`, `pip install pyyaml`, `ruff` installed (`pip install ruff`), Docker running.
3. **Repo rules:** `bash scripts/setup_repo.sh`
4. **Issues:** `python scripts/create_issues.py --dry-run`, check the output, then
   `python scripts/create_issues.py`. Commit `tasks/issue_map.json`.
5. **Claude on GitHub:** in Claude Code run `/install-github-app` (installs the Claude GitHub App
   and the secret), or manually: install https://github.com/apps/claude, run `claude setup-token`,
   and save the token as repo secret `CLAUDE_CODE_OAUTH_TOKEN`. PR reviews then use your Claude plan's usage.
6. **Main design doc (optional):** in the doc, open the main tab → Export → Markdown, save as
   `docs/design.md`. The spec already holds everything the build needs.

## Daily use

```bash
claude                       # interactive, recommended for risk:high tasks
> /ship-task next            # or /ship-task 12

bash scripts/autopilot.sh    # headless loop; asks before each task, stops at risk:high
```

When a `risk:high` PR is waiting: read the diff and the Explain-back, then
`gh pr merge <n> --squash --delete-branch` yourself (the guard hook stops Claude merging
without `--auto`, and `--auto` is skipped for these on purpose).

## Named test cases

Each case has an ID `AREA-WHAT` and a given / when / then in `tests/cases.yaml`. Tests link to it:

```python
@pytest.mark.case("ENG-R6-REJECT-WEAK-LATER-CLAIM")
def test_weaker_later_claim_is_rejected_not_superseded():
    ...
```

CI's `cases` job reads `Task: 1.3` from the PR body and fails if any case of 1.3 lacks a test.
`python scripts/check_cases.py` with no arguments prints overall coverage: a quick progress meter.
When Claude finds a new edge case, it adds a new ID in the same PR, so the catalog grows with the code.

## Why it's set up this way

- **Tests before code, from named cases:** the case catalog is written from the spec, not from the
  code, so the tests check what *should* happen. Writing them first stops the AI from writing tests
  that merely confirm whatever it built.
- **Three independent checks:** the hooks (every edit and every stop), the reviewer subagent (before
  the PR), and CI plus Claude PR review (after). Each catches different things.
- **Hooks are deterministic guardrails;** prompts are suggestions. "Never push to main" lives in a
  hook, so it holds even if the model forgets.
- **You still read the risky PRs.** The rules say you must be able to explain every part. The
  Explain-back section in each PR is your study guide for the judge Q&A.
