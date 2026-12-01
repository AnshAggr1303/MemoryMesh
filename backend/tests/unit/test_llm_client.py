"""LLMClient: disk cache, key handling, retry, validation (spec 1.8, 2A). Offline only."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.config import DEFAULT_EMBED_MODEL, DEFAULT_LLM_MODEL, THRESHOLDS, Settings
from app.llm.client import (
    LLMClient,
    LLMError,
    LLMKeyMissingError,
    LLMResponseError,
    TransientLLMError,
)

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
OK_TEXT = '{"ok": true}'


class FakeTransport:
    """Counts calls; each call pops the next scripted outcome (value or exception)."""

    def __init__(self, generate: list[Any] | None = None, embed: list[Any] | None = None):
        self.gen_script = list(generate if generate is not None else [OK_TEXT])
        self.emb_script = list(embed if embed is not None else [[0.1] * 768])
        self.calls = 0
        self.delay = 0.0

    def _next(self, script: list[Any]) -> Any:
        item = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(item, BaseException):
            raise item
        return item

    async def generate(
        self, *, model: str, system: str, user: str, schema: dict, temperature: float
    ) -> str:
        self.calls += 1
        await asyncio.sleep(self.delay)
        return self._next(self.gen_script)

    async def embed(self, *, model: str, text: str, dim: int) -> list[float]:
        self.calls += 1
        await asyncio.sleep(self.delay)
        return self._next(self.emb_script)


def make_settings(tmp_path: Path, **kw: Any) -> Settings:
    kw.setdefault("gemini_api_key", None)
    return Settings(_env_file=None, llm_cache_path=tmp_path / "c.jsonl", **kw)


def make_client(
    tmp_path: Path, transport: Any = None, sleeps: list[float] | None = None, **kw: Any
) -> LLMClient:
    async def sleep(s: float) -> None:
        if sleeps is not None:
            sleeps.append(s)

    return LLMClient(make_settings(tmp_path, **kw), transport=transport, sleep=sleep)


# ---- LLM-CACHE-HIT ----
@pytest.mark.case("LLM-CACHE-HIT")
async def test_same_generate_prompt_is_served_from_cache_with_one_network_call(tmp_path):
    t = FakeTransport()
    c = make_client(tmp_path, t)
    first = await c.generate_json("sys", "user", SCHEMA)
    second = await c.generate_json("sys", "user", SCHEMA)
    assert first == second == {"ok": True}, "cached answer equals the original"
    assert t.calls == 1 and c.network_calls == 1, "second identical prompt must not hit the network"


@pytest.mark.case("LLM-CACHE-HIT")
async def test_new_client_without_key_replays_generate_from_cache_file(tmp_path):
    await make_client(tmp_path, FakeTransport()).generate_json("sys", "user", SCHEMA)
    offline = make_client(tmp_path)  # no key, no transport
    assert await offline.generate_json("sys", "user", SCHEMA) == {"ok": True}
    assert offline.network_calls == 0, "offline replay must make 0 network calls"


@pytest.mark.case("LLM-CACHE-HIT")
async def test_embed_is_cached_and_replays_offline_from_new_client(tmp_path):
    t = FakeTransport()
    c = make_client(tmp_path, t)
    v1 = await c.embed("payments-api")
    v2 = await c.embed("payments-api")
    assert v1 == v2 and t.calls == 1, "same embed text is served from cache"
    offline = make_client(tmp_path)
    assert await offline.embed("payments-api") == v1
    assert offline.network_calls == 0, "offline embed replay must make 0 network calls"


# ---- LLM-EMBED-DIM ----
@pytest.mark.case("LLM-EMBED-DIM")
async def test_embed_returns_768_dim_vector(tmp_path):
    vec = await make_client(tmp_path, FakeTransport()).embed("payments-api")
    assert len(vec) == THRESHOLDS.EMBED_DIM == 768, "embeddings are 768-dim (spec 2C)"


@pytest.mark.case("LLM-EMBED-DIM")
async def test_embedding_of_wrong_length_is_rejected_and_not_cached(tmp_path):
    t = FakeTransport(embed=[[0.1] * 767])
    c = make_client(tmp_path, t)
    with pytest.raises(LLMResponseError):
        await c.embed("payments-api")
    cache = tmp_path / "c.jsonl"
    assert not cache.exists() or cache.read_text().strip() == "", "bad vector must not be cached"
    with pytest.raises(LLMResponseError):
        await c.embed("payments-api")
    assert t.calls == 2, "a rejected embedding is asked again, not served from cache"


# ---- LLM-NO-KEY-CLEAR-ERROR ----
@pytest.mark.case("LLM-NO-KEY-CLEAR-ERROR")
async def test_uncached_generate_without_key_raises_clear_key_missing_error(tmp_path):
    c = make_client(tmp_path)
    with pytest.raises(LLMKeyMissingError) as ei:
        await c.generate_json("sys", "user", SCHEMA)
    msg = str(ei.value)
    assert "GEMINI_API_KEY" in msg, "message must name the env var to set"
    assert "\n" not in msg.strip() and "Traceback" not in msg, "one readable sentence"
    assert c.network_calls == 0, "must fail before any network attempt"


@pytest.mark.case("LLM-NO-KEY-CLEAR-ERROR")
async def test_uncached_embed_without_key_raises_key_missing_error(tmp_path):
    with pytest.raises(LLMKeyMissingError, match="GEMINI_API_KEY"):
        await make_client(tmp_path).embed("x")


@pytest.mark.case("LLM-NO-KEY-CLEAR-ERROR")
async def test_key_missing_error_is_an_llm_error():
    assert issubclass(LLMKeyMissingError, LLMError), "callers catch LLMError once"


@pytest.mark.case("LLM-NO-KEY-CLEAR-ERROR")
async def test_cached_prompt_still_works_without_key(tmp_path):
    await make_client(tmp_path, FakeTransport()).generate_json("sys", "cached", SCHEMA)
    keyless = make_client(tmp_path)
    assert await keyless.generate_json("sys", "cached", SCHEMA) == {"ok": True}, (
        "cache needs no key"
    )
    with pytest.raises(LLMKeyMissingError):
        await keyless.generate_json("sys", "uncached", SCHEMA)


# ---- proposed new cases ----
@pytest.mark.case("LLM-RETRY-TRANSIENT")
async def test_transient_errors_are_retried_with_doubling_backoff_then_cached(tmp_path):
    err = TransientLLMError("429")
    t = FakeTransport(generate=[err, err, OK_TEXT])
    sleeps: list[float] = []
    c = make_client(tmp_path, t, sleeps)
    assert await c.generate_json("s", "u", SCHEMA) == {"ok": True}
    assert t.calls == 3 and c.network_calls == 3, "2 failures + 1 success = 3 attempts"
    assert sleeps == [0.5, 1.0], "backoff is LLM_BACKOFF_S * 2**attempt_index"
    await c.generate_json("s", "u", SCHEMA)
    assert t.calls == 3, "success after retries is cached"


@pytest.mark.case("LLM-RETRY-EXHAUSTED")
async def test_exhausted_retries_raise_plain_llm_error_with_last_message(tmp_path):
    t = FakeTransport(generate=[TransientLLMError("boom-503")])
    c = make_client(tmp_path, t)
    with pytest.raises(LLMError) as ei:
        await c.generate_json("s", "u", SCHEMA)
    assert not isinstance(ei.value, TransientLLMError), "exhaustion is final, not retryable"
    assert "boom-503" in str(ei.value), "message carries the last error"
    assert t.calls == THRESHOLDS.LLM_MAX_ATTEMPTS == 3, "LLM_MAX_ATTEMPTS total attempts"


@pytest.mark.case("LLM-NON-TRANSIENT-NOT-RETRIED")
async def test_non_transient_transport_exception_is_wrapped_without_retry(tmp_path):
    t = FakeTransport(generate=[ValueError("bad request")])
    sleeps: list[float] = []
    c = make_client(tmp_path, t, sleeps)
    with pytest.raises(LLMError) as ei:
        await c.generate_json("s", "u", SCHEMA)
    assert not isinstance(ei.value, TransientLLMError)
    assert t.calls == 1 and sleeps == [], "only TransientLLMError is retried"


@pytest.mark.case("LLM-BAD-JSON-NOT-CACHED")
@pytest.mark.parametrize("text", ["not json {", "[1, 2]", '"str"'])
async def test_invalid_or_non_object_json_raises_response_error_and_is_not_cached(tmp_path, text):
    t = FakeTransport(generate=[text])
    c = make_client(tmp_path, t)
    with pytest.raises(LLMResponseError):
        await c.generate_json("s", "u", SCHEMA)
    with pytest.raises(LLMResponseError):
        await c.generate_json("s", "u", SCHEMA)
    assert t.calls == 2, "an unusable answer must not be cached"


@pytest.mark.case("LLM-CACHE-KEY-SENSITIVE")
@pytest.mark.parametrize(
    ("a", "b"),
    [
        (("sys", "u", SCHEMA), ("sys2", "u", SCHEMA)),
        (("sys", "u", SCHEMA), ("sys", "u2", SCHEMA)),
        (("sys", "u", SCHEMA), ("sys", "u", {"type": "object"})),
    ],
    ids=["system", "user", "schema"],
)
async def test_changing_system_user_or_schema_misses_the_cache(tmp_path, a, b):
    t = FakeTransport()
    c = make_client(tmp_path, t)
    await c.generate_json(*a)
    await c.generate_json(*b)
    assert t.calls == 2, "cache key must include system, user and schema"


@pytest.mark.case("LLM-CACHE-KEY-SENSITIVE")
async def test_changing_model_misses_the_cache(tmp_path):
    t = FakeTransport()
    await make_client(tmp_path, t, llm_model="m-a").generate_json("s", "u", SCHEMA)
    await make_client(tmp_path, t, llm_model="m-b").generate_json("s", "u", SCHEMA)
    assert t.calls == 2, "cache key must include the model"


@pytest.mark.case("LLM-CACHE-KEY-SENSITIVE")
async def test_schema_key_order_does_not_change_the_cache_key(tmp_path):
    t = FakeTransport()
    c = make_client(tmp_path, t)
    await c.generate_json("s", "u", {"a": 1, "b": 2})
    await c.generate_json("s", "u", {"b": 2, "a": 1})
    assert t.calls == 1, "key uses canonical (sorted) JSON"


@pytest.mark.case("LLM-CACHE-SINGLE-FLIGHT")
async def test_five_concurrent_identical_calls_make_one_transport_call(tmp_path):
    t = FakeTransport()
    t.delay = 0.01
    c = make_client(tmp_path, t)
    out = await asyncio.gather(*[c.generate_json("s", "u", SCHEMA) for _ in range(5)])
    assert all(o == {"ok": True} for o in out)
    assert t.calls == 1, "identical in-flight calls share one request"


@pytest.mark.case("LLM-CACHE-CORRUPT-LINE-SKIPPED")
async def test_corrupt_and_blank_cache_lines_are_skipped(tmp_path):
    await make_client(tmp_path, FakeTransport()).generate_json("s", "u", SCHEMA)
    path = tmp_path / "c.jsonl"
    good = path.read_text()
    path.write_text("{not json\n\n   \n" + good + "garbage\n")
    offline = make_client(tmp_path)
    assert await offline.generate_json("s", "u", SCHEMA) == {"ok": True}
    assert offline.network_calls == 0, "valid line still served despite corrupt neighbours"


@pytest.mark.case("LLM-CACHE-CORRUPT-LINE-SKIPPED")
async def test_cache_file_and_parent_dirs_are_created_on_first_write(tmp_path):
    s = Settings(
        _env_file=None, gemini_api_key=None, llm_cache_path=tmp_path / "a" / "b" / "c.jsonl"
    )
    c = LLMClient(s, transport=FakeTransport())
    await c.generate_json("s", "u", SCHEMA)
    lines = [ln for ln in s.llm_cache_path.read_text().splitlines() if ln.strip()]
    assert len(lines) == 1 and json.loads(lines[0]), "one JSON line per answered prompt"


@pytest.mark.case("LLM-SETTINGS-EMPTY-STRINGS")
def test_empty_string_settings_fall_back_to_none_and_defaults(tmp_path):
    s = Settings(
        _env_file=None,
        gemini_api_key="",
        llm_model="",
        embed_model="",
        llm_cache_path=tmp_path / "c.jsonl",
    )
    assert s.gemini_api_key is None, "empty key means not set"
    assert s.llm_model == DEFAULT_LLM_MODEL, "empty model means default"
    assert s.embed_model == DEFAULT_EMBED_MODEL, "empty embed model means default"
    assert DEFAULT_LLM_MODEL and DEFAULT_EMBED_MODEL, "defaults are never blank"


@pytest.mark.case("LLM-SETTINGS-EMPTY-STRINGS")
def test_llm_thresholds_have_spec_values():
    c = THRESHOLDS
    assert (c.LLM_TEMPERATURE, c.LLM_MAX_ATTEMPTS, c.LLM_BACKOFF_S) == (0.0, 3, 0.5)
    assert (c.EMBED_DIM, c.LLM_TIMEOUT_S) == (768, 60.0)


@pytest.mark.case("LLM-CACHE-SINGLE-FLIGHT-FOLLOWER-CANCELLED")
async def test_cancelling_a_follower_does_not_break_the_leader(tmp_path):
    t = FakeTransport()
    t.delay = 0.05
    c = make_client(tmp_path, t)
    leader = asyncio.create_task(c.generate_json("s", "u", SCHEMA))
    await asyncio.sleep(0.01)
    follower = asyncio.create_task(c.generate_json("s", "u", SCHEMA))
    await asyncio.sleep(0.01)
    follower.cancel()
    assert await leader == {"ok": True}, "the leader must not inherit the follower's cancel"
    with pytest.raises(asyncio.CancelledError):
        await follower
    assert t.calls == 1, "still one request, and the answer was cached"
    assert await c.generate_json("s", "u", SCHEMA) == {"ok": True} and t.calls == 1


@pytest.mark.case("LLM-CACHE-SINGLE-FLIGHT-LEADER-CANCELLED")
async def test_cancelling_the_leader_does_not_cancel_followers(tmp_path):
    t = FakeTransport()
    t.delay = 0.05
    c = make_client(tmp_path, t)
    leader = asyncio.create_task(c.generate_json("s", "u", SCHEMA))
    await asyncio.sleep(0.01)
    follower = asyncio.create_task(c.generate_json("s", "u", SCHEMA))
    await asyncio.sleep(0.01)
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    assert await follower == {"ok": True}, "the follower takes over as the new leader"
    assert t.calls == 2, "the cancelled request, then the follower's own"


@pytest.mark.case("LLM-CACHE-PARTIAL-LINE-APPEND")
async def test_new_row_after_a_partial_last_line_is_still_readable(tmp_path):
    path = tmp_path / "c.jsonl"
    path.write_text('{"key": "a", "kind": "x", "model": "m", "response": 1}\n{"key": "b", "resp')
    await make_client(tmp_path, FakeTransport()).generate_json("s", "u", SCHEMA)
    offline = make_client(tmp_path)  # a fresh load of the file
    assert await offline.generate_json("s", "u", SCHEMA) == {"ok": True}
    assert offline.network_calls == 0, "the row written after the partial line must survive"


@pytest.mark.case("LLM-ERRORS-REDACT-KEY")
async def test_unknown_transport_errors_do_not_leak_the_key(tmp_path):
    key = "SECRET-KEY-123"
    t = FakeTransport(generate=[ValueError(f"connection failed for key={key}")])
    c = make_client(tmp_path, t, gemini_api_key=key)
    with pytest.raises(LLMError) as ei:
        await c.generate_json("s", "u", SCHEMA)
    assert key not in str(ei.value) and "<redacted>" in str(ei.value)
