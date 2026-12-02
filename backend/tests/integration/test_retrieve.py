"""Task 4.1: read path on the golden graph, questions q1-q6 (spec 2F, 2C). Fakes only.

The seed is replayed once per module (USE_FAKES, offline hash embedder), then every question
runs through `search` with the regex fallback parser (client=None).
"""

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from neo4j import AsyncGraphDatabase

from app.clock import FixedClock
from app.config import get_settings
from app.graph.db import apply_schema
from app.main import create_app
from app.models import SearchQuery, SearchResult
from app.read.search import search
from app.registry import load_registry
from app.seed import load_timeline
from factories import utc
from fakes import HashEmbedder

QUESTIONS_FILE = Path(__file__).resolve().parents[3] / "eval" / "questions" / "seed_questions.yaml"
NOW = utc(2026, 4, 1)  # after the last seed episode (2026-03-20)
REGISTRY = load_registry()
Run = Callable[..., Any]


def _questions() -> dict[str, dict[str, Any]]:
    return {q["id"]: q for q in yaml.safe_load(QUESTIONS_FILE.read_text())["questions"]}


QUESTIONS = _questions()


def _as_of(q: dict[str, Any]) -> datetime | None:
    raw = q.get("as_of")
    if raw is None:
        return None
    day = raw if not isinstance(raw, str) else datetime.fromisoformat(raw)
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _replay(conn: dict[str, str]) -> None:
    async def _wipe() -> None:
        driver = AsyncGraphDatabase.driver(conn["uri"], auth=(conn["user"], conn["password"]))
        try:
            async with driver.session() as s:
                await (await s.run("MATCH (n) DETACH DELETE n")).consume()
            await apply_schema(driver)
        finally:
            await driver.close()

    asyncio.run(_wipe())
    episodes = load_timeline()
    clock = FixedClock(episodes[0].occurred_at)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("USE_FAKES", "1")
        get_settings.cache_clear()
        try:
            # The same offline embedder serves write-time fact embeddings and query time.
            with TestClient(create_app(clock=clock, embed=HashEmbedder())) as c:
                for ep in episodes:
                    clock.t = ep.occurred_at
                    r = c.post(
                        "/memory/add?wait=true",
                        json={
                            "text": ep.text,
                            "source_name": ep.source_name,
                            "source_type": ep.source_type,
                            "occurred_at": ep.occurred_at.isoformat(),
                        },
                    )
                    assert r.status_code == 200 and r.json()["status"] == "done", r.text
        finally:
            get_settings.cache_clear()


@pytest.fixture(scope="module")
def golden(neo4j_conn: dict[str, str]) -> Iterator[None]:
    _replay(neo4j_conn)
    yield


def _ask(run_db: Run, qid: str, embed: Any = None, **overrides: Any) -> SearchResult:
    spec = QUESTIONS[qid]
    q = SearchQuery(query=spec["question"], as_of=_as_of(spec), answer=False, **overrides)
    return run_db(lambda driver: search(driver, REGISTRY, q, NOW, embed=embed, client=None))


def _top(res: SearchResult) -> Any:
    assert res.facts, "search returned no facts"
    return res.facts[0]


def test_question_file_starts_with_the_six_seed_questions_unchanged() -> None:
    # Task 4.3 extends the file (q7 onwards); q1..q6 must keep their id, question, value, as_of.
    assert list(QUESTIONS)[:6] == ["q1", "q2", "q3", "q4", "q5", "q6"]
    assert {k: QUESTIONS[k]["expected_value"] for k in list(QUESTIONS)[:6]} == {
        "q1": "3.12.4", "q2": "3.13", "q3": "3.11", "q4": "3.10", "q5": "16", "q6": "foo",
    }  # fmt: skip
    assert {k: QUESTIONS[k].get("as_of") for k in ("q3", "q4")} == {
        "q3": "2026-02-17", "q4": "2026-02-25",
    }  # fmt: skip


@pytest.mark.integration
@pytest.mark.case("READ-Q1-CURRENT")
def test_q1_current_python_in_prod_ranks_3_12_4_first(golden: None, run_db: Run) -> None:
    top = _top(_ask(run_db, "q1", HashEmbedder()))
    assert top.fact.value_norm == QUESTIONS["q1"]["expected_value"] == "3.12.4"


@pytest.mark.integration
@pytest.mark.case("READ-Q1-CURRENT")
def test_q1_never_returns_the_refined_or_rejected_python_facts(golden: None, run_db: Run) -> None:
    res = _ask(run_db, "q1", HashEmbedder())
    prod = [s for s in res.facts if s.fact.predicate == "runs_python" and s.fact.context == "prod"]
    assert [s.fact.value_norm for s in prod] == ["3.12.4"], (
        "one valid prod Python fact, not 3.12/3.10"
    )


@pytest.mark.integration
@pytest.mark.case("READ-STAGING-CONTEXT")
def test_q2_staging_question_ranks_3_13_first(golden: None, run_db: Run) -> None:
    top = _top(_ask(run_db, "q2", HashEmbedder()))
    assert (top.fact.value_norm, top.fact.context) == ("3.13", "staging")


@pytest.mark.integration
@pytest.mark.case("READ-STAGING-CONTEXT")
def test_q2_parser_infers_staging_and_runs_python_without_an_entity_name(
    golden: None, run_db: Run
) -> None:
    parsed = _ask(run_db, "q2", HashEmbedder()).parsed
    assert (parsed.context, parsed.predicate) == ("staging", "runs_python")


@pytest.mark.integration
@pytest.mark.case("READ-STAGING-CONTEXT")
def test_q2_returns_no_prod_fact(golden: None, run_db: Run) -> None:
    res = _ask(run_db, "q2", HashEmbedder())
    assert {s.fact.context for s in res.facts} <= {"staging", "global"}


@pytest.mark.integration
@pytest.mark.case("READ-Q3-ASOF-CANARY")
def test_q3_asked_as_of_17_feb_ranks_3_11_first(golden: None, run_db: Run) -> None:
    res = _ask(run_db, "q3", HashEmbedder())
    assert _top(res).fact.value_norm == "3.11", "valid time, not recency, picks the fact"
    assert res.as_of == utc(2026, 2, 17)


@pytest.mark.integration
@pytest.mark.case("READ-Q4-ASOF-SPLIT-COPY")
def test_q4_asked_as_of_25_feb_ranks_the_split_copy_of_3_10_first(
    golden: None, run_db: Run
) -> None:
    top = _top(_ask(run_db, "q4", HashEmbedder()))
    assert (top.fact.value_norm, top.fact.valid_from) == ("3.10", utc(2026, 2, 20)), (
        "must be the split copy starting 2026-02-20, not the original from 2026-01-05"
    )


@pytest.mark.integration
@pytest.mark.case("READ-Q5-REJECTED-HIDDEN")
def test_q5_postgres_question_ranks_16_first(golden: None, run_db: Run) -> None:
    assert _top(_ask(run_db, "q5", HashEmbedder())).fact.value_norm == "16"


@pytest.mark.integration
@pytest.mark.case("READ-Q5-REJECTED-HIDDEN")
def test_q5_rejected_postgres_15_is_never_returned(golden: None, run_db: Run) -> None:
    res = _ask(run_db, "q5", HashEmbedder(), top_k=50)
    pg = [s.fact.value_norm for s in res.facts if s.fact.predicate == "runs_postgres"]
    assert pg == ["16"], "the rejected 15 must not appear anywhere in the results"


@pytest.mark.integration
@pytest.mark.case("READ-Q6-VERIFIED-FOO-NEEDS-REVIEW")
def test_q6_verified_question_ranks_foo_first(golden: None, run_db: Run) -> None:
    assert _top(_ask(run_db, "q6", HashEmbedder())).fact.value_norm == "foo"


@pytest.mark.integration
@pytest.mark.case("READ-Q6-VERIFIED-FOO-NEEDS-REVIEW")
def test_q6_top_fact_carries_the_needs_review_flag(golden: None, run_db: Run) -> None:
    top = _top(_ask(run_db, "q6", HashEmbedder()))
    assert "needs_review" in top.flags, "the flag must survive ranking"
    assert top.effective_confidence == pytest.approx(0.4, abs=0.005)


@pytest.mark.integration
@pytest.mark.case("READ-EMBED-FAILURE-STILL-FINDS-FACT")
def test_embedder_failing_at_query_time_still_ranks_3_12_4_first(golden: None, run_db: Run) -> None:
    res = _ask(run_db, "q1", HashEmbedder(fail_all=True))
    assert _top(res).fact.value_norm == "3.12.4", "a dead embedder only empties the vector list"


@pytest.mark.integration
@pytest.mark.case("READ-EMBED-FAILURE-STILL-FINDS-FACT")
def test_no_embedder_at_all_still_ranks_3_12_4_first(golden: None, run_db: Run) -> None:
    assert _top(_ask(run_db, "q1", None)).fact.value_norm == "3.12.4"


@pytest.mark.integration
@pytest.mark.case("READ-FACT-EMBEDDED-AFTER-WRITE")
def test_every_replayed_fact_has_a_768_dim_embedding(golden: None, run_db: Run) -> None:
    async def go(driver: Any) -> list[int | None]:
        async with driver.session() as s:
            res = await s.run("MATCH (f:Fact) RETURN size(f.embedding) AS n")
            return [r["n"] async for r in res]

    sizes = run_db(go)
    assert sizes == [768] * 10, "each of the 10 created facts must be embedded after its write"
