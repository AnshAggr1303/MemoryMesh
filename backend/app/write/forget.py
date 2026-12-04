"""Forget a user (task 7.4): their user-scope facts and every episode they wrote."""

import json
from typing import Any

from neo4j import AsyncDriver, AsyncManagedTransaction

from app.confidence import after_losing_sources
from app.config import DEFAULT_WORKSPACE, THRESHOLDS, Thresholds
from app.graph import queries, repo


def _source_confidence(source: dict[str, Any], cfg: Thresholds) -> float:
    """What one source added: the extractor's confidence, clamped, times the source's trust."""
    claims = [json.loads(c).get("extraction_confidence", 1.0) for c in source["claims"]]
    best = max(claims, default=1.0)
    return min(max(best, cfg.EXTRACT_CONF_MIN), cfg.EXTRACT_CONF_MAX) * float(source["trust"])


async def _recompute(
    tx: AsyncManagedTransaction, rows: list[dict[str, Any]], user_id: str, ws: str, cfg: Thresholds
) -> None:
    """A workspace fact that lost a source gets its confidence rebuilt from the sources left."""
    for row in rows:
        every = [_source_confidence(s, cfg) for s in row["sources"]]
        kept = [_source_confidence(s, cfg) for s in row["sources"] if s["user_id"] != user_id]
        if not kept:
            continue  # nothing left to recompute from: the fact keeps what it had
        fields: dict[str, Any] = {
            "confidence": after_losing_sources(row["confidence"], every, kept)
        }
        if row["pre_review"] is not None:
            fields["pre_review_confidence"] = after_losing_sources(row["pre_review"], every, kept)
        await repo.run(tx, queries.UPDATE_FACT, ws, id=row["id"], fields=fields)


async def delete_user(
    driver: AsyncDriver,
    workspace_id: str = DEFAULT_WORKSPACE,
    user_id: str = "",
    cfg: Thresholds = THRESHOLDS,
) -> dict[str, int]:
    """Workspace facts the user corroborated stay; they lose that source and its confidence."""
    if not user_id:
        raise ValueError("user_id is required")

    async def work(tx: AsyncManagedTransaction) -> dict[str, int]:
        sourced = await (
            await repo.run(tx, queries.USER_SOURCED_FACTS, workspace_id, user_id=user_id)
        ).data()
        out = {}
        for key, query in (
            ("decisions", queries.DELETE_USER_DECISIONS),
            ("facts", queries.DELETE_USER_FACTS),
            ("episodes", queries.DELETE_USER_EPISODES),
        ):
            result = await repo.run(tx, query, workspace_id, user_id=user_id)
            record = await result.single()
            out[key] = int(record["n"]) if record else 0
        await _recompute(tx, sourced, user_id, workspace_id, cfg)
        return out

    async with driver.session() as session:
        counts: dict[str, int] = await session.execute_write(work)
    return {"facts": counts["facts"], "episodes": counts["episodes"]}
