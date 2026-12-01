"""Fakes for LLM-facing ports. No network, no model."""

from typing import Any

from app.models import Predicate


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
