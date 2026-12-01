"""Small builders so tests don't repeat 2B's required fields."""

from datetime import UTC, datetime

from app.models import Fact, FactStatus, Precision, Predicate, TimeBasis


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
