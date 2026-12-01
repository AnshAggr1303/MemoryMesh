"""Episode -> validated claims (spec 2E, 1.3).

The model proposes; Python validates. A bad model answer costs one dropped claim, never a
corrupt graph: every claim is checked against the registry and the message text.
"""

import logging
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import ValidationError

from app.config import THRESHOLDS, Thresholds
from app.graph.convert import as_utc
from app.llm.client import LLMResponseError
from app.llm.prompts import EXTRACT_SYSTEM, build_extract_user, extract_schema
from app.models import Claim, DependencyRef, Episode, Precision, TimeBasis
from app.registry import Registry
from app.write.resolve import normalise_name
from app.write.timeparse import resolve_relative
from app.write.values import normalise

log = logging.getLogger("app.write.extract")


class JsonClient(Protocol):
    async def generate_json(
        self, system: str, user: str, schema: dict[str, Any]
    ) -> dict[str, Any]: ...


def _drop(reason: str, raw: Any) -> None:
    fields = raw if isinstance(raw, dict) else {}
    log.warning(
        "dropping claim: %s (predicate=%r, evidence=%r)",
        reason,
        fields.get("predicate"),
        fields.get("evidence"),
    )


def _date(value: Any) -> datetime | None:
    if value is None:
        return None
    return datetime.strptime(str(value), "%Y-%m-%d").replace(tzinfo=UTC)


def validate_claims(
    raw: list[dict[str, Any]], ep: Episode, registry: Registry, cfg: Thresholds = THRESHOLDS
) -> list[Claim]:
    """Spec 2E 'Python post-validation', in order. No I/O."""
    claims: list[Claim] = []
    seen: set[tuple[str, str, str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            _drop("not an object", item)
            continue
        # 1. Registry and a cheap hallucination check: the evidence must really be in the text.
        pred = registry.predicates.get(str(item.get("predicate")))
        if pred is None:
            _drop("predicate is not in the registry", item)
            continue
        evidence = item.get("evidence")
        if not isinstance(evidence, str) or evidence not in ep.text:
            _drop("evidence is not an exact span of the message", item)
            continue
        try:
            time_basis = TimeBasis(item["time_basis"])
            precision = Precision(item["precision"])
            valid_from = _date(item.get("valid_from"))
            valid_to = _date(item.get("valid_to"))
            subject, obj, context = item["subject"], item["object"], item["context"]
            confidence = float(item["extraction_confidence"])
            depends_on = [DependencyRef(**d) for d in item.get("depends_on") or []]
            if not (isinstance(subject, str) and subject.strip() and isinstance(obj, str)):
                raise ValueError("subject and object must be text")
        except (KeyError, ValueError, TypeError, ValidationError) as exc:
            _drop(f"unparseable ({type(exc).__name__}: {exc})", item)
            continue

        # 2. A relative time Python can resolve beats the model's date.
        if time_basis is TimeBasis.relative and (rel := resolve_relative(evidence, ep.occurred_at)):
            valid_from, precision = rel
        # 3. No time stated: true "by" the day the message was sent.
        if valid_from is None:
            at = as_utc(ep.occurred_at)
            valid_from = at.replace(hour=0, minute=0, second=0, microsecond=0)
            time_basis, precision = TimeBasis.implicit, Precision.day
        # 4. Clamp the self-reported confidence.
        confidence = min(max(confidence, cfg.EXTRACT_CONF_MIN), cfg.EXTRACT_CONF_MAX)
        # 5. Dedupe within the episode, on normalised subject and value.
        key = (
            normalise_name(subject),
            str(item["predicate"]),
            normalise(obj, pred.value_type),
            str(context),
        )
        if key in seen:
            continue
        seen.add(key)
        try:
            claims.append(
                Claim(
                    subject=subject.strip(),
                    predicate=str(item["predicate"]),
                    object=obj.strip(),
                    context=str(context),
                    valid_from=valid_from,
                    valid_to=valid_to,
                    time_basis=time_basis,
                    precision=precision,
                    extraction_confidence=confidence,
                    depends_on=depends_on,
                    evidence=evidence,
                )
            )
        except ValidationError as exc:
            _drop(f"invalid claim ({exc.error_count()} errors)", item)
    return claims


class LLMExtractor:
    """The real extractor: ask the model, then validate. Matches the worker's Extractor port."""

    def __init__(self, client: JsonClient, registry: Registry) -> None:
        self._client = client
        self._registry = registry

    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        answer = await self._client.generate_json(
            EXTRACT_SYSTEM,
            build_extract_user(ep, known_entities, self._registry),
            extract_schema(self._registry),
        )
        claims = answer.get("claims") if isinstance(answer, dict) else None
        if not isinstance(claims, list):
            raise LLMResponseError("model answer has no 'claims' list")
        return validate_claims(claims, ep, self._registry)
