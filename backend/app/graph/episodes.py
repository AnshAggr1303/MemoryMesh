"""Reads and status writes for Episodes and their Decisions."""

import json
from typing import Any

from neo4j import AsyncDriver

from app.graph import queries
from app.graph.convert import to_native
from app.models import Decision, Episode, EpisodeResult


def decision_from_node(node: dict[str, Any]) -> Decision:
    """`claim` and `judge` are stored as JSON strings because Neo4j can't hold nested maps."""
    data = to_native(node)
    data["claim"] = json.loads(data["claim"])
    data["judge"] = json.loads(data["judge"]) if data.get("judge") else None
    return Decision(**data)


async def get_episode(driver: AsyncDriver, episode_id: str) -> Episode | None:
    records, _, _ = await driver.execute_query(queries.GET_EPISODE, id=episode_id)
    return Episode(**to_native(records[0]["ep"])) if records else None


async def set_status(
    driver: AsyncDriver, episode_id: str, status: str, error: str | None = None
) -> None:
    await driver.execute_query(
        queries.SET_EPISODE_STATUS, id=episode_id, status=status, error=error
    )


async def get_result(driver: AsyncDriver, episode_id: str) -> EpisodeResult | None:
    records, _, _ = await driver.execute_query(queries.GET_EPISODE, id=episode_id)
    if not records:
        return None
    node = to_native(records[0]["ep"])
    decisions, _, _ = await driver.execute_query(queries.EPISODE_DECISIONS, id=episode_id)
    return EpisodeResult(
        id=node["id"],
        status=node["status"],
        error=node.get("error"),
        decisions=[decision_from_node(r["decision"]) for r in decisions],
    )
