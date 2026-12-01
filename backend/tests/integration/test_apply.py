"""Task 2.1: apply(plan, tx) is atomic per plan; rebuild_chain relinks SUPERSEDES (spec 2C)."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from app.models import Decision, DecisionType, FactStatus, Plan
from factories import claim, fact, node_props, utc

Run = Callable[[Callable[[Any], Awaitable[Any]]], Any]

MAR2 = utc(2026, 3, 2)


def decision(type_: DecisionType = DecisionType.NEW, **kw: object) -> Decision:
    base: dict[str, object] = {
        "id": "d1",
        "episode_id": "ep1",
        "type": type_,
        "rule_id": "R1",
        "decided_by": "rule",
        "reason": "test",
        "claim": claim(),
        "created_at": MAR2,
    }
    return Decision(**{**base, **kw})  # type: ignore[arg-type]


async def _apply(driver: Any, plan: Plan) -> None:
    from app.write.apply import apply  # imported late so each test fails on its own

    async with driver.session() as s:
        await s.execute_write(lambda tx: apply(plan, tx))


async def _rows(driver: Any, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as s:
        res = await s.run(cypher, **params)
        return [r.data() async for r in res]


async def _fact(driver: Any, fid: str) -> dict[str, Any]:
    rows = await _rows(driver, "MATCH (f:Fact {id:$id}) RETURN f", id=fid)
    assert len(rows) == 1, f"expected exactly one Fact {fid}"
    return rows[0]["f"]


def _native(v: Any) -> Any:
    return v.to_native() if v is not None else None


async def _edges(driver: Any, rel: str) -> set[tuple[str, str]]:
    rows = await _rows(driver, f"MATCH (a)-[:{rel}]->(b) RETURN a.id AS a, b.id AS b")
    return {(r["a"], r["b"]) for r in rows}


@pytest.mark.integration
@pytest.mark.case("DB-APPLY-NEW")
def test_new_plan_creates_fact_about_from_source_and_decision(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    seed_base()
    new = fact(id="f312", value="Python 3.12", value_norm="3.12", valid_from=MAR2)
    plan = Plan(decision=decision(new_fact_id="f312"), create=[new])

    async def go(driver: Any) -> None:
        await _apply(driver, plan)
        f = await _fact(driver, "f312")
        assert f["status"] == "current", "enums must be stored as plain strings"
        assert _native(f["valid_from"]) == MAR2
        assert await _edges(driver, "ABOUT") == {("f312", "e1")}, "Fact needs ABOUT -> Entity"
        src = await _rows(
            driver,
            "MATCH (:Fact {id:'f312'})-[r:FROM_SOURCE]->(ep:Episode) "
            "RETURN ep.id AS ep, r.at AS at",
        )
        assert [r["ep"] for r in src] == ["ep1"], "Fact needs FROM_SOURCE -> Episode"
        assert _native(src[0]["at"]) == MAR2, "FROM_SOURCE.at is decision.created_at"
        assert await _edges(driver, "DECIDED") == {("d1", "f312")}
        assert await _edges(driver, "FROM_EPISODE") == {("d1", "ep1")}
        d = (await _rows(driver, "MATCH (d:Decision {id:'d1'}) RETURN d"))[0]["d"]
        assert d["type"] == "NEW" and d["rule_id"] == "R1"
        assert json.loads(d["claim"])["object"] == "3.12", "Decision.claim is a JSON string"

    run_db(go)


@pytest.mark.integration
@pytest.mark.case("DB-APPLY-SUPERSEDE")
def test_supersede_plan_closes_old_fact_and_links_new_one(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    old = fact(id="f310", value="Python 3.10", value_norm="3.10", valid_from=utc(2026, 1, 5))
    seed_base(facts=[old])
    new = fact(id="f312", valid_from=MAR2)
    plan = Plan(
        decision=decision(
            DecisionType.SUPERSEDE, rule_id="R11", new_fact_id="f312", affected_fact_ids=["f310"]
        ),
        create=[new],
        update={"f310": {"valid_to": MAR2, "status": FactStatus.historical}},
        edges=[("f312", "SUPERSEDES", "f310")],
    )

    async def go(driver: Any) -> None:
        await _apply(driver, plan)
        o = await _fact(driver, "f310")
        assert _native(o["valid_to"]) == MAR2, "old fact closed at the new valid_from"
        assert o["status"] == "historical"
        assert (await _fact(driver, "f312"))["status"] == "current"
        assert await _edges(driver, "SUPERSEDES") == {("f312", "f310")}
        assert await _edges(driver, "DECIDED") == {("d1", "f312")}
        assert await _edges(driver, "AFFECTED") == {("d1", "f310")}

    run_db(go)


@pytest.mark.integration
@pytest.mark.case("DB-APPLY-REFINE")
def test_refine_plan_marks_old_refined_and_adds_refines_edge(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    seed_base(facts=[fact(id="f312")])
    new = fact(id="f3124", value="Python 3.12.4", value_norm="3.12.4", valid_from=MAR2)
    plan = Plan(
        decision=decision(
            DecisionType.REFINE, rule_id="R8", new_fact_id="f3124", affected_fact_ids=["f312"]
        ),
        create=[new],
        update={"f312": {"status": FactStatus.refined}},
        edges=[("f3124", "REFINES", "f312")],
    )

    async def go(driver: Any) -> None:
        await _apply(driver, plan)
        assert (await _fact(driver, "f312"))["status"] == "refined"
        assert (await _fact(driver, "f3124"))["status"] == "current"
        assert await _edges(driver, "REFINES") == {("f3124", "f312")}

    run_db(go)


@pytest.mark.integration
@pytest.mark.case("DB-APPLY-BACKFILL-3WAY")
def test_backfill_three_way_split_sets_windows_split_from_and_chain(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    jan5, feb15, feb20 = utc(2026, 1, 5), utc(2026, 2, 15), utc(2026, 2, 20)
    orig = fact(id="f310", value="Python 3.10", value_norm="3.10", valid_from=jan5, valid_to=MAR2)
    seed_base(facts=[orig])
    n = fact(
        id="f311",
        value="Python 3.11",
        value_norm="3.11",
        valid_from=feb15,
        valid_to=feb20,
        status=FactStatus.historical,
    )
    copy = fact(
        id="f310b",
        value="Python 3.10",
        value_norm="3.10",
        valid_from=feb20,
        valid_to=MAR2,
        status=FactStatus.historical,
    )
    plan = Plan(
        decision=decision(
            DecisionType.BACKFILL, rule_id="R9", new_fact_id="f311", affected_fact_ids=["f310"]
        ),
        create=[n, copy],
        update={"f310": {"valid_to": feb15}},
        edges=[("f310b", "SPLIT_FROM", "f310")],
        rebuild_chain=True,
    )

    async def go(driver: Any) -> None:
        await _apply(driver, plan)
        windows = {}
        for fid in ("f310", "f311", "f310b"):
            f = await _fact(driver, fid)
            windows[fid] = (_native(f["valid_from"]), _native(f["valid_to"]))
        assert windows == {
            "f310": (jan5, feb15),
            "f311": (feb15, feb20),
            "f310b": (feb20, MAR2),
        }, "3-way split windows are wrong"
        assert await _edges(driver, "SPLIT_FROM") == {("f310b", "f310")}
        assert await _edges(driver, "SUPERSEDES") == {("f311", "f310"), ("f310b", "f311")}, (
            "plan.rebuild_chain=True must relink the chain in valid_from order"
        )

    run_db(go)


async def _make_facts(driver: Any, facts: list[Any]) -> None:
    async with driver.session() as s:
        for f in facts:
            await (await s.run("CREATE (f:Fact) SET f = $p", p=node_props(f))).consume()


@pytest.mark.integration
@pytest.mark.case("DB-CHAIN-REBUILD")
def test_rebuild_chain_leaves_exactly_n_minus_1_edges_in_valid_from_order(
    run_db: Run, clean_graph: None
) -> None:
    from app.write.apply import rebuild_chain

    # created out of order on purpose
    facts = [
        fact(id="c", valid_from=utc(2026, 3, 1), valid_to=utc(2026, 4, 1)),
        fact(id="a", valid_from=utc(2026, 1, 1), valid_to=utc(2026, 2, 1)),
        fact(id="d", valid_from=utc(2026, 4, 1)),
        fact(id="b", valid_from=utc(2026, 2, 1), valid_to=utc(2026, 3, 1)),
    ]

    async def go(driver: Any) -> None:
        await _make_facts(driver, facts)
        async with driver.session() as s:
            await (
                await s.run(
                    "MATCH (a:Fact {id:'a'}), (b:Fact {id:'b'}), (c:Fact {id:'c'}), "
                    "(d:Fact {id:'d'}) "
                    "CREATE (a)-[:SUPERSEDES]->(d), (b)-[:SUPERSEDES]->(a), (a)-[:SUPERSEDES]->(c)"
                )
            ).consume()
            await s.execute_write(lambda tx: rebuild_chain(tx, "e1", "runs_python", "prod"))
        edges = await _edges(driver, "SUPERSEDES")
        assert edges == {("b", "a"), ("c", "b"), ("d", "c")}, "chain must be n-1 consecutive edges"

    run_db(go)


@pytest.mark.integration
@pytest.mark.case("DB-CHAIN-REBUILD")
def test_rebuild_chain_of_single_fact_key_creates_no_edges(run_db: Run, clean_graph: None) -> None:
    from app.write.apply import rebuild_chain

    async def go(driver: Any) -> None:
        await _make_facts(driver, [fact(id="only")])
        async with driver.session() as s:
            await s.execute_write(lambda tx: rebuild_chain(tx, "e1", "runs_python", "prod"))
        assert await _edges(driver, "SUPERSEDES") == set()

    run_db(go)


@pytest.mark.integration
@pytest.mark.case("DB-CHAIN-REBUILD")
def test_rebuild_chain_does_not_touch_other_contexts(run_db: Run, clean_graph: None) -> None:
    from app.write.apply import rebuild_chain

    prod = [
        fact(id="p1", valid_from=utc(2026, 1, 1), valid_to=utc(2026, 2, 1)),
        fact(id="p2", valid_from=utc(2026, 2, 1)),
    ]
    staging = [
        fact(id="s1", context="staging", valid_from=utc(2026, 1, 1), valid_to=utc(2026, 2, 1)),
        fact(id="s2", context="staging", valid_from=utc(2026, 2, 1)),
    ]

    async def go(driver: Any) -> None:
        await _make_facts(driver, prod + staging)
        async with driver.session() as s:
            await (
                await s.run(
                    "MATCH (a:Fact {id:'s1'}), (b:Fact {id:'s2'}) CREATE (b)-[:SUPERSEDES]->(a)"
                )
            ).consume()
            await s.execute_write(lambda tx: rebuild_chain(tx, "e1", "runs_python", "prod"))
        assert await _edges(driver, "SUPERSEDES") == {("p2", "p1"), ("s2", "s1")}, (
            "rebuilding prod must keep the staging edge and not link across contexts"
        )

    run_db(go)


@pytest.mark.integration
@pytest.mark.case("DB-DECISION-HAS-EPISODE")
def test_every_decision_has_exactly_one_from_episode_edge(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    seed_base(facts=[fact(id="f310", valid_from=utc(2026, 1, 5))])
    plans = [
        Plan(
            decision=decision(id="d1", new_fact_id="fa"),
            create=[fact(id="fa", predicate="uses_db", context="prod", valid_from=MAR2)],
        ),
        Plan(
            decision=decision(
                DecisionType.SUPERSEDE, id="d2", new_fact_id="fb", affected_fact_ids=["f310"]
            ),
            create=[fact(id="fb", valid_from=MAR2)],
            update={"f310": {"valid_to": MAR2, "status": FactStatus.historical}},
            edges=[("fb", "SUPERSEDES", "f310")],
        ),
        # no new fact, no affected facts (e.g. a DUPLICATE or REJECT with nothing to write)
        Plan(decision=decision(DecisionType.DUPLICATE, id="d3")),
    ]

    async def go(driver: Any) -> None:
        for p in plans:
            await _apply(driver, p)
        rows = await _rows(
            driver,
            "MATCH (d:Decision) RETURN d.id AS id, "
            "size([(d)-[:FROM_EPISODE]->(:Episode) | 1]) AS n ORDER BY id",
        )
        assert rows == [{"id": "d1", "n": 1}, {"id": "d2", "n": 1}, {"id": "d3", "n": 1}], (
            "every Decision needs exactly one FROM_EPISODE edge"
        )

    run_db(go)


# ---- proposed extra cases (ids not yet in tests/cases.yaml) ----
@pytest.mark.integration
@pytest.mark.case("DB-APPLY-ROLLBACK")
def test_plan_with_unknown_edge_type_rolls_back_everything(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    seed_base(facts=[fact(id="f310", valid_from=utc(2026, 1, 5))])
    plan = Plan(
        decision=decision(DecisionType.SUPERSEDE, new_fact_id="f312", affected_fact_ids=["f310"]),
        create=[fact(id="f312", valid_from=MAR2)],
        update={"f310": {"valid_to": MAR2, "status": FactStatus.historical}},
        edges=[("f312", "NOT_A_REL", "f310")],
    )

    async def go(driver: Any) -> None:
        with pytest.raises(ValueError):
            await _apply(driver, plan)
        ids = [r["id"] for r in await _rows(driver, "MATCH (f:Fact) RETURN f.id AS id")]
        assert ids == ["f310"], "failed plan must leave no new Fact"
        assert await _rows(driver, "MATCH (d:Decision) RETURN d") == [], "no Decision on rollback"
        old = await _fact(driver, "f310")
        assert old.get("valid_to") is None and old["status"] == "current", (
            "update must roll back too"
        )

    run_db(go)


@pytest.mark.integration
@pytest.mark.case("DB-APPLY-MISSING-REFS")
@pytest.mark.parametrize("missing", ["entity", "episode"])
def test_create_fact_raises_lookup_error_when_entity_or_episode_missing(
    run_db: Run, seed_base: Callable[..., None], missing: str
) -> None:
    seed_base()
    if missing == "entity":
        new = fact(id="fx", entity_id="nope")
        dec = decision(new_fact_id="fx")
    else:
        new = fact(id="fx")
        dec = decision(new_fact_id="fx", episode_id="nope")
    plan = Plan(decision=dec, create=[new])

    async def go(driver: Any) -> None:
        with pytest.raises(LookupError):
            await _apply(driver, plan)
        assert await _rows(driver, "MATCH (n:Fact) RETURN n") == [], "nothing silently skipped"

    run_db(go)
