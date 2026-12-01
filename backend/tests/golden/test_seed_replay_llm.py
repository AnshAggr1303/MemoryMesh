"""Golden replay through the REAL pipeline (spec 3.3): LLMExtractor, CachingJudge(LLMJudge) and
client.embed answered from the recorded cache in seed/llm_cache.jsonl. Offline: no key, no fakes.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_seed_replay import _db, _rows, _wipe

from app.clock import FixedClock
from app.config import REPO_ROOT, Settings, get_settings
from app.main import create_app
from app.registry import load_registry
from seed_files import load_expected, load_timeline


@pytest.mark.integration
@pytest.mark.case("GOLD-REAL-LLM-REPLAY")
def test_seed_replay_through_recorded_llm_cache_matches_golden_decisions(
    neo4j_conn: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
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

    expected = load_expected()["decisions"]
    want = {k: list(zip(v["types"], v["rules"], strict=True)) for k, v in expected.items()}
    assert decisions == want, "real-pipeline decisions per seed episode differ from the golden ones"

    async def _count(driver: Any) -> int:
        got = await _rows(driver, "MATCH (f:Fact) RETURN count(f) AS n")
        return int(got[0]["n"])

    assert _db(neo4j_conn, _count) == 10, "final graph must hold exactly 10 facts"
