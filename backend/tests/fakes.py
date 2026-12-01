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
