"""Task 2.3: dependency propagation, dependency linking, and R13 through the real worker."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from flow import Flow, Run, facts_by_value, new_script, rows

from app.config import THRESHOLDS
from app.main import create_app
from app.models import DependencyRef
from app.registry import load_registry
from factories import claim, fact, utc

# ---------- propagate(): hand-built graphs ----------


def _mk(driver_rows: list[tuple[str, float, str]], edges: list[tuple[str, str]]):
    async def go(driver: Any) -> None:
        async with driver.session() as s:
            for fid, conf, status in driver_rows:
                await (
                    await s.run(
                        "CREATE (:Fact {id:$id, confidence:$c, status:$st, needs_review:false})",
                        id=fid, c=conf, st=status,
                    )
                ).consume()  # fmt: skip
            for a, b in edges:
                await (
                    await s.run(
                        "MATCH (a:Fact {id:$a}), (b:Fact {id:$b}) CREATE (a)-[:DEPENDS_ON]->(b)",
                        a=a, b=b,
                    )
                ).consume()  # fmt: skip

    return go


async def _propagate(driver: Any, base_ids: list[str]) -> list[dict[str, Any]]:
    from app.write.propagate import propagate

    async with driver.session() as s:
        return await s.execute_write(lambda tx: propagate(base_ids, tx, THRESHOLDS))


async def _props(driver: Any, fid: str) -> dict[str, Any]:
    got = await rows(driver, "MATCH (f:Fact {id:$id}) RETURN f", id=fid)
    return got[0]["f"]


@pytest.mark.integration
@pytest.mark.case("PROP-DEPTH-CAP")
def test_propagation_stops_after_three_hops(run_db: Run, clean_graph: None) -> None:
    ids = ["base", "d1", "d2", "d3", "d4"]
    chain = [("d1", "base"), ("d2", "d1"), ("d3", "d2"), ("d4", "d3")]

    async def go(driver: Any) -> dict[str, dict[str, Any]]:
        await _mk([(i, 0.80, "current") for i in ids], chain)(driver)
        await _propagate(driver, ["base"])
        return {i: await _props(driver, i) for i in ids}

    got = run_db(go)
    for i in ("d1", "d2", "d3"):
        assert got[i]["confidence"] == pytest.approx(0.40), f"{i} is within DEP_DEPTH: halved"
        assert got[i]["needs_review"] is True
        assert got[i]["pre_review_confidence"] == pytest.approx(0.80), "original kept"
    assert got["d4"]["confidence"] == pytest.approx(0.80), "4 hops away: untouched"
    assert got["d4"]["needs_review"] is False
    assert got["base"]["confidence"] == pytest.approx(0.80), "the base itself is not a dependent"


@pytest.mark.integration
@pytest.mark.case("PROP-DEPTH-CAP")
def test_propagate_returns_one_row_per_dependent_with_hops(run_db: Run, clean_graph: None) -> None:
    async def go(driver: Any) -> list[dict[str, Any]]:
        await _mk(
            [("base", 0.9, "current"), ("d1", 0.80, "current"), ("d2", 0.80, "current")],
            [("d1", "base"), ("d2", "d1")],
        )(driver)
        return await _propagate(driver, ["base"])

    out = {r["id"]: r for r in run_db(go)}
    assert set(out) == {"d1", "d2"}
    assert (out["d1"]["hops"], out["d2"]["hops"]) == (1, 2)
    assert out["d1"]["confidence"] == pytest.approx(0.40) and out["d1"]["status"] == "current"


@pytest.mark.integration
@pytest.mark.case("PROP-STALE-FLOOR")
def test_dependent_below_stale_floor_becomes_stale(run_db: Run, clean_graph: None) -> None:
    async def go(driver: Any) -> dict[str, Any]:
        await _mk([("base", 0.9, "current"), ("dep", 0.55, "current")], [("dep", "base")])(driver)
        await _propagate(driver, ["base"])
        return await _props(driver, "dep")

    dep = run_db(go)
    assert dep["confidence"] == pytest.approx(0.275), "0.55 * DEP_FACTOR"
    assert dep["status"] == "stale", "0.275 < STALE_FLOOR 0.30"


@pytest.mark.integration
@pytest.mark.case("PROP-STALE-FLOOR")
def test_dependent_landing_exactly_on_stale_floor_is_not_stale(
    run_db: Run, clean_graph: None
) -> None:
    async def go(driver: Any) -> dict[str, Any]:
        await _mk([("base", 0.9, "current"), ("dep", 0.60, "current")], [("dep", "base")])(driver)
        await _propagate(driver, ["base"])
        return await _props(driver, "dep")

    dep = run_db(go)
    assert dep["confidence"] == pytest.approx(0.30)
    assert dep["status"] == "current", "stale means strictly below STALE_FLOOR"


@pytest.mark.integration
@pytest.mark.case("PROP-STALE-FLOOR")
@pytest.mark.parametrize("status", ["stale", "historical", "rejected"])
def test_dependents_that_are_not_current_or_disputed_are_skipped(
    run_db: Run, clean_graph: None, status: str
) -> None:
    async def go(driver: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        await _mk([("base", 0.9, "current"), ("dep", 0.80, status)], [("dep", "base")])(driver)
        out = await _propagate(driver, ["base"])
        return out, await _props(driver, "dep")

    out, dep = run_db(go)
    assert out == [] and dep["confidence"] == pytest.approx(0.80), f"{status} must be skipped"
    assert dep["needs_review"] is False


@pytest.mark.integration
@pytest.mark.case("PROP-STALE-FLOOR")
def test_disputed_dependent_is_penalised_and_keeps_its_status(
    run_db: Run, clean_graph: None
) -> None:
    async def go(driver: Any) -> dict[str, Any]:
        await _mk([("base", 0.9, "current"), ("dep", 0.80, "disputed")], [("dep", "base")])(driver)
        await _propagate(driver, ["base"])
        return await _props(driver, "dep")

    dep = run_db(go)
    assert dep["confidence"] == pytest.approx(0.40) and dep["status"] == "disputed"


@pytest.mark.integration
@pytest.mark.case("PROP-DEPTH-CAP")
def test_dependent_reachable_by_several_paths_and_bases_is_halved_once(
    run_db: Run, clean_graph: None
) -> None:
    async def go(driver: Any) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        await _mk(
            [("b1", 0.9, "current"), ("b2", 0.9, "current"), ("mid", 0.8, "current"),
             ("dep", 0.80, "current")],
            [("mid", "b1"), ("dep", "mid"), ("dep", "b1"), ("dep", "b2")],
        )(driver)  # fmt: skip
        out = await _propagate(driver, ["b1", "b2"])
        return out, await _props(driver, "dep"), await _props(driver, "mid")

    out, dep, mid = run_db(go)
    assert dep["confidence"] == pytest.approx(0.40), "one halving per event per fact"
    assert [r["id"] for r in out].count("dep") == 1, "one result row per dependent"
    assert {r["id"]: r["hops"] for r in out}["dep"] == 1, "hops is the minimum path length"
    assert mid["confidence"] == pytest.approx(0.40)


@pytest.mark.integration
@pytest.mark.case("PROP-DEPTH-CAP")
def test_a_base_that_depends_on_another_base_is_not_penalised(
    run_db: Run, clean_graph: None
) -> None:
    async def go(driver: Any) -> dict[str, Any]:
        await _mk([("b1", 0.9, "current"), ("b2", 0.9, "current")], [("b2", "b1")])(driver)
        await _propagate(driver, ["b1", "b2"])
        return await _props(driver, "b2")

    assert run_db(go)["confidence"] == pytest.approx(0.9), "bases are never their own dependents"


@pytest.mark.integration
@pytest.mark.case("PROP-STALE-FLOOR")
def test_repeated_propagation_halves_again_but_keeps_the_original_pre_review_value(
    run_db: Run, clean_graph: None
) -> None:
    async def go(driver: Any) -> dict[str, Any]:
        await _mk([("base", 0.9, "current"), ("dep", 0.80, "current")], [("dep", "base")])(driver)
        await _propagate(driver, ["base"])
        await _propagate(driver, ["base"])
        return await _props(driver, "dep")

    dep = run_db(go)
    # "One halving per event" is enforced by callers (per-event), not by propagate() itself.
    assert dep["confidence"] == pytest.approx(0.20), "each call is one event: halves again"
    assert dep["pre_review_confidence"] == pytest.approx(0.80), "coalesce keeps the ORIGINAL"


# ---------- link_dependencies ----------

REG = load_registry()
FOO = dict(id="fdep", predicate="verified_compatible", value="foo", value_norm="foo")
DEP_REF = DependencyRef(entity="payments-api", predicate="runs_python", value="3.10")


def foo_claim(*refs: DependencyRef):
    return claim("foo", predicate="verified_compatible", depends_on=list(refs))


async def _link(driver: Any, clm: Any) -> list[str]:
    from app.write.dependencies import link_dependencies

    async with driver.session() as s:
        return await s.execute_write(lambda tx: link_dependencies(tx, "fdep", clm, REG))


async def _depends(driver: Any) -> set[tuple[str, str]]:
    got = await rows(driver, "MATCH (a)-[:DEPENDS_ON]->(b) RETURN a.id AS a, b.id AS b")
    return {(r["a"], r["b"]) for r in got}


@pytest.mark.integration
@pytest.mark.case("DB-DEPENDS-ON-LINKED")
def test_depends_on_ref_links_to_the_current_matching_fact(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    jan5 = utc(2026, 1, 5)
    seed_base(
        facts=[
            fact(id="f310", value="3.10", value_norm="3.10", valid_from=jan5),
            fact(id="f312", value="3.12", value_norm="3.12", valid_from=utc(2026, 3, 2)),
            fact(**FOO, valid_from=utc(2026, 1, 20)),
        ]
    )
    ref = DependencyRef(entity="  Payments-API ", predicate="runs_python", value="3.10")

    async def go(driver: Any) -> tuple[list[str], set[tuple[str, str]]]:
        return await _link(driver, foo_claim(ref)), await _depends(driver)

    linked, edges = run_db(go)
    assert linked == ["f310"], "entity names match on lowercase, collapsed-space form"
    assert edges == {("fdep", "f310")}, "edge direction is (dependent)-[:DEPENDS_ON]->(base)"


@pytest.mark.integration
@pytest.mark.case("DB-DEPENDS-ON-LINKED")
def test_a_rejected_fact_is_never_a_dependency_target(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    seed_base(
        facts=[
            fact(id="f310", value_norm="3.10", valid_from=utc(2026, 1, 5)),
            fact(id="frej", value_norm="3.10", valid_from=utc(2026, 3, 1), status="rejected"),
            fact(**FOO, valid_from=utc(2026, 1, 20)),
        ]
    )

    async def go(driver: Any) -> tuple[list[str], set[tuple[str, str]]]:
        return await _link(driver, foo_claim(DEP_REF)), await _depends(driver)

    linked, edges = run_db(go)
    assert linked == ["f310"] and edges == {("fdep", "f310")}, "rejected facts are not targets"


@pytest.mark.integration
@pytest.mark.case("DB-DEPENDS-ON-UNRESOLVED-SKIPPED")
def test_unresolved_refs_create_no_edge_and_do_not_raise(
    run_db: Run, seed_base: Callable[..., None]
) -> None:
    seed_base(facts=[fact(id="f310", value_norm="3.10"), fact(**FOO)])
    refs = [
        DependencyRef(entity="no-such-service", predicate="runs_python", value="3.10"),
        DependencyRef(entity="payments-api", predicate="runs_python", value="2.7"),
    ]

    async def go(driver: Any) -> tuple[list[str], set[tuple[str, str]]]:
        return await _link(driver, foo_claim(*refs)), await _depends(driver)

    linked, edges = run_db(go)
    assert linked == [] and edges == set(), "an unresolvable ref is skipped silently"


@pytest.mark.integration
@pytest.mark.case("DB-DEPENDS-ON-UNRESOLVED-SKIPPED")
def test_a_fact_never_depends_on_itself(run_db: Run, seed_base: Callable[..., None]) -> None:
    seed_base(facts=[fact(**FOO)])
    self_ref = DependencyRef(entity="payments-api", predicate="verified_compatible", value="foo")

    async def go(driver: Any) -> tuple[list[str], set[tuple[str, str]]]:
        return await _link(driver, foo_claim(self_ref)), await _depends(driver)

    linked, edges = run_db(go)
    assert linked == [] and edges == set(), "self-links are skipped"


# ---------- worker wiring, end to end ----------

JAN5, JAN20 = utc(2026, 1, 5), utc(2026, 1, 20)
MAR2, MAR10 = utc(2026, 3, 2), utc(2026, 3, 10)


def foo_dep(entity_pred: str, value: str):
    return claim(
        "foo",
        predicate="verified_compatible",
        depends_on=[DependencyRef(entity="payments-api", predicate=entity_pred, value=value)],
    )


@pytest.mark.integration
@pytest.mark.case("PROP-REFINE-DOES-NOT-PROPAGATE")
def test_refining_a_base_leaves_its_dependent_untouched(clean_graph: None, run_db: Run) -> None:
    ext, script = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        flow = Flow(c, script)
        flow.add("runbook", JAN5, [claim("Python 3.12")])
        flow.add("qa_note", JAN20, [foo_dep("runs_python", "3.12")])
        out = flow.add("deploy_log", MAR2, [claim("Python 3.12.4")])

    assert [d["rule_id"] for d in out["decisions"]] == ["R8"], "premise: this is a refinement"
    foo = run_db(lambda d: facts_by_value(d, "verified_compatible"))["foo"]
    assert foo["confidence"] == pytest.approx(0.80), "R8 does not propagate: base still true"
    assert foo["needs_review"] is False and foo.get("pre_review_confidence") is None


async def _foo(driver: Any) -> dict[str, Any]:
    return (await facts_by_value(driver, "verified_compatible"))["foo"]


@pytest.mark.integration
@pytest.mark.case("PROP-BACKFILL-DOES-NOT-REPENALISE")
def test_backfill_into_a_closed_base_does_not_halve_the_dependent_again(
    clean_graph: None, run_db: Run
) -> None:
    ext, script = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        flow = Flow(c, script)
        flow.add("runbook", JAN5, [claim("Python 3.10")])
        flow.add("qa_note", JAN20, [foo_dep("runs_python", "3.10")])
        flow.add("deploy_log", MAR2, [claim("Python 3.12")])  # R11 closes 3.10, penalises foo
        before = run_db(_foo)
        assert before["confidence"] == pytest.approx(0.40), "premise: foo halved once"
        assert before["needs_review"] is True
        assert before["pre_review_confidence"] == pytest.approx(0.80)
        late = claim("Python 3.11", valid_from=utc(2026, 2, 15), valid_to=utc(2026, 2, 20))
        out = flow.add("ops_chat", MAR10, [late])

    assert [d["rule_id"] for d in out["decisions"]] == ["R12"], "premise: a backfill"
    after = run_db(_foo)
    assert after["confidence"] == pytest.approx(0.40), "no second halving on backfill"
    assert after["pre_review_confidence"] == pytest.approx(0.80)
    assert after["status"] == "current", "0.20 would have made it stale"


# ---------- R13 after a duplicate, end to end ----------

MAR20, MAR22 = utc(2026, 3, 20), utc(2026, 3, 22)


@pytest.mark.integration
@pytest.mark.case("ENG-R13-RESOLVE-AT-GAP")
@pytest.mark.case("DB-R13-AFTER-DUPLICATE")
def test_corroboration_resolves_a_dispute_without_a_rejected_by_edge(
    clean_graph: None, run_db: Run
) -> None:
    def pg(v: str):
        return claim(v, predicate="runs_postgres", valid_from=MAR20, time_basis="stated")

    ext, script = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        flow = Flow(c, script)
        flow.add("monitoring", MAR20, [pg("15")])
        flow.add("qa_note", MAR20, [foo_dep("runs_postgres", "15")])
        disputed = flow.add("ops_chat", MAR20, [pg("16")])
        assert [d["rule_id"] for d in disputed["decisions"]] == ["R10"], "premise: dispute"
        mid = run_db(lambda d: facts_by_value(d, "runs_postgres"))
        assert {mid["15"]["status"], mid["16"]["status"]} == {"disputed"}, "gap 0.05 < 0.10"
        out = flow.add("deploy_log", MAR22, [pg("16")])

    decisions = [(d["type"], d["rule_id"]) for d in out["decisions"]]
    assert decisions == [("DUPLICATE", "R3"), ("RESOLVE", "R13")], "engine first, then R13"
    resolve = out["decisions"][1]
    assert resolve["decided_by"] == "rule" and resolve["gap"] == pytest.approx(0.158, abs=0.005)

    pgs = run_db(lambda d: facts_by_value(d, "runs_postgres"))
    assert pgs["16"]["status"] == "current" and pgs["16"]["confidence"] == pytest.approx(0.995)
    assert pgs["15"]["status"] == "rejected"
    foo = run_db(_foo)
    assert foo["needs_review"] is True and foo["confidence"] == pytest.approx(0.40), (
        "dependents of the rejected loser are penalised"
    )
    n = run_db(lambda d: rows(d, "MATCH ()-[r:REJECTED_BY]->() RETURN count(r) AS n"))
    assert n[0]["n"] == 0, "R13 must not create REJECTED_BY (only the intern's, E3.1)"
    froms = run_db(
        lambda d: rows(
            d,
            "MATCH (d:Decision) OPTIONAL MATCH (d)-[r:FROM_EPISODE]->() "
            "WITH d, count(r) AS n WHERE n <> 1 RETURN count(d) AS bad",
        )
    )
    assert froms[0]["bad"] == 0, "every Decision has exactly one FROM_EPISODE"
