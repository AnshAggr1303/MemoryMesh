"""POST /memory/add and GET /memory/episodes/{id} (spec 1.5, 1.8)."""

import asyncio
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from app.models import Claim, Episode
from factories import claim, episode_in
from fakes import HashEmbedder


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


def _body(**kw: Any) -> dict[str, Any]:
    return episode_in(**kw).model_dump(mode="json")


class GatedExtractor:
    """Blocks inside extract_claims until `gate` is set, without blocking the app loop."""

    def __init__(self) -> None:
        self.gate = threading.Event()

    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        while not self.gate.is_set():
            await asyncio.sleep(0.01)
        return [claim("3.10")]


class FailingExtractor:
    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        raise RuntimeError("boom from extractor")


def _poll(c: TestClient, eid: str, want: set[str], timeout: float = 10.0) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while True:
        r = c.get(f"/memory/episodes/{eid}")
        assert r.status_code == 200
        if r.json()["status"] in want or time.monotonic() > end:
            return r.json()
        time.sleep(0.02)


@pytest.mark.integration
@pytest.mark.case("API-ADD-WAIT")
def test_add_with_wait_returns_done_with_one_new_decision(
    use_fakes: None, clean_graph: None
) -> None:
    with TestClient(create_app()) as c:
        r = c.post("/memory/add?wait=true", json=_body())
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "done", "wait=true must block until the episode is done"
    assert len(out["decisions"]) == 1, "E1 yields exactly one decision"
    assert out["decisions"][0]["type"] == "NEW"
    assert out["decisions"][0]["rule_id"] == "R0"


@pytest.mark.integration
@pytest.mark.case("DB-INGEST-IDEMPOTENT")
def test_adding_same_episode_twice_via_api_gives_same_id_and_one_decision(
    use_fakes: None, clean_graph: None
) -> None:
    with TestClient(create_app()) as c:
        r1 = c.post("/memory/add?wait=true", json=_body())
        r2 = c.post("/memory/add?wait=true", json=_body())
    assert r1.json()["created"] is True
    assert r2.json()["created"] is False, "duplicate add must report created=false"
    assert r2.json()["episode_id"] == r1.json()["episode_id"], "idempotent ingest: same id"
    assert len(r2.json()["decisions"]) == 1, "idempotent ingest: no new decisions"


@pytest.mark.integration
@pytest.mark.case("API-EPISODE-STATUS")
def test_episode_status_moves_pending_to_processing_to_done(clean_graph: None) -> None:
    ext = GatedExtractor()
    # A fake embedder: without USE_FAKES the app would load the real local model (~9 s), which
    # ate the poll deadline.
    with TestClient(create_app(extractor=ext, embed=HashEmbedder())) as c:
        r = c.post("/memory/add", json=_body())
        assert r.status_code == 200
        eid = r.json()["episode_id"]
        assert r.json()["status"] in {"pending", "processing"}, "add without wait returns early"
        seen = _poll(c, eid, {"processing", "done", "failed"})
        assert seen["status"] == "processing", "worker picked it up but the gate holds it"
        ext.gate.set()
        final = _poll(c, eid, {"done", "failed"})
    assert final["status"] == "done"
    assert len(final["decisions"]) == 1


@pytest.mark.integration
@pytest.mark.case("API-EPISODE-STATUS")
def test_failing_extractor_ends_failed_with_error_message(clean_graph: None) -> None:
    with TestClient(create_app(extractor=FailingExtractor())) as c:
        eid = c.post("/memory/add", json=_body()).json()["episode_id"]
        final = _poll(c, eid, {"done", "failed"})
    assert final["status"] == "failed"
    assert final["error"], "a failed episode must carry a non-empty error string"


@pytest.mark.integration
@pytest.mark.case("API-EPISODE-STATUS")
def test_unknown_episode_id_is_404(clean_graph: None) -> None:
    with TestClient(create_app(extractor=FailingExtractor())) as c:
        assert c.get("/memory/episodes/does-not-exist").status_code == 404


@pytest.mark.integration
@pytest.mark.case("API-ADD-503-NO-EXTRACTOR")
def test_add_without_any_extractor_is_503_and_stores_nothing(
    clean_graph: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("USE_FAKES", raising=False)
    # A key in the repo-root .env would wire in the real LLM: this test means "no extractor".
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()
    try:
        with TestClient(create_app()) as c:
            r = c.post("/memory/add", json=_body())
            assert r.status_code == 503
            assert "USE_FAKES" in r.json()["detail"], "the message must say how to fix it"
    finally:
        get_settings.cache_clear()


class UnknownPredicateExtractor:
    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        return [claim("3.10", predicate="runs_cobol")]


@pytest.mark.integration
@pytest.mark.case("API-ADD-UNKNOWN-PREDICATE-FAILS")
def test_claim_with_unknown_predicate_fails_the_episode_and_writes_no_fact(
    clean_graph: None, run_db: Any
) -> None:
    with TestClient(create_app(extractor=UnknownPredicateExtractor())) as c:
        r = c.post("/memory/add?wait=true", json=_body())
    out = r.json()
    assert out["status"] == "failed"
    assert "unknown predicate" in out["error"]

    async def count(driver: Any) -> int:
        async with driver.session() as s:
            res = await s.run("MATCH (f:Fact) RETURN count(f) AS n")
            return int((await res.single())["n"])

    assert run_db(count) == 0, "an invalid claim must not reach the graph"


@pytest.mark.integration
@pytest.mark.case("EXT-WIRING-USES-LLM-WHEN-KEYED")
def test_app_uses_the_llm_extractor_when_a_key_is_configured(
    clean_graph: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.write.extract import LLMExtractor

    monkeypatch.delenv("USE_FAKES", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key-never-sent")  # startup makes no call
    get_settings.cache_clear()
    try:
        with TestClient(create_app()) as c:
            assert isinstance(c.app.state.worker.extractor, LLMExtractor)
        monkeypatch.setenv("USE_FAKES", "1")  # fakes win over a configured key
        get_settings.cache_clear()
        with TestClient(create_app()) as c:
            assert not isinstance(c.app.state.worker.extractor, LLMExtractor)
    finally:
        get_settings.cache_clear()
