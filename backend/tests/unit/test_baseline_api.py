"""Task 8.6: POST /baseline/ask answers with the eval baseline and shows the snippets it used.

No DB: a tiny app mounts only the baseline router, with the state the real lifespan would set.
"""

from typing import Any

import evalpath  # noqa: F401
import pytest
from config import EvalConfig  # type: ignore[import-not-found]
from eval_helpers import reply
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import get_settings
from fakes import FakeJsonClient, HashEmbedder

QUESTION = "What Python does payments-api run?"
SNIPPET_KEYS = {"id", "source_name", "source_type", "trust", "occurred_at", "text"}


def _client(llm: Any) -> TestClient:
    from app.api import baseline  # fails until the router exists

    app = FastAPI()
    app.state.llm = llm
    app.state.embed = HashEmbedder()
    app.state.embed_query = HashEmbedder()
    app.include_router(baseline.router)
    return TestClient(app)


@pytest.mark.case("API-BASELINE-ASK")
def test_baseline_ask_returns_answer_and_the_snippets_it_used() -> None:
    llm = FakeJsonClient(reply("3.12.4", citations=["F1"]))
    r = _client(llm).post("/baseline/ask", json={"query": QUESTION})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer_value"] == "3.12.4", "the baseline's answer must be returned"
    assert body["snippets"], "the snippets the baseline used must be returned"
    assert all(set(s) >= SNIPPET_KEYS for s in body["snippets"]), "snippet fields missing"
    ids = [s["id"] for s in body["snippets"]]
    assert body["citations"] and set(body["citations"]) <= set(ids), "citations must be snippets"
    assert len(llm.calls) == 1, "exactly one answer call"


@pytest.mark.case("API-BASELINE-ASK")
def test_baseline_ask_rejects_a_body_without_query() -> None:
    r = _client(FakeJsonClient(reply())).post("/baseline/ask", json={})
    assert r.status_code == 422


@pytest.mark.case("API-BASELINE-SAME-CONFIG")
def test_baseline_runner_uses_the_shared_eval_config_object() -> None:
    from app.api import baseline

    cfg = baseline.shared_config()
    assert isinstance(cfg, EvalConfig)
    assert cfg is baseline.shared_config(), "one cached object, not a new config per call"
    expected = EvalConfig.from_settings(get_settings())
    assert (cfg.llm_model, cfg.embed_model, cfg.temperature, cfg.top_k, cfg.now) == (
        expected.llm_model,
        expected.embed_model,
        expected.temperature,
        expected.top_k,
        expected.now,
    ), "config must be the eval harness's EvalConfig.from_settings"


@pytest.mark.case("API-BASELINE-SAME-CONFIG")
def test_handler_hands_the_shared_config_to_the_baseline_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api import baseline

    seen: list[Any] = []
    real = baseline.BaselineRunner

    def spy(config: Any, *a: Any, **kw: Any) -> Any:
        seen.append(config)
        return real(config, *a, **kw)

    monkeypatch.setattr(baseline, "BaselineRunner", spy)
    r = _client(FakeJsonClient(reply())).post("/baseline/ask", json={"query": QUESTION})
    assert r.status_code == 200, r.text
    assert seen and all(c is baseline.shared_config() for c in seen), (
        "the handler must build the baseline from the one shared config object"
    )
