"""Golden replay of seed E1-E11 against a real Neo4j (spec 3.1). Fakes only: no LLM, no network."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from neo4j import AsyncGraphDatabase

from app.clock import FixedClock
from app.config import get_settings
from app.graph.convert import to_native
from app.graph.db import apply_schema
from app.main import create_app
from seed_files import load_expected, load_timeline

KEY_PREFIX = "payments-api/"


@dataclass
class Replay:
    decisions: dict[str, list[tuple[str, str]]]  # seed id -> [(type, rule_id)]
    facts: list[dict[str, Any]]  # fact props + entity name, datetimes native
    edges: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]]  # rel -> [(from, to)] fact props
    decision_count: int
    from_episode_counts: list[int]  # one entry per Decision node
    all_runs_python_prod_ids: list[str]


def _db[T](conn: dict[str, str], fn: Callable[[Any], Awaitable[T]]) -> T:
    async def _main() -> T:
        driver = AsyncGraphDatabase.driver(conn["uri"], auth=(conn["user"], conn["password"]))
        try:
            return await fn(driver)
        finally:
            await driver.close()

    return asyncio.run(_main())


async def _rows(driver: Any, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as s:
        res = await s.run(cypher, **params)
        return [to_native(r.data()) async for r in res]


def _wipe(conn: dict[str, str]) -> None:
    async def _go(driver: Any) -> None:
        async with driver.session() as s:
            await (await s.run("MATCH (n) DETACH DELETE n")).consume()
        await apply_schema(driver)

    _db(conn, _go)


def replay_seed(conn: dict[str, str]) -> Replay:
    """Wipe the DB, replay E1-E11 on a simulated clock, and read the graph back."""
    _wipe(conn)
    episodes = load_timeline()
    clock = FixedClock(episodes[0].occurred_at)
    decisions: dict[str, list[tuple[str, str]]] = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("USE_FAKES", "1")
        get_settings.cache_clear()
        try:
            with TestClient(create_app(clock=clock)) as c:
                for ep in episodes:
                    clock.t = ep.occurred_at  # ingested_at == recorded_at == occurred_at
                    r = c.post(
                        "/memory/add?wait=true",
                        json={
                            "text": ep.text,
                            "source_name": ep.source_name,
                            "source_type": ep.source_type,
                            "occurred_at": ep.occurred_at.isoformat(),
                        },
                    )
                    assert r.status_code == 200, r.text
                    body = r.json()
                    assert body["status"] == "done", f"{ep.id}: {body}"
                    decisions[ep.id] = [(d["type"], d["rule_id"]) for d in body["decisions"]]
        finally:
            get_settings.cache_clear()

    async def _read(driver: Any) -> Replay:
        facts = await _rows(
            driver,
            "MATCH (f:Fact)-[:ABOUT]->(e:Entity) RETURN f {.*, embedding: null} AS f, "
            "e.name AS entity",
        )
        flat = [{**r["f"], "entity": r["entity"]} for r in facts]
        edges: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        for rel in ("SUPERSEDES", "REFINES", "REJECTED_BY", "SPLIT_FROM", "DEPENDS_ON"):
            got = await _rows(
                driver,
                f"MATCH (a:Fact)-[:{rel}]->(b:Fact) "
                "RETURN a {.id, .value_norm, .valid_from, .predicate, .context} AS a, "
                "b {.id, .value_norm, .valid_from, .predicate, .context} AS b",
            )
            edges[rel] = [(r["a"], r["b"]) for r in got]
        dec = await _rows(
            driver,
            "MATCH (d:Decision) RETURN count { (d)-[:FROM_EPISODE]->(:Episode) } AS n",
        )
        return Replay(
            decisions=decisions,
            facts=flat,
            edges=edges,
            decision_count=len(dec),
            from_episode_counts=[r["n"] for r in dec],
            all_runs_python_prod_ids=[
                f["id"]
                for f in flat
                if f["entity"] == "payments-api"
                and f["predicate"] == "runs_python"
                and f["context"] == "prod"
            ],
        )

    return _db(conn, _read)


def _snapshot(r: Replay) -> list[tuple[Any, ...]]:
    return sorted(
        (
            f["predicate"],
            f["context"],
            f["value_norm"],
            f["valid_from"],
            f.get("valid_to"),
            f["status"],
            round(f["confidence"], 6),
            bool(f.get("needs_review", False)),
        )
        for f in r.facts
    )


def _find(
    facts: list[dict[str, Any]], key: str, context: str, value: str, valid_from: datetime
) -> dict[str, Any]:
    entity, predicate = key.split("/")
    hits = [
        f
        for f in facts
        if f["entity"] == entity
        and f["predicate"] == predicate
        and f["context"] == context
        and f["value_norm"] == value
        and f["valid_from"] == valid_from
    ]
    assert len(hits) == 1, f"expected exactly one fact {key}/{context}={value}@{valid_from}: {hits}"
    return hits[0]


@pytest.fixture(scope="module")
def replayed(neo4j_conn: dict[str, str]) -> Iterator[Replay]:
    yield replay_seed(neo4j_conn)


@pytest.mark.integration
@pytest.mark.case("GOLD-DECISIONS")
def test_replay_decisions_match_expected_rules_per_seed_episode(replayed: Replay) -> None:
    expected = load_expected()["decisions"]
    want = {k: list(zip(v["types"], v["rules"], strict=True)) for k, v in expected.items()}
    assert replayed.decisions == want, "decision type/rule per seed episode differs from spec 3.1"


@pytest.mark.integration
@pytest.mark.case("GOLD-DECISIONS")
def test_e11_duplicate_r3_comes_before_resolve_r13(replayed: Replay) -> None:
    assert replayed.decisions["E11"] == [("DUPLICATE", "R3"), ("RESOLVE", "R13")]


@pytest.mark.integration
@pytest.mark.case("GOLD-DECISIONS")
def test_every_decision_has_exactly_one_from_episode_edge(replayed: Replay) -> None:
    assert replayed.decision_count == 12, "seed replay must write exactly 12 Decision nodes"
    assert replayed.from_episode_counts == [1] * 12, "every Decision has exactly one FROM_EPISODE"


@pytest.mark.integration
@pytest.mark.case("GOLD-FINAL-FACTS")
def test_final_facts_match_spec_table(replayed: Replay) -> None:
    expected = load_expected()["final_facts"]
    assert len(replayed.facts) == 10 == len(expected), "final graph must hold exactly 10 facts"
    for row in expected:
        f = _find(replayed.facts, row["key"], row["context"], row["value"], row["valid_from"])
        label = f"{row['key']}/{row['context']}={row['value']}@{row['valid_from']:%Y-%m-%d}"
        assert f.get("valid_to") == row["valid_to"], f"{label}: valid_to"
        assert f["status"] == row["status"], f"{label}: status"
        assert f["confidence"] == pytest.approx(row["confidence"], abs=0.005), (
            f"{label}: confidence"
        )
        assert bool(f.get("needs_review", False)) == row.get("needs_review", False), (
            f"{label}: needs_review"
        )


@pytest.mark.integration
@pytest.mark.case("GOLD-FINAL-FACTS")
@pytest.mark.parametrize(
    ("value", "valid_from", "recorded_at"),
    [
        ("3.10", datetime(2026, 3, 10, tzinfo=UTC), datetime(2026, 3, 10, tzinfo=UTC)),
        ("3.12.4", datetime(2026, 3, 2, tzinfo=UTC), datetime(2026, 3, 12, tzinfo=UTC)),
    ],
)
def test_recorded_at_follows_the_simulated_clock(
    replayed: Replay, value: str, valid_from: datetime, recorded_at: datetime
) -> None:
    f = _find(replayed.facts, "payments-api/runs_python", "prod", value, valid_from)
    assert f["recorded_at"] == recorded_at, "replay must set recorded_at = occurred_at (spec 1.8)"


def _ref(f: dict[str, Any]) -> tuple[str, datetime]:
    return f["value_norm"], f["valid_from"]


def _expected_ref(r: dict[str, Any]) -> tuple[str, datetime]:
    return r["value"], r["valid_from"]


@pytest.mark.integration
@pytest.mark.case("GOLD-EDGES")
def test_supersedes_chain_is_3_10_then_3_11_then_3_10_split_then_3_12_4(replayed: Replay) -> None:
    chain = [_expected_ref(r) for r in load_expected()["edges"]["supersedes_chain"]]
    got = [
        (_ref(a), _ref(b))
        for a, b in replayed.edges["SUPERSEDES"]
        if a["predicate"] == "runs_python" and a["context"] == "prod"
    ]
    assert len(got) == 3, "runs_python/prod must have exactly 3 SUPERSEDES edges"
    # newer SUPERSEDES older
    assert sorted(got) == sorted(zip(chain[1:], chain[:-1], strict=True)), "SUPERSEDES chain"


@pytest.mark.integration
@pytest.mark.case("GOLD-EDGES")
@pytest.mark.parametrize(
    ("rel", "key"),
    [
        ("REFINES", "refines"),
        ("REJECTED_BY", "rejected_by"),
        ("SPLIT_FROM", "split_from"),
        ("DEPENDS_ON", "depends_on"),
    ],
)
def test_single_typed_edge_matches_spec(replayed: Replay, rel: str, key: str) -> None:
    want = [
        (_expected_ref(e["from"]), _expected_ref(e["to"])) for e in load_expected()["edges"][key]
    ]
    got = [(_ref(a), _ref(b)) for a, b in replayed.edges[rel]]
    assert len(want) == 1
    assert got == want, f"exactly one {rel} edge as in spec 3.1"


@pytest.mark.integration
@pytest.mark.case("GOLD-ASOF-BOUNDARIES")
@pytest.mark.parametrize(
    ("as_of", "value"),
    [
        (datetime(2026, 1, 5, tzinfo=UTC), "3.10"),  # valid_from is inclusive
        (datetime(2026, 2, 14, tzinfo=UTC), "3.10"),
        (datetime(2026, 2, 15, tzinfo=UTC), "3.11"),
        (datetime(2026, 2, 19, tzinfo=UTC), "3.11"),
        (datetime(2026, 2, 20, tzinfo=UTC), "3.10"),
        (datetime(2026, 3, 1, tzinfo=UTC), "3.10"),
        (datetime(2026, 3, 2, tzinfo=UTC), "3.12.4"),
        (datetime(2026, 3, 11, tzinfo=UTC), "3.12.4"),  # rejected intern 3.10 must not show
    ],
)
def test_as_of_filter_returns_one_fact_valid_to_exclusive(
    replayed: Replay, neo4j_conn: dict[str, str], as_of: datetime, value: str
) -> None:
    from app.graph.queries import AS_OF_FILTER  # red until task 2.4 adds it

    async def _go(driver: Any) -> list[dict[str, Any]]:
        return await _rows(
            driver,
            AS_OF_FILTER,
            ids=await _runs_python_prod_ids(driver),
            statuses=["current", "historical", "disputed"],
            as_of=as_of,
            context=None,
            known_at=None,
            workspace_id="default",  # the query is workspace-scoped (task 7.4)
            read_scope="user",
            user_id=None,
            session_id=None,
        )

    got = _db(neo4j_conn, _go)
    assert [r["fact"]["value_norm"] for r in got] == [value], (
        f"as-of {as_of:%Y-%m-%d}: valid_to is exclusive, rejected/refined facts excluded"
    )


async def _runs_python_prod_ids(driver: Any) -> list[str]:
    # Read at test time, not from the fixture: the determinism test replays into a fresh graph.
    rows = await _rows(
        driver,
        "MATCH (f:Fact {predicate: 'runs_python', context: 'prod'})"
        "-[:ABOUT]->(:Entity {name_norm: 'payments-api'}) RETURN collect(f.id) AS ids",
    )
    return list(rows[0]["ids"])


@pytest.mark.integration
@pytest.mark.case("GOLD-ASOF-BOUNDARIES")
def test_status_filter_is_what_hides_refined_and_rejected_facts(
    replayed: Replay, neo4j_conn: dict[str, str]
) -> None:
    """On Mar 11 the refined 3.12 and the rejected intern 3.10 are both valid by time alone, so
    only the status list keeps them out: proves the filter is doing real work."""
    from app.graph.queries import AS_OF_FILTER

    async def _go(driver: Any) -> list[str]:
        rows = await _rows(
            driver,
            AS_OF_FILTER,
            ids=await _runs_python_prod_ids(driver),
            statuses=["current", "historical", "disputed", "refined", "rejected"],
            as_of=datetime(2026, 3, 11, tzinfo=UTC),
            context=None,
            known_at=None,
            workspace_id="default",  # the query is workspace-scoped (task 7.4)
            read_scope="user",
            user_id=None,
            session_id=None,
        )
        return sorted(r["fact"]["status"] + ":" + r["fact"]["value_norm"] for r in rows)

    assert _db(neo4j_conn, _go) == ["current:3.12.4", "refined:3.12", "rejected:3.10"]


@pytest.mark.integration
@pytest.mark.case("GOLD-REPLAY-DETERMINISTIC")
def test_replaying_twice_gives_identical_graph_and_decisions(
    replayed: Replay, neo4j_conn: dict[str, str]
) -> None:
    again = replay_seed(neo4j_conn)
    assert _snapshot(again) == _snapshot(replayed), "fact snapshot differs between replays"
    assert again.decisions == replayed.decisions, "decisions differ between replays"


@pytest.mark.integration
@pytest.mark.case("CTX-GOLDEN-UNCHANGED")
def test_default_context_change_leaves_seed_final_facts_identical_to_golden(
    replayed: Replay,
) -> None:
    expected = load_expected()["final_facts"]
    got = sorted(
        (f["entity"] + "/" + f["predicate"], f["context"], f["value_norm"]) for f in replayed.facts
    )
    want = sorted((r["key"], r["context"], r["value"]) for r in expected)
    assert got == want, "7.7 must not change any seed fact (key, context, value)"
    test_final_facts_match_spec_table(replayed)
