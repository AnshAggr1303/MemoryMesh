"""Task 3.3: entity resolution by alias, then vector, else create (spec 2B, 2C). Real Neo4j."""

import math
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from flow import Flow, new_script, rows

from app.llm.client import LLMError
from app.main import create_app
from app.write.resolve import normalise_name
from factories import claim, utc

Run = Callable[[Callable[[Any], Awaitable[Any]]], Any]

DIM = 768


def unit(cos_to_base: float, axis: int = 1) -> list[float]:
    """A unit vector whose cosine with BASE (axis 0) is exactly `cos_to_base`."""
    v = [0.0] * DIM
    v[0] = cos_to_base
    v[axis] = math.sqrt(1 - cos_to_base**2)
    return v


BASE = unit(1.0)


class FakeEmbedder:
    """Deterministic: each known name maps to a vector with an exact cosine. Counts calls."""

    def __init__(self, vectors: dict[str, list[float]], exc: Exception | None = None) -> None:
        self.vectors = {normalise_name(k): v for k, v in vectors.items()}
        self.exc = exc
        self.calls: list[str] = []

    async def __call__(self, text: str) -> list[float]:
        self.calls.append(text)
        if self.exc is not None:
            raise self.exc
        return self.vectors[normalise_name(text)]


async def _resolve(driver: Any, name: str, embed: Any) -> Any:
    from app.write.resolve import resolve_entity

    async with driver.session() as s:
        return await s.execute_write(resolve_entity, name, embed)


async def _seed_entity(
    driver: Any, *, aliases: list[str] | None = None, embedding: list[float] | None = None
) -> None:
    props = {
        "id": "e1",
        "name": "payments-api",
        "name_norm": "payments-api",
        "aliases": aliases or [],
        "aliases_text": " ".join(aliases or []),
    }
    if embedding is not None:
        props["embedding"] = embedding
    async with driver.session() as s:
        await (await s.run("CREATE (e:Entity) SET e = $p", p=props)).consume()


async def _entities(driver: Any) -> list[dict[str, Any]]:
    return await rows(driver, "MATCH (e:Entity) RETURN e {.*, embedding: null} AS e ORDER BY e.id")


@pytest.mark.integration
@pytest.mark.case("RES-ALIAS-MATCH")
def test_known_alias_resolves_to_its_entity_matched_by_alias(
    clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> Any:
        await _seed_entity(driver, aliases=["payments-svc"])
        return await _resolve(driver, "payments-svc", None)

    res = run_db(go)
    assert (res.entity_id, res.matched_by) == ("e1", "alias")


@pytest.mark.integration
@pytest.mark.case("RES-VECTOR-MATCH")
def test_similar_name_resolves_by_vector_and_is_added_as_alias(
    clean_graph: None, run_db: Run
) -> None:
    embed = FakeEmbedder({"payments service": unit(0.9)})

    async def go(driver: Any) -> tuple[Any, list[dict[str, Any]]]:
        await _seed_entity(driver, embedding=BASE)
        return await _resolve(driver, "payments service", embed), await _entities(driver)

    res, ents = run_db(go)
    assert (res.entity_id, res.matched_by) == ("e1", "vector")
    assert len(ents) == 1, "a vector match must not create a second entity"
    assert "payments-service" in ents[0]["e"]["aliases"], "the matched name is stored as an alias"
    assert "payments-service" in ents[0]["e"]["aliases_text"], "aliases_text feeds the text index"


@pytest.mark.integration
@pytest.mark.case("RES-CREATE-NEW")
def test_unrelated_name_creates_a_new_entity(clean_graph: None, run_db: Run) -> None:
    embed = FakeEmbedder({"billing-worker": unit(0.0, axis=2)})

    async def go(driver: Any) -> tuple[Any, list[dict[str, Any]]]:
        await _seed_entity(driver, embedding=BASE)
        return await _resolve(driver, "billing-worker", embed), await _entities(driver)

    res, ents = run_db(go)
    assert res.matched_by == "new"
    assert res.entity_id != "e1"
    created = [e["e"] for e in ents if e["e"]["id"] == res.entity_id]
    assert len(ents) == 2 and len(created) == 1, "exactly one new entity is created"
    assert created[0]["name"] == "billing-worker"
    assert created[0]["name_norm"] == "billing-worker"


@pytest.mark.integration
@pytest.mark.case("RES-VECTOR-THRESHOLD-BOUNDARY")
@pytest.mark.parametrize(("cos", "matched_by"), [(0.85, "vector"), (0.84, "new")])
def test_cosine_at_0_85_matches_and_0_84_creates(
    clean_graph: None, run_db: Run, cos: float, matched_by: str
) -> None:
    embed = FakeEmbedder({"payments service": unit(cos)})

    async def go(driver: Any) -> Any:
        await _seed_entity(driver, embedding=BASE)
        return await _resolve(driver, "payments service", embed)

    res = run_db(go)
    assert res.matched_by == matched_by, f"cosine {cos} vs ENTITY_MATCH 0.85 (>= matches)"
    assert (res.entity_id == "e1") == (matched_by == "vector")


@pytest.mark.integration
@pytest.mark.case("RES-ALIAS-BEFORE-VECTOR")
@pytest.mark.parametrize("name", ["payments-svc", "payments-api", "Payments-API"])
def test_alias_or_name_hit_never_calls_the_embedder(
    clean_graph: None, run_db: Run, name: str
) -> None:
    embed = FakeEmbedder({})

    async def go(driver: Any) -> Any:
        await _seed_entity(driver, aliases=["payments-svc"], embedding=BASE)
        return await _resolve(driver, name, embed)

    res = run_db(go)
    assert (res.entity_id, res.matched_by) == ("e1", "alias")
    assert embed.calls == [], "an exact name or alias hit must not cost an embedding call"


@pytest.mark.integration
@pytest.mark.case("RES-NO-EMBEDDER-ALIAS-OR-CREATE")
def test_without_embedder_alias_matches_and_unknown_name_creates(
    clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> tuple[Any, Any, list[dict[str, Any]]]:
        await _seed_entity(driver, aliases=["payments-svc"])
        known = await _resolve(driver, "payments-svc", None)
        unknown = await _resolve(driver, "billing-worker", None)
        return known, unknown, await _entities(driver)

    known, unknown, ents = run_db(go)
    assert (known.entity_id, known.matched_by) == ("e1", "alias")
    assert unknown.matched_by == "new" and unknown.entity_id != "e1"
    assert len(ents) == 2


@pytest.mark.integration
@pytest.mark.case("RES-NEW-ENTITY-STORES-EMBEDDING")
def test_created_entity_keeps_its_name_embedding_so_a_similar_name_matches_it(
    clean_graph: None, run_db: Run
) -> None:
    embed = FakeEmbedder({"payments-api": BASE, "payments service": unit(0.9)})

    async def go(driver: Any) -> tuple[Any, Any]:
        first = await _resolve(driver, "payments-api", embed)
        return first, await _resolve(driver, "payments service", embed)

    first, second = run_db(go)
    assert first.matched_by == "new"
    assert (second.entity_id, second.matched_by) == (first.entity_id, "vector")


@pytest.mark.integration
@pytest.mark.case("RES-NEW-ENTITY-STORES-EMBEDDING")
def test_created_entity_node_has_the_embedding_of_its_name(clean_graph: None, run_db: Run) -> None:
    embed = FakeEmbedder({"payments-api": unit(0.6)})

    async def go(driver: Any) -> list[dict[str, Any]]:
        await _resolve(driver, "payments-api", embed)
        return await rows(driver, "MATCH (e:Entity) RETURN e.embedding AS v")

    got = run_db(go)
    assert got[0]["v"] == pytest.approx(unit(0.6), abs=1e-6), "e.embedding = embed(name)"


@pytest.mark.integration
@pytest.mark.case("RES-EMBED-FAILURE-PROPAGATES")
def test_embedder_llm_error_is_raised_and_creates_no_entity(clean_graph: None, run_db: Run) -> None:
    embed = FakeEmbedder({}, exc=LLMError("embedding quota"))

    async def go(driver: Any) -> tuple[bool, list[dict[str, Any]]]:
        await _seed_entity(driver, embedding=BASE)
        raised = False
        try:
            await _resolve(driver, "payments service", embed)
        except LLMError:
            raised = True
        return raised, await _entities(driver)

    raised, ents = run_db(go)
    assert raised, "an embedding failure must propagate, not fall back to creating"
    assert [e["e"]["id"] for e in ents] == ["e1"], "no duplicate entity may be created"


@pytest.mark.integration
@pytest.mark.case("RES-VECTOR-MATCH")
def test_two_episodes_naming_the_same_service_differently_end_with_one_entity(
    clean_graph: None, run_db: Run
) -> None:
    embed = FakeEmbedder({"payments-api": BASE, "payments service": unit(0.9)})
    ext, script = new_script()
    with TestClient(create_app(extractor=ext, embed=embed)) as c:
        flow = Flow(c, script)
        flow.add("runbook", utc(2026, 1, 5), [claim("3.10", subject="payments-api")])
        flow.add(
            "runbook",
            utc(2026, 1, 6),
            [claim("15", subject="payments service", predicate="runs_postgres")],
        )

    async def go(driver: Any) -> list[dict[str, Any]]:
        return await _entities(driver)

    ents = [e["e"] for e in run_db(go)]
    assert len(ents) == 1, "the worker must resolve 'payments service' to payments-api by vector"
    assert "payments-service" in ents[0]["aliases"]


@pytest.mark.integration
@pytest.mark.case("ENT-VERSION-TOKENS-NO-MERGE")
def test_versioned_name_at_high_cosine_creates_a_new_entity(clean_graph: None, run_db: Run) -> None:
    embed = FakeEmbedder({"payments-api-v2": unit(0.95)})

    async def go(driver: Any) -> tuple[Any, list[dict[str, Any]]]:
        await _seed_entity(driver, embedding=BASE)
        return await _resolve(driver, "payments-api-v2", embed), await _entities(driver)

    res, ents = run_db(go)
    assert res.matched_by == "new" and res.entity_id != "e1"
    assert len(ents) == 2


@pytest.mark.integration
@pytest.mark.case("ENT-VERSION-TOKENS-NO-MERGE")
def test_explicit_alias_overrides_the_version_rule(clean_graph: None, run_db: Run) -> None:
    async def go(driver: Any) -> Any:
        await _seed_entity(driver, aliases=["payments-api-v2"])
        return await _resolve(driver, "payments-api-v2", None)

    res = run_db(go)
    assert (res.entity_id, res.matched_by) == ("e1", "alias")
