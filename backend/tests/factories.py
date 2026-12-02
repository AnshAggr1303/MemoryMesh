"""Small builders so tests don't repeat 2B's required fields."""

from datetime import UTC, datetime

from app.models import Claim, Episode, EpisodeIn, Fact, FactStatus, Precision, Predicate, TimeBasis


def utc(y: int, m: int, d: int, h: int = 0) -> datetime:
    return datetime(y, m, d, h, tzinfo=UTC)


def predicate(
    name: str = "runs_python", half_life_days: float | None = 90.0, **kw: object
) -> Predicate:
    base: dict[str, object] = {
        "name": name,
        "description": "test predicate",
        "cardinality": "single",
        "value_type": "version",
        "half_life_days": half_life_days,
    }
    return Predicate(**{**base, **kw})  # type: ignore[arg-type]


def fact(
    confidence: float = 0.90,
    last_confirmed_at: datetime | None = None,
    valid_to: datetime | None = None,
    **kw: object,
) -> Fact:
    t = last_confirmed_at or utc(2026, 3, 2)
    base: dict[str, object] = {
        "id": "f1",
        "entity_id": "e1",
        "predicate": "runs_python",
        "value": "Python 3.12",
        "value_norm": "3.12",
        "context": "prod",
        "valid_from": t,
        "valid_to": valid_to,
        "precision": Precision.day,
        "time_basis": TimeBasis.stated,
        "recorded_at": t,
        "confidence": confidence,
        "last_confirmed_at": t,
        "status": FactStatus.historical if valid_to else FactStatus.current,
        "text": "payments-api runs_python 3.12 (prod)",
    }
    return Fact(**{**base, **kw})  # type: ignore[arg-type]


def claim(object: str = "3.12", **kw: object) -> Claim:  # noqa: A002 - mirrors Claim.object
    base: dict[str, object] = {
        "subject": "payments-api",
        "predicate": "runs_python",
        "object": object,
        "context": "prod",
        "extraction_confidence": 1.0,
        "evidence": "evidence span",
    }
    return Claim(**{**base, **kw})  # type: ignore[arg-type]


def episode(
    source_name: str = "ops_chat",
    occurred_at: datetime | None = None,
    trust: float = 0.90,
    **kw: object,
) -> Episode:
    t = occurred_at or utc(2026, 3, 2)
    base: dict[str, object] = {
        "id": "ep1",
        "text": "episode text",
        "source_name": source_name,
        "source_type": source_name,
        "occurred_at": t,
        "ingested_at": t,
        "trust": trust,
        "content_hash": "h-" + source_name,
    }
    return Episode(**{**base, **kw})  # type: ignore[arg-type]


def node_props(model: object) -> dict[str, object]:
    """Model -> Neo4j property map (enums as plain strings), for seeding the graph directly."""
    from enum import Enum

    data = model.model_dump()  # type: ignore[attr-defined]
    return {k: (v.value if isinstance(v, Enum) else v) for k, v in data.items()}


def episode_in(
    text: str = "payments-api runs Python 3.10 in prod.",
    source_name: str = "payments-runbook",
    source_type: str = "runbook",
    occurred_at: datetime | None = None,
) -> EpisodeIn:
    """E1 of the seed by default; the add-API input."""
    return EpisodeIn(
        text=text,
        source_name=source_name,
        source_type=source_type,
        occurred_at=occurred_at or utc(2026, 1, 5),
    )


def candidate(
    fid: str = "f1",
    entity_name: str = "payments-api",
    sources: list[object] | None = None,
    **fact_kw: object,
) -> object:
    """A read-path Candidate around fact(id=fid, ...). Imported lazily: app.read is task 4.1."""
    from app.read.rank import Candidate

    return Candidate(fact=fact(id=fid, **fact_kw), entity_name=entity_name, sources=sources or [])  # type: ignore[arg-type]


def scored(
    fid: str = "f1",
    value: str = "3.12.4",
    context: str = "prod",
    entity_name: str = "payments-api",
    c_eff: float = 0.99,
    flags: list[str] | None = None,
    sources: list[object] | None = None,
    **fact_kw: object,
) -> object:
    """A ScoredFact around fact(id=fid, value=value, context=context). `flags` also set the
    matching fact fields (status disputed, needs_review) so either signal reads the same."""
    from app.models import ScoredFact

    flags = flags or []
    kw: dict[str, object] = {"id": fid, "value": value, "value_norm": value, "context": context}
    if "disputed" in flags:
        kw["status"] = "disputed"
    if "needs_review" in flags:
        kw["needs_review"] = True
    return ScoredFact(
        fact=fact(**{**kw, **fact_kw}),  # type: ignore[arg-type]
        entity_name=entity_name,
        score=0.5,
        effective_confidence=c_eff,
        sources=sources or [],  # type: ignore[arg-type]
        flags=flags,  # type: ignore[arg-type]
    )


def source_ref(name: str = "deploy_log", when: datetime | None = None) -> object:
    from app.models import EpisodeRef

    return EpisodeRef(
        id="ep-" + name,
        source_name=name,
        source_type=name,
        trust=0.9,
        occurred_at=when or utc(2026, 3, 2),
        text="episode text",
    )
