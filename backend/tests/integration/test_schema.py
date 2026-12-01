"""Task 1.1: schema.cypher (spec 2C) creates the vector indexes and is idempotent."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.graph.db import apply_schema, count_vector_indexes
from app.main import create_app

VECTOR_NAMES = {"fact_vec", "episode_vec", "entity_vec"}


async def _snapshot(driver: Any) -> tuple[list[str], list[str]]:
    async with driver.session() as s:
        cons = [r["name"] async for r in await s.run("SHOW CONSTRAINTS YIELD name")]
        idx = [r["name"] async for r in await s.run("SHOW INDEXES YIELD name")]
    return sorted(cons), sorted(idx)


async def _vector_indexes(driver: Any) -> dict[str, dict[str, Any]]:
    async with driver.session() as s:
        res = await s.run(
            "SHOW INDEXES YIELD name, type, options WHERE type = 'VECTOR' "
            "RETURN name, options"
        )
        return {r["name"]: r["options"] async for r in res}


@pytest.mark.integration
@pytest.mark.case("DB-SCHEMA-VECTOR-INDEXES")
def test_schema_creates_three_768_dim_cosine_vector_indexes(
    run_db: Callable[..., Any], empty_schema: None
) -> None:
    run_db(apply_schema)
    found = run_db(_vector_indexes)
    assert VECTOR_NAMES <= set(found), "fact_vec, episode_vec, entity_vec must all exist"
    for name in VECTOR_NAMES:
        cfg = found[name]["indexConfig"]
        assert cfg["vector.dimensions"] == 768, f"{name} must be 768 dimensions"
        assert str(cfg["vector.similarity_function"]).lower() == "cosine", (
            f"{name} must use cosine similarity"
        )
    assert run_db(count_vector_indexes) == 3, "count_vector_indexes must report 3"


@pytest.mark.integration
@pytest.mark.case("DB-SCHEMA-IDEMPOTENT")
def test_applying_schema_twice_leaves_same_constraints_and_indexes(
    run_db: Callable[..., Any],
) -> None:
    run_db(apply_schema)
    before = run_db(_snapshot)
    run_db(apply_schema)  # must not raise
    after = run_db(_snapshot)
    assert before == after, "re-applying schema must not add or change constraints/indexes"


@pytest.mark.integration
@pytest.mark.case("DB-SCHEMA-IDEMPOTENT")
def test_restarting_app_on_applied_schema_does_not_error_or_change_schema(
    run_db: Callable[..., Any],
) -> None:
    with TestClient(create_app()):
        before = run_db(_snapshot)
    with TestClient(create_app()):  # second start: lifespan re-applies schema
        after = run_db(_snapshot)
    assert before == after, "second app start must leave constraints/indexes unchanged"
