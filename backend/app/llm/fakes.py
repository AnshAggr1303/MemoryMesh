"""Offline stand-ins for the LLM, selected by USE_FAKES=1. No network, no model."""

from typing import Any

from app.models import Claim, Episode, Predicate
from app.seed import load_claims, load_timeline


class SeedReplayExtractor:
    """Replays the hand-checked seed claims, found by episode id or by the seed episode's text."""

    def __init__(
        self, claims: dict[str, list[Claim]] | None = None, timeline: list[Episode] | None = None
    ) -> None:
        """No arguments: the seed. Pass a generated world's claims and episodes to replay that."""
        self._claims = claims if claims is not None else load_claims()
        self._by_text = {
            e.text: e.id for e in (timeline if timeline is not None else load_timeline())
        }

    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        key = ep.id if ep.id in self._claims else self._by_text.get(ep.text)
        if key is None:
            return []  # text the seed doesn't know: no claims, never invented
        return [c.model_copy(deep=True) for c in self._claims[key]]


class FakeJudge:
    """Never decides: low confidence maps to `unclear`, so the engine disputes (spec 2D)."""

    async def __call__(self, predicate: Predicate, old: str, new: str) -> dict[str, Any]:
        return {"relation": "different", "confidence": 0.0, "reason": "fake judge never decides"}
