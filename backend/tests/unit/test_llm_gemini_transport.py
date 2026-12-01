"""GeminiTransport against a hand-written stub SDK client (no network)."""

from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import errors

from app.llm.client import LLMError, LLMResponseError, TransientLLMError
from app.llm.gemini import GeminiTransport

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


class StubModels:
    def __init__(self, gen: Any = None, emb: Any = None):
        self.gen, self.emb = gen, emb
        self.gen_kwargs: dict[str, Any] = {}
        self.emb_kwargs: dict[str, Any] = {}

    async def generate_content(self, **kw: Any) -> Any:
        self.gen_kwargs = kw
        if isinstance(self.gen, BaseException):
            raise self.gen
        return self.gen

    async def embed_content(self, **kw: Any) -> Any:
        self.emb_kwargs = kw
        if isinstance(self.emb, BaseException):
            raise self.emb
        return self.emb


def stub(models: StubModels) -> Any:
    return SimpleNamespace(aio=SimpleNamespace(models=models))


async def gen(models: StubModels) -> str:
    t = GeminiTransport("k", sdk_client=stub(models))
    return await t.generate(model="m", system="SYS", user="USR", schema=SCHEMA, temperature=0.0)


@pytest.mark.case("LLM-EMBED-DIM")
async def test_generate_passes_json_schema_system_and_zero_temperature_to_sdk():
    m = StubModels(gen=SimpleNamespace(text='{"ok": true}'))
    assert await gen(m) == '{"ok": true}'
    cfg = m.gen_kwargs["config"]
    assert m.gen_kwargs["model"] == "m" and m.gen_kwargs["contents"] == "USR"
    assert cfg.system_instruction == "SYS"
    assert cfg.response_mime_type == "application/json", "ask for JSON output"
    assert cfg.response_json_schema == SCHEMA, "extraction schema goes to the model (spec 2E)"
    assert cfg.temperature == 0.0, "temperature 0 (spec 1.8)"


@pytest.mark.case("LLM-EMBED-DIM")
async def test_embed_requests_output_dimensionality_and_returns_values():
    vals = [0.5] * 768
    m = StubModels(emb=SimpleNamespace(embeddings=[SimpleNamespace(values=vals)]))
    t = GeminiTransport("k", sdk_client=stub(m))
    assert await t.embed(model="e", text="payments-api", dim=768) == vals
    assert m.emb_kwargs["model"] == "e" and m.emb_kwargs["contents"] == "payments-api"
    assert m.emb_kwargs["config"].output_dimensionality == 768, "768-dim cosine (spec 2C)"


@pytest.mark.case("LLM-RETRY-TRANSIENT")
@pytest.mark.parametrize("code", [429, 500, 503])
async def test_rate_limit_and_server_errors_are_transient(code):
    with pytest.raises(TransientLLMError):
        await gen(StubModels(gen=errors.APIError(code, {})))


@pytest.mark.case("LLM-RETRY-TRANSIENT")
@pytest.mark.parametrize("exc", [TimeoutError(), TimeoutError()])
async def test_timeouts_are_transient(exc):
    with pytest.raises(TransientLLMError):
        await gen(StubModels(gen=exc))


@pytest.mark.case("LLM-NON-TRANSIENT-NOT-RETRIED")
@pytest.mark.parametrize("code", [400, 401, 403, 404])
async def test_other_api_errors_are_plain_llm_errors(code):
    with pytest.raises(LLMError) as ei:
        await gen(StubModels(gen=errors.APIError(code, {})))
    assert not isinstance(ei.value, TransientLLMError), f"{code} must not be retried"


@pytest.mark.case("LLM-RETRY-TRANSIENT")
async def test_embed_rate_limit_is_transient():
    t = GeminiTransport("k", sdk_client=stub(StubModels(emb=errors.APIError(429, {}))))
    with pytest.raises(TransientLLMError):
        await t.embed(model="e", text="x", dim=768)


@pytest.mark.case("LLM-BAD-JSON-NOT-CACHED")
@pytest.mark.parametrize("text", [None, ""])
async def test_empty_text_is_a_response_error(text):
    with pytest.raises(LLMResponseError):
        await gen(StubModels(gen=SimpleNamespace(text=text)))


@pytest.mark.case("LLM-ERRORS-REDACT-KEY")
async def test_api_key_is_redacted_from_sdk_error_messages():
    key = "SECRET-KEY-123"
    sdk_error = errors.APIError(400, {"error": {"message": f"bad request for key={key}"}})
    t = GeminiTransport(key, sdk_client=stub(StubModels(gen=sdk_error)))
    with pytest.raises(LLMError) as ei:
        await t.generate(model="m", system="s", user="u", schema=SCHEMA, temperature=0.0)
    assert key not in str(ei.value), "the key must never reach an error string"
    assert "<redacted>" in str(ei.value)
