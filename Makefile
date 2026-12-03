# Quality gates used by Claude Code (/ship-task), the Stop hook and CI.
# Task 1.1 creates backend/pyproject.toml; these targets assume pytest, ruff and mypy are installed there.

# Prefer the project venv locally; CI has no .venv and uses python3.
PY ?= $(if $(wildcard $(CURDIR)/.venv/bin/python),$(CURDIR)/.venv/bin/python,python3)
TASK ?=

.PHONY: check lint type test-unit test-int test-net cases dev-reset

check: lint type test-unit

lint:
	cd backend && ruff check . && ruff format --check .

type:
	cd backend && mypy app

test-unit:
	cd backend && $(PY) -m pytest -q --strict-markers -m "not integration and not network and not realmodel"

test-int:
	# Fakes by default, like CI: otherwise an app without a fake embedder loads the real local
	# model (~9 s). Override with `make test-int USE_FAKES=0`; real-model checks: make test-model.
	cd backend && USE_FAKES=$(or $(USE_FAKES),1) $(PY) -m pytest -q --strict-markers -m integration

test-model:
	# Loads the real local embedding model once (offline once cached).
	cd backend && HF_HUB_OFFLINE=1 $(PY) -m pytest -q --strict-markers -m realmodel

test-net:
	# Real Gemini calls (they cost a little): needs GEMINI_API_KEY in the environment or .env.
	cd backend && RUN_NETWORK_TESTS=1 $(PY) -m pytest -q --strict-markers -m network

cases:
	$(PY) scripts/check_cases.py $(if $(TASK),--task $(TASK),)

# Wipes ONLY this project's local dev Neo4j volume (docker compose down -v), starts it again and
# replays the seed. Integration tests share this database, so they wipe it too.
dev-reset:
	docker compose down -v
	docker compose up -d --wait neo4j
	$(PY) scripts/dev_seed.py
