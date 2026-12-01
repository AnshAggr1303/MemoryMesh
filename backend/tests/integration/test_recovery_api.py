"""Task 2.3: POST /memory/resolve (spec 1.4, human recovery)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from flow import Flow, Run, facts_by_value, new_script, rows

from app.main import create_app
from factories import claim, utc

MAR20 = utc(2026, 3, 20)


def pg(v: str):
    return claim(v, predicate="runs_postgres", valid_from=MAR20, time_basis="stated")


def disputed_pair(c: TestClient, script: dict[str, Any]) -> None:
    flow = Flow(c, script)
    flow.add("monitoring", MAR20, [pg("15")])
    flow.add("ops_chat", MAR20, [pg("16")])  # gap 0.05: stays disputed


@pytest.mark.integration
@pytest.mark.case("API-RESOLVE-HUMAN")
def test_human_resolve_makes_the_winner_current_and_records_a_human_decision(
    clean_graph: None, run_db: Run
) -> None:
    ext, script = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        disputed_pair(c, script)
        pgs = run_db(lambda d: facts_by_value(d, "runs_postgres"))
        assert pgs["15"]["status"] == pgs["16"]["status"] == "disputed", "premise"
        r = c.post(
            "/memory/resolve",
            json={"winner_fact_id": pgs["15"]["id"], "reason": "DBA confirmed 15"},
        )

    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["winner_id"], out["loser_id"]) == (pgs["15"]["id"], pgs["16"]["id"])
    d = out["decision"]
    assert d["decided_by"] == "human" and d["reason"] == "DBA confirmed 15"
    assert d["type"] == "RESOLVE"
    after = run_db(lambda d: facts_by_value(d, "runs_postgres"))
    assert after["15"]["status"] == "current", "the chosen winner becomes current"
    assert after["16"]["status"] == "rejected", "the loser is rejected"
    n = run_db(lambda d: rows(d, "MATCH ()-[r:REJECTED_BY]->() RETURN count(r) AS n"))
    assert n[0]["n"] == 0, "a resolve creates no REJECTED_BY edge"
    froms = run_db(
        lambda d: rows(
            d, "MATCH (:Decision {id:$id})-[r:FROM_EPISODE]->() RETURN count(r) AS n", id=d_id(out)
        )
    )
    assert froms[0]["n"] == 1, "the human Decision still has exactly one FROM_EPISODE"


def d_id(out: dict[str, Any]) -> str:
    return str(out["decision"]["id"])


@pytest.mark.integration
@pytest.mark.case("API-RESOLVE-404")
def test_resolving_an_unknown_fact_is_404(clean_graph: None) -> None:
    ext, _ = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        r = c.post("/memory/resolve", json={"winner_fact_id": "nope", "reason": "x"})
    assert r.status_code == 404


@pytest.mark.integration
@pytest.mark.case("API-RESOLVE-409-NOT-DISPUTED")
def test_resolving_a_fact_that_is_not_disputed_is_409_and_changes_nothing(
    clean_graph: None, run_db: Run
) -> None:
    ext, script = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        Flow(c, script).add("monitoring", MAR20, [pg("15")])
        fid = run_db(lambda d: facts_by_value(d, "runs_postgres"))["15"]["id"]
        r = c.post("/memory/resolve", json={"winner_fact_id": fid, "reason": "why not"})
    assert r.status_code == 409, "only a disputed fact with a disputed partner can be resolved"
    assert run_db(lambda d: facts_by_value(d, "runs_postgres"))["15"]["status"] == "current"
    n = run_db(lambda d: rows(d, "MATCH (d:Decision {rule_id:'HUMAN'}) RETURN count(d) AS n"))
    assert n[0]["n"] == 0


@pytest.mark.integration
@pytest.mark.case("API-RESOLVE-422-EMPTY-REASON")
def test_resolve_requires_a_non_empty_reason(clean_graph: None) -> None:
    ext, _ = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        r = c.post("/memory/resolve", json={"winner_fact_id": "x", "reason": ""})
    assert r.status_code == 422
