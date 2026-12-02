# MemoryMesh — instructions for Claude Code

MemoryMesh is a conflict-aware, bitemporal memory for AI agents (SNH'26, PS AI-03).
Solo build, 1–6 Dec 2026. Submission 6 Dec.

## Source of truth

- `docs/spec.md` is the implementation spec. Every task names the sections it uses
  (e.g. "1.1, 2B, 2D"). Read those sections before writing code. Do not redesign;
  if the spec is wrong or ambiguous, stop and say so in the PR description.
- `tasks/tasks.yaml` lists every task, its done-when check and its test cases.
- `tests/cases.yaml` is the catalog of named test cases (IDs like `ENG-R6-REJECT-WEAK-LATER-CLAIM`).

UI tasks follow `docs/ui`; MCP, scoping and auth follow `docs/PLAN.md`.

## Golden rules

1. **The LLM never makes a decision.** `engine.py`, `timeline.py`, `confidence.py`,
   `timeparse.py`, `rank.py` and the rule part of `values.py` are pure: no I/O,
   no network, no DB, no LLM. They take data in and return data out.
2. **Every test carries a case marker**: `@pytest.mark.case("ENG-R6-REJECT-WEAK-LATER-CLAIM")`.
   Every case listed for the task must have a test. New edge cases you discover get
   a new ID added to `tests/cases.yaml` in the same PR.
3. **Tests first.** Write the failing tests for the task's cases, run them, see them fail
   for the right reason, then implement.
4. **Never weaken a test to make it pass.** If a test is wrong, explain why in the PR.
5. **Thresholds live in `backend/app/config.py`** (REJECT_GAP, RESOLVE_GAP, ...). No magic numbers.
6. **Small, readable comments**: one line explaining *why*, not *what*.
7. **No secrets in code or commits.** Keys come from `.env` (see `.env.example`).
8. **One task = one branch = one PR.** Branch `task/<id>-<slug>`, e.g. `task/1.3-engine`.
9. **Conventional commits and PR titles**: `type(scope): summary`
   with type in feat, fix, test, refactor, docs, chore, ci and scope in
   engine, timeline, graph, worker, llm, extract, read, eval, ui, infra, golden.
10. **Never push to `main`, never force-push, never merge without green CI.**

## Commands

```bash
make check            # ruff + mypy + unit tests (fast, no DB)
make test-int         # integration + golden tests (needs Neo4j: docker compose up -d neo4j)
make cases TASK=1.3   # every case of task 1.3 has a test
python scripts/next_task.py     # number of the next ready issue
```

Packaging: `backend/pyproject.toml` (created in task 1.1) defines the package `app` and an
optional `dev` extra with pytest, pytest-asyncio, ruff, mypy and pyyaml. CI runs
`pip install -e "./backend[dev]"`, so keep that working.

pytest markers (registered in `backend/tests/conftest.py`):
- `case(id)`: links a test to a case in `tests/cases.yaml`
- `integration`: needs Neo4j; excluded from `make check`

## Workflow

Run `/ship-task <issue-number>` or `/ship-task next`. The skill handles the
branch, tests, implementation, checks, review, PR, CI and merge.
Tasks labelled `risk:high` stop before merge so the human reads the PR.

## Definition of done (every PR)

- All cases of the task have tests, and they pass.
- `make check` passes; `make test-int` passes if the task touches the DB.
- The task's done-when check was run, and its output is pasted in the PR.
- The PR has an **Explain-back** section: 3–6 bullets on what changed and *why*,
  written so the author can defend it to a judge.

# Compact instructions

When compacting, keep: the current task id, issue and PR numbers, the branch, failing test
names with the last error, decisions made in this task, and what is left of done-when.
Drop: full logs, contents of committed files, finished tasks.
