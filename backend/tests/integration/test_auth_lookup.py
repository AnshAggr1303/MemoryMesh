"""Task 7.5: index lookups must not lose A's matches to other workspaces' nearer ones.

Neo4j's vector and full-text indexes return the global top-k first and the workspace filter runs
after, so B and C (6 identical matches each) can crowd out all 3 of A's when k = 3."""

import dataclasses
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from flow import rows

from app.clock import FixedClock
from app.config import THRESHOLDS, get_settings
from app.graph import queries
from app.models import Claim, EpisodeIn, SearchQuery
from app.read import search as search_mod
from app.registry import load_registry
from app.write.ingest import ingest
from app.write.worker import Worker
from factories import claim, utc
from fakes import FakeJudge, HashEmbedder, ScriptedExtractor

REG = load_registry()
CFG = dataclasses.replace(THRESHOLDS, RETRIEVE_K=3)
Run = Callable[..., Any]
NAMES = ["alpha-api", "bravo-api", "charlie-api", "delta-api", "echo-api", "foxtrot-api"]
QUESTION = "payments api runs python production"
A_TEXT = "payments api runs python staging"  # one word off: ranks below the identical ones
ASKED = "zeta-gateway"  # an entity name nobody has stored by name
EMBED = HashEmbedder()
COUNTS = {"A": 3, "B": 6, "C": 6}


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


def _mix(a: list[float], b: list[float], w: float) -> list[float]:
    v = [x + w * y for x, y in zip(a, b, strict=True)]
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


async def _build(driver: Any) -> dict[str, list[str]]:
    """3 workspaces, same entity names; then texts and embeddings are set so that B and C rank
    above A on every index. Returns A's fact ids."""
    script: dict[str, list[Claim]] = {}
    worker = Worker(driver, REG, ScriptedExtractor(script), FakeJudge(), embed=EMBED)
    await worker.start()
    clock = FixedClock(utc(2026, 4, 1))
    try:
        for ws, n in COUNTS.items():
            for name in NAMES[:n]:
                text = f"{ws} says {name} runs python"
                script[text] = [claim("3.12", subject=name)]
                ep, created = await ingest(
                    driver,
                    EpisodeIn(
                        text=text, source_name=f"{ws}-{name}", source_type="runbook",
                        occurred_at=utc(2026, 3, 1),
                    ),
                    clock, REG, workspace_id=ws,
                )  # fmt: skip
                assert created
                worker.submit(ep.id, ws)
                await worker.drain()
    finally:
        await worker.stop()
    q_vec = await EMBED(QUESTION)
    a_vec = await EMBED(A_TEXT)
    asked_vec = await EMBED(ASKED)
    near_vec = _mix(asked_vec, await EMBED("zzz unrelated"), 0.3)  # cosine ~0.96 to ASKED
    for ws in COUNTS:
        mine = ws == "A"
        await rows(
            driver,
            "MATCH (f:Fact {workspace_id:$ws}) SET f.text = $t, f.embedding = $v",
            ws=ws, t=A_TEXT if mine else QUESTION, v=a_vec if mine else q_vec,
        )  # fmt: skip
        await rows(
            driver,
            "MATCH (e:Entity {workspace_id:$ws}) SET e.embedding = $v",
            ws=ws, v=near_vec if mine else asked_vec,
        )  # fmt: skip
    got = await rows(driver, "MATCH (f:Fact {workspace_id:'A'}) RETURN f.id AS id")
    return {"A": [r["id"] for r in got]}


@pytest.mark.integration
@pytest.mark.case("AUTH-LOOKUP-NO-RECALL-LOSS")
@pytest.mark.parametrize("lookup_list", ["vector", "text"])
def test_search_from_a_gets_all_of_as_matches_of_each_index(
    use_fakes: None,
    clean_graph: None,
    run_db: Run,
    monkeypatch: pytest.MonkeyPatch,
    lookup_list: str,
) -> None:
    seen: dict[str, list[str]] = {}
    real_fuse = search_mod.fuse

    def spy(lists: dict[str, list[str]], *a: Any, **kw: Any) -> Any:
        seen.update(lists)
        return real_fuse(lists, *a, **kw)

    monkeypatch.setattr(search_mod, "fuse", spy)

    async def go(driver: Any) -> dict[str, list[str]]:
        ids = await _build(driver)
        q = SearchQuery(query=QUESTION, answer=False)
        await search_mod.search(
            driver, REG, q, utc(2026, 4, 1), embed=EMBED, cfg=CFG, workspace_id="A"
        )
        return ids

    a_ids = run_db(go)["A"]
    assert len(a_ids) == 3, "setup: A has 3 facts"
    assert set(seen[lookup_list]) == set(a_ids), f"{lookup_list} lookup lost A's matches to B, C"


@pytest.mark.integration
@pytest.mark.case("AUTH-LOOKUP-NO-RECALL-LOSS")
def test_entity_guard_from_a_finds_as_near_entity_despite_bs_and_cs_nearer_ones(
    use_fakes: None, clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> list[str]:
        await _build(driver)
        question = f"What does {ASKED} run?"
        out: list[str] = await search_mod._unknown(driver, question, NAMES[:3], EMBED, CFG, "A")
        return out

    assert run_db(go) == [], "A's near entity was crowded out of NEAREST_ENTITIES by B and C"


@pytest.mark.integration
@pytest.mark.case("AUTH-LOOKUP-NO-RECALL-LOSS")
def test_widened_lookup_returns_every_match_of_the_workspace(
    use_fakes: None, clean_graph: None, run_db: Run
) -> None:
    from app.graph import lookup

    async def go(driver: Any) -> tuple[list[str], list[Any]]:
        ids = await _build(driver)
        recs = await lookup.widened(
            driver, queries.VECTOR_FACTS, "A", want=3, qvec=await EMBED(QUESTION)
        )
        return ids["A"], recs

    a_ids, recs = run_db(go)
    assert {r["id"] for r in recs} == set(a_ids), "widened() must return all 3 of A's matches"
    assert all(r["mine"] for r in recs), "widened() returns only the workspace's own records"
