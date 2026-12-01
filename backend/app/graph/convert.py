"""Neo4j values to plain Python: its temporal types become UTC-offset datetimes."""

from datetime import UTC, datetime
from typing import Any

from neo4j.time import DateTime


def as_utc(value: datetime) -> datetime:
    """A datetime as UTC with a fixed offset. A naive one is taken as UTC, never as the server's
    local time: `astimezone` on a naive value would silently shift it by the local offset."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def to_native(value: Any) -> Any:
    if isinstance(value, DateTime):
        # Always a fixed UTC offset, never a zone id: written back, a zone id such as 'UTC' is
        # stored as a different value than the same instant with an offset, and Neo4j's = and <=
        # then disagree at exact boundaries (found by the as-of golden test).
        return as_utc(value.to_native())
    if isinstance(value, dict):
        return {k: to_native(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_native(v) for v in value]
    return value
