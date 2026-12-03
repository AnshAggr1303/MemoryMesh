"""Pluggable embedder: a local sentence-transformers model by default, Gemini as an option.

Both providers return 768-d vectors, so the Neo4j vector indexes never change. Questions use the
query prompt and facts/entities the document prompt, because retrieval models are trained that way.
"""

import asyncio
import math
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Protocol

from app.config import DEFAULT_LOCAL_EMBED_MODEL, THRESHOLDS, Settings
from app.llm.client import LLMClient, LLMResponseError

PROVIDERS = ("local", "gemini")


class EmbedProviderError(ValueError):
    """EMBED_PROVIDER names no known implementation."""


class Embedder(Protocol):
    provider: str

    async def embed_query(self, text: str) -> list[float]: ...

    async def embed_document(self, text: str) -> list[float]: ...


def _unit(raw: Any, dim: int) -> list[float]:
    vec = [float(x) for x in raw]
    if len(vec) != dim:
        raise LLMResponseError(f"expected a {dim}-dim embedding, got {len(vec)}")
    norm = math.sqrt(sum(x * x for x in vec))
    # A zero vector has no direction; leave it alone rather than divide by zero.
    return [x / norm for x in vec] if norm > 0 else vec


# bge models are trained with this instruction on queries only; their ST config ships no prompts.
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class _SentenceModel:
    """Adds query/document prompts to a plain sentence-transformers model."""

    def __init__(self, model: Any, query_prefix: str) -> None:
        self._model, self._prefix = model, query_prefix

    def encode_query(self, text: str, **kw: Any) -> Any:
        return self._model.encode(self._prefix + text, **kw)

    def encode_document(self, text: str, **kw: Any) -> Any:
        return self._model.encode(text, **kw)


@lru_cache(maxsize=2)
def load_sentence_model(name: str) -> _SentenceModel:
    """One load per process and model name: weights are hundreds of MB."""
    from sentence_transformers import SentenceTransformer  # heavy import

    model = SentenceTransformer(name)
    prompts = getattr(model, "prompts", None) or {}
    if "query" in prompts:  # the model defines its own prompts (e.g. EmbeddingGemma)
        return model  # type: ignore[return-value]
    prefix = BGE_QUERY_PREFIX if "bge" in name.lower() else ""
    return _SentenceModel(model, prefix)


class LocalEmbedder:
    """A 768-d sentence-transformers model; no network once the weights are cached."""

    provider = "local"

    def __init__(
        self,
        model_name: str = DEFAULT_LOCAL_EMBED_MODEL,
        *,
        model_factory: Callable[[], Any] | None = None,
        dim: int = THRESHOLDS.EMBED_DIM,
    ) -> None:
        self._model_name = model_name
        self._factory = model_factory
        self._dim = dim
        self._model: Any = None
        self._lock = asyncio.Lock()

    def _load(self) -> Any:
        if self._model is None:  # lazy: importing torch and reading weights is slow
            if self._factory is not None:
                self._model = self._factory()
            else:
                self._model = load_sentence_model(self._model_name)
        return self._model

    async def _run(self, method: str, text: str) -> list[float]:
        def work() -> list[float]:
            model = self._load()
            raw = getattr(model, method)(text, normalize_embeddings=True)
            return _unit(raw, self._dim)  # re-normalise: cheap, and independent of the backend

        async with self._lock:  # the model is not thread-safe; also loads it once
            return await asyncio.to_thread(work)

    async def embed_query(self, text: str) -> list[float]:
        return await self._run("encode_query", text)

    async def embed_document(self, text: str) -> list[float]:
        return await self._run("encode_document", text)


class GeminiEmbedder:
    """Gemini embeddings through the shared, cached LLM client; no query/document split."""

    provider = "gemini"

    def __init__(self, client: LLMClient) -> None:
        self._client = client

    async def embed_query(self, text: str) -> list[float]:
        return await self._client.embed(text)

    async def embed_document(self, text: str) -> list[float]:
        return await self._client.embed(text)


def build_embedder(settings: Settings, client: LLMClient | None = None) -> Embedder:
    provider = settings.embed_provider
    if provider == "local":
        return LocalEmbedder(settings.embed_local_model)
    if provider == "gemini":
        return GeminiEmbedder(client or LLMClient(settings))
    raise EmbedProviderError(f"EMBED_PROVIDER must be one of {PROVIDERS}, got {provider!r}")
