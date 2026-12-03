"""Fakes for LLM-facing ports. No network, no model."""

from typing import Any

from app.models import Claim, Episode, Predicate


class FakeJudge:
    """Returns a canned verdict and counts calls; optionally raises."""

    def __init__(
        self,
        verdict: dict[str, Any] | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.verdict = verdict or {"relation": "same", "confidence": 0.92, "reason": "canned"}
        self.exc = exc
        self.calls = 0
        self.args: list[tuple[str, str]] = []

    async def __call__(self, predicate: Predicate, old: str, new: str) -> dict[str, Any]:
        self.calls += 1
        self.args.append((old, new))
        if self.exc is not None:
            raise self.exc
        return self.verdict


class FakeExtractor:
    """Replays the hand-checked claims of seed/seed_claims.yaml; no LLM."""

    def __init__(self) -> None:
        from seed_files import load_claims  # local: keeps fakes importable without the seed

        self._claims = load_claims()

    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        # An unknown episode is a test bug, so fail loudly. Copies keep tests independent.
        return [c.model_copy(deep=True) for c in self._claims[ep.id]]


class ScriptedExtractor:
    """Returns the claims registered for an episode's exact text; for multi-episode flows."""

    def __init__(self, script: dict[str, list[Claim]]) -> None:
        self.script = script

    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        return [c.model_copy(deep=True) for c in self.script[ep.text]]


class FakeJsonClient:
    """Stands in for the LLM's generate_json: returns a canned answer or raises. Counts calls."""

    def __init__(self, answer: Any = None, exc: Exception | None = None) -> None:
        self.answer = answer
        self.exc = exc
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        self.calls.append((system, user, schema))
        if self.exc is not None:
            raise self.exc
        return self.answer


class HashEmbedder:
    """Offline 768-dim embedder: a normalised bag of hashed word tokens, so shared words give a
    positive cosine. `fail_on` makes it raise for texts containing that substring."""

    DIM = 768

    def __init__(self, fail_on: str | None = None, fail_all: bool = False) -> None:
        self.fail_on = fail_on
        self.fail_all = fail_all
        self.calls: list[str] = []

    async def __call__(self, text: str) -> list[float]:
        import hashlib
        import math
        import re

        self.calls.append(text)
        if self.fail_all or (self.fail_on is not None and self.fail_on in text):
            raise RuntimeError("embedder down")
        v = [0.0] * self.DIM
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            v[int(hashlib.sha256(tok.encode()).hexdigest(), 16) % self.DIM] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        if norm == 1.0 and not any(v):
            v[0] = 1.0  # never a zero vector: cosine is undefined for it
        return [x / norm for x in v]

    async def embed_query(self, text: str) -> list[float]:
        return await self(text)

    embed_document = embed_query
