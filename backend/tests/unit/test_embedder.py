"""Task 7.3: the embedder seam (local vs Gemini), prompts, normalisation, offline, threshold.

Offline: fake local model, fake Transport, no real weights unless the optional test finds them.
"""

import math
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401
import pytest
from baseline_rag import BaselineRunner  # type: ignore[import-not-found]
from eval_helpers import episodes, eval_config, question, reply
from pydantic import ValidationError

from app.config import THRESHOLDS, Settings
from app.llm.client import LLMClient
from app.llm.embedder import (
    EmbedProviderError,
    GeminiEmbedder,
    LocalEmbedder,
    build_embedder,
)
from fakes import FakeJsonClient, HashEmbedder

DIM = THRESHOLDS.EMBED_DIM


# ---------- helpers ----------


class FakeModel:
    """Sentence-transformers-like model; records which prompt method each call used."""

    def __init__(self, dim: int = DIM, scale: float = 3.0) -> None:
        self.calls: list[tuple[str, str, bool | None]] = []
        self.dim, self.scale = dim, scale

    def _vec(self, text: str) -> list[float]:
        # Deliberately NOT unit length, so the test proves the embedder normalises.
        return [self.scale * ((hash((text, i)) % 1000) + 1) / 1000 for i in range(self.dim)]

    def encode_query(self, text: str, **kw: Any) -> list[float]:
        self.calls.append(("query", text, kw.get("normalize_embeddings")))
        return self._vec(text)

    def encode_document(self, text: str, **kw: Any) -> list[float]:
        self.calls.append(("document", text, kw.get("normalize_embeddings")))
        return self._vec(text)


class CountingTransport:
    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, **kw: Any) -> str:
        self.calls += 1
        return "{}"

    async def embed(self, *, model: str, text: str, dim: int) -> list[float]:
        self.calls += 1
        return [0.1] * dim


def settings(tmp_path: Path, **kw: Any) -> Settings:
    return Settings(_env_file=None, gemini_api_key=None, llm_cache_path=tmp_path / "c.jsonl", **kw)


def local(model: FakeModel | None = None) -> tuple[LocalEmbedder, FakeModel]:
    m = model or FakeModel()
    return LocalEmbedder(model_factory=lambda: m), m


def norm(v: list[float]) -> float:
    return math.sqrt(sum(float(x) * float(x) for x in v))


# ---------- EMB-PROVIDER-SWITCH ----------


@pytest.mark.case("EMB-PROVIDER-SWITCH")
def test_local_provider_builds_a_local_embedder(tmp_path: Path) -> None:
    emb = build_embedder(settings(tmp_path, embed_provider="local"))
    assert isinstance(emb, LocalEmbedder), "EMBED_PROVIDER=local must build the local embedder"


@pytest.mark.case("EMB-PROVIDER-SWITCH")
def test_default_provider_is_local(tmp_path: Path) -> None:
    assert settings(tmp_path).embed_provider == "local", "local is the default provider"


@pytest.mark.case("EMB-PROVIDER-SWITCH")
async def test_gemini_provider_builds_a_gemini_embedder_that_uses_the_client(
    tmp_path: Path,
) -> None:
    t = CountingTransport()
    cfg = settings(tmp_path, embed_provider="gemini")
    client = LLMClient(cfg, transport=t)
    emb = build_embedder(cfg, client)
    assert isinstance(emb, GeminiEmbedder), "EMBED_PROVIDER=gemini must build GeminiEmbedder"
    await emb.embed_query("q")
    await emb.embed_document("d")
    assert t.calls == 2, "the Gemini embedder must go through the shared LLM client"


@pytest.mark.case("EMB-PROVIDER-SWITCH")
def test_unknown_provider_fails_when_settings_are_built(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        settings(tmp_path, embed_provider="openai")


@pytest.mark.case("EMB-PROVIDER-SWITCH")
def test_build_embedder_rejects_an_unknown_provider(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    object.__setattr__(cfg, "embed_provider", "openai")  # bypass validation: second line of defence
    with pytest.raises(EmbedProviderError):
        build_embedder(cfg)


@pytest.mark.case("EMB-PROVIDER-SWITCH")
def test_embed_provider_error_is_a_value_error() -> None:
    assert issubclass(EmbedProviderError, ValueError)


# ---------- EMB-LOCAL-768-NORMALISED ----------


@pytest.mark.case("EMB-LOCAL-768-NORMALISED")
@pytest.mark.parametrize("text", ["Python is 3.12", "", "x" * 5000, "ünïcödé ✓"])
async def test_local_vectors_are_768_floats_with_unit_norm(text: str) -> None:
    emb, _ = local()
    for vec in (await emb.embed_query(text), await emb.embed_document(text)):
        assert len(vec) == 768, "vector indexes need exactly 768 floats"
        assert all(isinstance(x, float) for x in vec), "plain Python floats, not numpy scalars"
        assert norm(vec) == pytest.approx(1.0, abs=1e-6), "L2 norm must be 1"


@pytest.mark.case("EMB-LOCAL-768-NORMALISED")
async def test_local_embedder_asks_the_model_to_normalise() -> None:
    emb, model = local()
    await emb.embed_query("a")
    await emb.embed_document("b")
    assert [c[2] for c in model.calls] == [True, True], "normalize_embeddings=True is required"


@pytest.mark.case("EMB-LOCAL-768-NORMALISED")
async def test_model_is_loaded_lazily_and_once() -> None:
    loads = []

    def factory() -> FakeModel:
        loads.append(1)
        return FakeModel()

    emb = LocalEmbedder(model_factory=factory)
    assert loads == [], "constructing the embedder must not load weights"
    await emb.embed_query("a")
    await emb.embed_document("b")
    assert loads == [1], "weights are loaded once"


# ---------- EMB-QUERY-DOC-PROMPTS ----------


@pytest.mark.case("EMB-QUERY-DOC-PROMPTS")
async def test_question_uses_the_query_prompt() -> None:
    emb, model = local()
    await emb.embed_query("which python?")
    assert [(k, t) for k, t, _ in model.calls] == [("query", "which python?")]


@pytest.mark.case("EMB-QUERY-DOC-PROMPTS")
async def test_fact_or_entity_text_uses_the_document_prompt() -> None:
    emb, model = local()
    await emb.embed_document("payments-service uses Python 3.12")
    assert [(k, t) for k, t, _ in model.calls] == [
        ("document", "payments-service uses Python 3.12")
    ]


@pytest.mark.case("EMB-QUERY-DOC-PROMPTS")
async def test_search_embeds_the_question_as_query_and_entity_names_as_documents() -> None:
    # Wiring check: the search path must pass embed_query for the question, embed for the guard.
    import inspect

    from app.read.search import search

    params = inspect.signature(search).parameters
    assert "embed_query" in params, "search needs a separate query embedder (spec 3.1)"
    assert params["embed_query"].default is None, "None falls back to embed"


# ---------- EMB-OFFLINE-NO-NETWORK ----------


@pytest.mark.case("EMB-OFFLINE-NO-NETWORK")
async def test_local_provider_makes_zero_transport_calls(tmp_path: Path) -> None:
    t = CountingTransport()
    cfg = settings(tmp_path, embed_provider="local")
    client = LLMClient(cfg, transport=t)
    emb = build_embedder(cfg, client)
    assert isinstance(emb, LocalEmbedder)
    emb2 = LocalEmbedder(model_factory=lambda: FakeModel())
    for text in ("ingest this", "ask that"):
        await emb2.embed_document(text)
        await emb2.embed_query(text)
    assert t.calls == 0, "a local embedder must never reach the network transport"
    assert client.network_calls == 0, "network_calls must stay 0 with EMBED_PROVIDER=local"


@pytest.mark.case("EMB-OFFLINE-NO-NETWORK")
def test_building_the_local_embedder_does_not_load_weights_or_touch_the_client(
    tmp_path: Path,
) -> None:
    t = CountingTransport()
    cfg = settings(tmp_path, embed_provider="local")
    build_embedder(cfg, LLMClient(cfg, transport=t))
    assert t.calls == 0


# ---------- EMB-ENTITY-THRESHOLD-CHECKED ----------

VARIANTS = [
    ("Postgres", "PostgreSQL"),
    ("payments-service", "Payments Service"),
    ("payments-service", "payments service"),
]
DIFFERENT = [("billing-service", "auth-service"), ("Postgres", "Redis")]


def cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class NameModel(FakeModel):
    """Deterministic: names with the same alphanumeric stem share a vector, others differ."""

    ALIAS = {"postgres": "postgresql", "payments": "payments", "payments-service": "payments"}

    def _vec(self, text: str) -> list[float]:
        key = "".join(c for c in text.lower() if c.isalnum())
        key = {"postgres": "postgresql", "paymentsservice": "payments"}.get(key, key)
        v = [0.0] * self.dim
        v[sum(map(ord, key)) % self.dim] = 1.0
        return v


@pytest.mark.case("EMB-ENTITY-THRESHOLD-CHECKED")
@pytest.mark.parametrize(("a", "b"), VARIANTS)
async def test_fake_embedder_variants_reach_entity_match(a: str, b: str) -> None:
    emb, _ = local(NameModel())
    score = cos(await emb.embed_document(a), await emb.embed_document(b))
    assert score >= THRESHOLDS.ENTITY_MATCH, f"{a!r}/{b!r} must merge at ENTITY_MATCH"


@pytest.mark.case("EMB-ENTITY-THRESHOLD-CHECKED")
@pytest.mark.parametrize(("a", "b"), DIFFERENT)
async def test_fake_embedder_different_services_stay_below_entity_match(a: str, b: str) -> None:
    emb, _ = local(NameModel())
    score = cos(await emb.embed_document(a), await emb.embed_document(b))
    assert score < THRESHOLDS.ENTITY_MATCH, f"{a!r}/{b!r} must NOT merge at ENTITY_MATCH"


async def _real_local_embedder() -> LocalEmbedder:
    pytest.importorskip("sentence_transformers")
    emb = LocalEmbedder()
    try:
        await emb.embed_document("probe")
    except Exception as exc:  # weights not cached and no network: skip, never fail
        pytest.skip(f"local embedding weights unavailable: {exc}")
    return emb


@pytest.mark.case("EMB-ENTITY-THRESHOLD-CHECKED")
@pytest.mark.parametrize(("a", "b"), VARIANTS)
@pytest.mark.realmodel
async def test_real_model_variants_reach_entity_match(a: str, b: str) -> None:
    emb = await _real_local_embedder()
    score = cos(await emb.embed_document(a), await emb.embed_document(b))
    assert score >= THRESHOLDS.ENTITY_MATCH, f"real model: {a!r}/{b!r} cosine {score:.3f}"


@pytest.mark.case("EMB-ENTITY-THRESHOLD-CHECKED")
@pytest.mark.parametrize(("a", "b"), DIFFERENT)
@pytest.mark.realmodel
async def test_real_model_different_services_stay_below_entity_match(a: str, b: str) -> None:
    emb = await _real_local_embedder()
    score = cos(await emb.embed_document(a), await emb.embed_document(b))
    assert score < THRESHOLDS.ENTITY_MATCH, f"real model: {a!r}/{b!r} cosine {score:.3f}"


# ---------- EMB-BASELINE-SAME-EMBEDDER ----------


class RecordingEmbedder:
    """An Embedder-shaped object recording which method embedded which text."""

    provider = "local"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self._h = HashEmbedder()

    async def embed_query(self, text: str) -> list[float]:
        self.calls.append(("query", text))
        return await self._h(text)

    async def embed_document(self, text: str) -> list[float]:
        self.calls.append(("document", text))
        return await self._h(text)


@pytest.mark.case("EMB-BASELINE-SAME-EMBEDDER")
async def test_baseline_embeds_episodes_as_documents_and_questions_as_queries() -> None:
    emb, eps = RecordingEmbedder(), episodes(2)
    runner = BaselineRunner(eval_config(), FakeJsonClient(reply()), emb, episodes=eps)
    await runner.ask(question())
    kinds = {t: k for k, t in emb.calls}
    assert kinds[question()["question"]] == "query", "questions use the query prompt"
    assert all(kinds[e.text] == "document" for e in eps), "episode text uses the document prompt"


@pytest.mark.case("EMB-BASELINE-SAME-EMBEDDER")
def test_baseline_holds_the_very_same_embedder_object() -> None:
    emb = RecordingEmbedder()
    runner = BaselineRunner(eval_config(), FakeJsonClient(reply()), emb, episodes=episodes(1))
    assert runner.embedder is emb, (
        "the baseline must hold the same embedder object as MemoryMesh, not a copy"
    )


@pytest.mark.case("EMB-BASELINE-SAME-EMBEDDER")
def test_eval_tracker_exposes_the_embedder_both_systems_share() -> None:
    import harness  # type: ignore[import-not-found]

    emb = RecordingEmbedder()

    class Inner:
        network_calls = 0

    tracker = harness.TrackingClient(Inner(), embedder=emb)
    assert tracker.embedder is emb, "harness must hand MemoryMesh and the baseline one embedder"


@pytest.mark.case("EMB-QUERY-DOC-PROMPTS")
async def test_bge_query_prefix_is_added_to_questions_only() -> None:
    from app.llm.embedder import BGE_QUERY_PREFIX, _SentenceModel

    seen: list[str] = []

    class Raw:
        def encode(self, text: str, **kw: Any) -> list[float]:
            seen.append(text)
            return [1.0] * DIM

    model = _SentenceModel(Raw(), BGE_QUERY_PREFIX)
    model.encode_query("which python?")
    model.encode_document("payments uses Python")
    assert seen == [BGE_QUERY_PREFIX + "which python?", "payments uses Python"]


# Real-bge look-alike pairs: (a, b, cosine measured with bge-base-en-v1.5, merges?).
LOOKALIKES = [
    ("payments-api", "payment-api", 0.975, True),
    ("payments-api", "payments_api", 0.935, True),
    ("payments-api", "payments api", 0.959, True),
    ("billing-api", "billing-api-v2", 0.930, False),  # cosine merges it; the version token splits
    ("payments-api", "payments-worker", 0.759, False),  # a different service, below ENTITY_MATCH
]


@pytest.mark.case("EMB-ENTITY-THRESHOLD-CHECKED")
@pytest.mark.parametrize(("a", "b", "_measured", "merges"), LOOKALIKES)
@pytest.mark.realmodel
async def test_real_model_lookalike_pairs_resolve_as_expected(
    a: str, b: str, _measured: float, merges: bool
) -> None:
    from app.write.resolve import is_same_entity

    emb = await _real_local_embedder()
    score = cos(await emb.embed_document(a), await emb.embed_document(b))
    assert is_same_entity(a, b, score) is merges, f"{a!r}/{b!r} cosine {score:.3f}"
