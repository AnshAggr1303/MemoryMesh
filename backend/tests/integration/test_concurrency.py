"""WORKERS=4 and 20 conflicting claims on one FactKey (spec 1.5): the lock keeps one current."""

import random
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import Claim, Episode
from factories import claim, episode_in, utc

N = 20


class VersionExtractor:
    """Episode text 'v<N>' -> runs_python 3.<N> dated 2026-02-<N>."""

    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        n = int(ep.text[1:])
        return [claim(f"3.{n}", valid_from=utc(2026, 2, n), extraction_confidence=1.0)]


@pytest.mark.integration
@pytest.mark.case("DB-CONCURRENCY-ONE-CURRENT")
def test_twenty_parallel_claims_on_one_key_leave_one_current_and_a_gapless_chain(
    clean_graph: None, run_db: Callable[..., Any]
) -> None:
    order = list(range(1, N + 1))
    random.Random(7).shuffle(order)
    with TestClient(create_app(extractor=VersionExtractor(), workers=4)) as c:
        for n in order:
            body = episode_in(
                text=f"v{n}", source_name="payments-runbook", occurred_at=utc(2026, 2, n)
            ).model_dump(mode="json")
            assert c.post("/memory/add", json=body).status_code == 200
        assert c.post("/admin/drain").json() == {"drained": True}

    async def read(driver: Any) -> dict[str, Any]:
        async with driver.session() as s:
            res = await s.run(
                "MATCH (f:Fact {predicate:'runs_python', context:'prod'})-[:ABOUT]->"
                "(:Entity {name_norm:'payments-api'}) "
                "RETURN f.id AS id, f.value_norm AS v, f.status AS status, "
                "f.valid_from AS vf, f.valid_to AS vt ORDER BY f.valid_from"
            )
            facts = [dict(r) async for r in res]
            res = await s.run(
                "MATCH (a:Fact)-[:SUPERSEDES]->(b:Fact) RETURN a.id AS later, b.id AS earlier"
            )
            edges = [(r["later"], r["earlier"]) async for r in res]
            res = await s.run("MATCH (e:Episode) RETURN collect(e.status) AS st")
            statuses = (await res.single())["st"]
        return {"facts": facts, "edges": edges, "statuses": statuses}

    out = run_db(read)
    assert out["statuses"] == ["done"] * N, "every episode must finish done"
    live = [f for f in out["facts"] if f["status"] in ("current", "historical")]
    current = [f for f in live if f["status"] == "current"]
    assert len(current) == 1, "lock: exactly one current fact per key"
    assert current[0]["v"] == "3.20", "the latest-dated claim is the current one"
    assert [f for f in live if f["vt"] is None] == current, "only one open interval"
    expected = {(b["id"], a["id"]) for a, b in zip(live, live[1:], strict=False)}
    assert len(live) == N
    assert len(out["edges"]) == N - 1, "n-1 SUPERSEDES edges"
    assert set(out["edges"]) == expected, "SUPERSEDES links consecutive valid_from order"


@pytest.mark.integration
@pytest.mark.case("DB-LOCK-SERIALISES-SAME-KEY")
def test_lock_holds_when_every_transaction_pauses_between_read_and_write(
    clean_graph: None, run_db: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from app.write import worker as worker_mod

    real_relation = worker_mod.relation

    async def slow_relation(*args: Any, **kw: Any) -> Any:
        # Runs after the candidates are read and before apply(): without the FactKey lock,
        # several transactions read the same state here and each closes the same open fact.
        await asyncio.sleep(0.05)
        return await real_relation(*args, **kw)

    monkeypatch.setattr(worker_mod, "relation", slow_relation)
    n_claims = 10
    order = list(range(1, n_claims + 1))
    random.Random(11).shuffle(order)
    with TestClient(create_app(extractor=VersionExtractor(), workers=4)) as c:
        for n in order:
            body = episode_in(
                text=f"v{n}", source_name="payments-runbook", occurred_at=utc(2026, 2, n)
            ).model_dump(mode="json")
            assert c.post("/memory/add", json=body).status_code == 200
        assert c.post("/admin/drain").json() == {"drained": True}

    async def read(driver: Any) -> dict[str, Any]:
        async with driver.session() as s:
            res = await s.run(
                "MATCH (f:Fact {predicate:'runs_python', context:'prod'}) "
                "RETURN f.status AS status, f.valid_to AS vt, f.value_norm AS v"
            )
            facts = [dict(r) async for r in res]
            res = await s.run("MATCH ()-[r:SUPERSEDES]->() RETURN count(r) AS n")
            edges = (await res.single())["n"]
            res = await s.run("MATCH (e:Episode) RETURN collect(e.status) AS st")
            statuses = (await res.single())["st"]
        return {"facts": facts, "edges": edges, "statuses": statuses}

    out = run_db(read)
    assert out["statuses"] == ["done"] * n_claims, "every episode must finish done"
    current = [f for f in out["facts"] if f["status"] == "current"]
    assert [f["v"] for f in current] == [f"3.{n_claims}"], "exactly one current: the latest"
    assert len([f for f in out["facts"] if f["vt"] is None]) == 1, "only one open interval"
    assert out["edges"] == len(out["facts"]) - 1, "a chain with no gaps"
