"""Task 4.4: the engine flags a generated dependent needs_review exactly when its base changes."""

import asyncio
from datetime import date
from pathlib import Path

import evalpath  # noqa: F401
import pytest
from eval_helpers import CountingTransport
from gen_helpers import world
from harness import main  # type: ignore[import-not-found]
from neo4j import AsyncGraphDatabase

from app.config import get_settings


async def _flags() -> dict[str, bool]:
    s = get_settings()
    driver = AsyncGraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password))
    try:
        async with driver.session() as session:
            result = await session.run(
                "MATCH (f:Fact {predicate: 'verified_compatible'})-[:ABOUT]->(e:Entity) "
                "RETURN e.name AS name, coalesce(f.needs_review, false) AS flagged"
            )
            return {r["name"]: r["flagged"] async for r in result}
    finally:
        await driver.close()


@pytest.mark.integration
@pytest.mark.case("GEN-DEPENDENCY-ENGINE-FLAG")
def test_a_dependent_is_needs_review_exactly_when_its_python_base_changes_later(
    neo4j_conn: dict[str, str], tmp_path: Path
) -> None:
    w = world(1337)
    out = tmp_path / "r.md"
    code = main(
        ["--set", "generated", "--gen-dir", str(w.dir), "--cache", str(tmp_path / "c.jsonl"),
         "--out", str(out)],
        transport=CountingTransport(),
    )  # fmt: skip
    assert code == 0
    got = asyncio.run(_flags())
    deps = w.ids("dependency")
    assert deps and set(got) == {w.claim_of(i)["subject"] for i in deps}
    flagged_seen = set()
    for i in deps:
        svc = w.claim_of(i)["subject"]
        day = date.fromisoformat(str(w.by_id[i]["occurred_at"])[:10])
        later = any(
            date.fromisoformat(str(r["valid_from"])[:10]) > day
            for r in w.truth[f"{svc}/runs_python/prod"]
        )
        flagged_seen.add(later)
        assert got[svc] == later, f"{svc}: needs_review={got[svc]} but python changes later={later}"
    assert flagged_seen == {True, False}, "both outcomes are exercised"
