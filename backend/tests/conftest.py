"""Shared pytest setup. Task 1.1 extends this with fixtures (Neo4j session, fakes)."""

import asyncio
import os
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import pytest
from authkeys import TEST_API_KEY
from dbguard import require_wipeable_db


def pytest_configure(config: pytest.Config) -> None:
    # Registered so --strict-markers accepts them.
    _send_test_key_by_default()
    # Tests with a counting transport make many generate calls; the limiter would sleep for real.
    os.environ["LLM_MAX_RPM"] = "0"
    config.addinivalue_line("markers", "case(id): links a test to a named case in tests/cases.yaml")
    config.addinivalue_line(
        "markers", "realmodel: loads the real local embedding model (make test-model)"
    )
    config.addinivalue_line("markers", "integration: needs a running Neo4j (make test-int)")
    config.addinivalue_line(
        "markers", "network: calls the real Gemini API; needs GEMINI_API_KEY (make test-net)"
    )


# Every API test runs with one key mapped to the default workspace; TestClient sends it unless a
# test removes it (`client.headers.pop("X-API-Key")`) to check what an anonymous caller gets.


def _send_test_key_by_default() -> None:
    """Set at configure time, not per test: session-scoped fixtures (the golden replays) build
    clients too. Auth tests override the env with monkeypatch and the header per request."""
    from fastapi.testclient import TestClient

    os.environ["MEMORYMESH_API_KEYS"] = f"{TEST_API_KEY}:default"
    original = TestClient.__init__

    def init(self: Any, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        self.headers.setdefault("X-API-Key", TEST_API_KEY)

    TestClient.__init__ = init  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
def _fresh_settings() -> Any:
    from app.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---- Neo4j fixtures (integration tests only; sync wrappers over asyncio.run) ----
T = TypeVar("T")


@pytest.fixture(scope="session")
def neo4j_conn() -> dict[str, str]:
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    require_wipeable_db(uri)  # these fixtures wipe the graph: never aim them at a real database
    return {
        "uri": uri,
        "user": os.environ.get("NEO4J_USER", "neo4j"),
        "password": os.environ.get("NEO4J_PASSWORD", "testpassword"),
    }


@pytest.fixture
def run_db(neo4j_conn: dict[str, str]) -> Callable[[Callable[[Any], Awaitable[T]]], T]:
    """Run `async def fn(driver)` on a fresh driver and loop; returns fn's result."""
    from neo4j import AsyncGraphDatabase

    def _run(fn: Callable[[Any], Awaitable[T]]) -> T:
        async def _main() -> T:
            driver = AsyncGraphDatabase.driver(
                neo4j_conn["uri"], auth=(neo4j_conn["user"], neo4j_conn["password"])
            )
            try:
                return await fn(driver)
            finally:
                await driver.close()

        return asyncio.run(_main())

    return _run


@pytest.fixture
def empty_schema(run_db: Callable[[Callable[[Any], Awaitable[Any]]], Any]) -> None:
    """Drop every constraint and index so schema.cypher starts from an empty schema."""

    async def _drop(driver: Any) -> None:
        async with driver.session() as s:
            res = await s.run("SHOW CONSTRAINTS YIELD name")
            for r in [r async for r in res]:
                await s.run(f"DROP CONSTRAINT `{r['name']}` IF EXISTS")
            res = await s.run("SHOW INDEXES YIELD name, type WHERE type <> 'LOOKUP'")
            for r in [r async for r in res]:
                await s.run(f"DROP INDEX `{r['name']}` IF EXISTS")

    run_db(_drop)


# ---- graph seeding helpers for apply/read integration tests ----
@pytest.fixture
def clean_graph(run_db: Callable[[Callable[[Any], Awaitable[Any]]], Any]) -> None:
    """Empty the test DB, then make sure the schema constraints exist."""
    from app.graph.db import apply_schema

    async def _clean(driver: Any) -> None:
        async with driver.session() as s:
            await (await s.run("MATCH (n) DETACH DELETE n")).consume()
        await apply_schema(driver)

    run_db(_clean)


@pytest.fixture
def seed_base(
    run_db: Callable[[Callable[[Any], Awaitable[Any]]], Any], clean_graph: None
) -> Callable[..., None]:
    """Create the Entity e1 and Episode(s) that apply() expects to exist, plus optional facts."""
    from factories import episode, node_props

    def _seed(episodes: list[Any] | None = None, facts: list[Any] | None = None) -> None:
        async def _go(driver: Any) -> None:
            async with driver.session() as s:
                await (
                    await s.run(
                        "CREATE (:Entity {id:'e1', name:'payments-api', "
                        "name_norm:'payments-api', aliases:[]})"
                    )
                ).consume()
                for ep in episodes or [episode()]:
                    props = node_props(ep)
                    props["status"] = "done"
                    await (await s.run("CREATE (ep:Episode) SET ep = $p", p=props)).consume()
                for f in facts or []:
                    await (
                        await s.run(
                            "MATCH (e:Entity {id:$eid}) CREATE (f:Fact) SET f = $p "
                            "CREATE (f)-[:ABOUT]->(e)",
                            eid=f.entity_id,
                            p=node_props(f),
                        )
                    ).consume()

        run_db(_go)

    return _seed
