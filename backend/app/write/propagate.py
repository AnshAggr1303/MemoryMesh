"""Dependency propagation (spec 1.6, 2C): when a base fact stops being current, its dependents
are halved and flagged for review. Runs inside the caller's transaction."""

from typing import Any

from neo4j import AsyncManagedTransaction

from app.config import Thresholds
from app.graph import queries


async def propagate(
    base_ids: list[str], tx: AsyncManagedTransaction, cfg: Thresholds
) -> list[dict[str, Any]]:
    """Penalise dependents within DEP_DEPTH hops; returns {id, hops, confidence, status} rows."""
    if not base_ids:
        return []
    result = await tx.run(
        queries.propagate_query(cfg.DEP_DEPTH),
        base_ids=base_ids,
        factor=cfg.DEP_FACTOR,
        stale_floor=cfg.STALE_FLOOR,
    )
    return [dict(r) for r in await result.data()]
