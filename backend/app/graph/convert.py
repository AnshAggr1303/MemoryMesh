"""Neo4j values to plain Python: its temporal types become UTC-offset datetimes."""

from datetime import UTC
from typing import Any

from neo4j.time import DateTime


def to_native(value: Any) -> Any:
    if isinstance(value, DateTime):
        # Always a fixed UTC offset, never a zone id: written back, a zone id such as 'UTC' is
        # stored as a different value than the same instant with an offset, and Neo4j's = and <=
        # then disagree at exact boundaries (found by the as-of golden test).
        return value.to_native().astimezone(UTC)
    if isinstance(value, dict):
        return {k: to_native(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_native(v) for v in value]
    return value
