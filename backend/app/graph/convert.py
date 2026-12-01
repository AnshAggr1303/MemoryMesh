"""Neo4j values to plain Python: its temporal types become timezone-aware datetimes."""

from typing import Any

from neo4j.time import DateTime


def to_native(value: Any) -> Any:
    if isinstance(value, DateTime):
        return value.to_native()
    if isinstance(value, dict):
        return {k: to_native(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_native(v) for v in value]
    return value
