"""Real Gemini calls: run with `make test-net`; skipped when no key is configured."""

import os

import pytest

from app.config import Settings
from app.llm.client import LLMClient

_key = Settings().gemini_api_key  # ambient env on purpose: this test needs a real key
_opted_in = os.environ.get("RUN_NETWORK_TESTS") == "1"  # a key in .env must not spend money
pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(not _key, reason="GEMINI_API_KEY is not set; live Gemini test skipped"),
    pytest.mark.skipif(not _opted_in, reason="live Gemini tests run only via `make test-net`"),
]


@pytest.mark.case("LLM-EMBED-DIM")
async def test_real_embedding_has_768_dims_and_second_call_is_cached(tmp_path):
    s = Settings(llm_cache_path=tmp_path / "c.jsonl")
    c = LLMClient(s)
    v = await c.embed("payments-api")
    assert len(v) == 768, "real embedding must be 768-dim"
    await c.embed("payments-api")
    assert c.network_calls == 1, "second embed is a cache hit"


@pytest.mark.case("LLM-EMBED-DIM")
async def test_real_generate_json_returns_object_with_boolean_ok(tmp_path):
    c = LLMClient(Settings(llm_cache_path=tmp_path / "c.jsonl"))
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    out = await c.generate_json("Reply with JSON only", "Return ok true", schema)
    assert isinstance(out["ok"], bool), "schema-constrained output has boolean 'ok'"
