"""Golden replay through the REAL pipeline (spec 3.3): LLMExtractor, CachingJudge(LLMJudge) and
client.embed answered from the recorded cache in seed/llm_cache.jsonl. Offline: no key, no fakes.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_seed_replay import _db, _rows, _wipe

from app.clock import FixedClock
from app.config import REPO_ROOT, Settings, get_settings
from app.main import create_app
from app.registry import load_registry
from seed_files import load_expected, load_timeline


@dataclass
class Replayed:
    decisions: dict[str, list[tuple[str, str]]]
    fact_count: int


def _replay(neo4j_conn: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Replayed:
    from app.llm.client import LLMClient
    from app.llm.judge import LLMJudge
    from app.write.extract import LLMExtractor
    from app.write.values import CachingJudge

    monkeypatch.delenv("USE_FAKES", raising=False)  # this test must exercise the real classes
    get_settings.cache_clear()
    _wipe(neo4j_conn)
    settings = Settings(llm_cache_path=REPO_ROOT / "seed" / "llm_cache.jsonl", gemini_api_key=None)
    client = LLMClient(settings)  # no key: a cache miss raises instead of calling out
    episodes = load_timeline()
    clock = FixedClock(episodes[0].occurred_at)
    decisions: dict[str, list[tuple[str, str]]] = {}
    app = create_app(
        extractor=LLMExtractor(client, load_registry()),
        judge=CachingJudge(LLMJudge(client)),
        embed=client.embed,
        clock=clock,
    )
    try:
        with TestClient(app) as c:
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
                assert r.status_code == 200, r.text
                body = r.json()
                assert body["status"] == "done", (
                    f"{ep.id}: episode not done, the recorded cache may lack rows "
                    f"(record with a key, then commit seed/llm_cache.jsonl): {body}"
                )
                decisions[ep.id] = [(d["type"], d["rule_id"]) for d in body["decisions"]]
    finally:
        get_settings.cache_clear()

    async def _count(driver: Any) -> int:
        got = await _rows(driver, "MATCH (f:Fact) RETURN count(f) AS n")
        return int(got[0]["n"])

    return Replayed(decisions, _db(neo4j_conn, _count))


def _want() -> dict[str, list[tuple[str, str]]]:
    expected = load_expected()["decisions"]
    return {k: list(zip(v["types"], v["rules"], strict=True)) for k, v in expected.items()}


@pytest.fixture(scope="module")
def replayed(neo4j_conn: dict[str, str]) -> Iterator[Replayed]:
    with pytest.MonkeyPatch.context() as mp:
        yield _replay(neo4j_conn, mp)


@pytest.mark.integration
@pytest.mark.case("GOLD-REAL-LLM-REPLAY")
def test_every_episode_but_e2_matches_the_golden_decisions(replayed: Replayed) -> None:
    want = _want()
    got = {k: v for k, v in replayed.decisions.items() if k != "E2"}
    assert got == {k: v for k, v in want.items() if k != "E2"}, "real-pipeline decisions differ"
    assert replayed.fact_count == 9, "the recorded E2 adds no foo fact: 9 of the golden 10"


# The recorded E2 answer is one draw in which the model returned only `payments-api runs_python
# 3.10` and missed the foo claim (eval/extraction_sampling.md: E2 matches in about 1 of 3 draws).
# strict: the day E2 is re-recorded and passes, this test fails and must be turned into a plain one.
@pytest.mark.integration
@pytest.mark.case("GOLD-REAL-LLM-REPLAY")
@pytest.mark.xfail(strict=True, reason="recorded E2 extraction missed the foo claim")
def test_e2_matches_the_golden_decision(replayed: Replayed) -> None:
    assert replayed.decisions["E2"] == _want()["E2"]
    assert replayed.fact_count == 10, "final graph must hold exactly 10 facts"
