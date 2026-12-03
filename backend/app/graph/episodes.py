"""Reads and status writes for Episodes and their Decisions."""

import json
from typing import Any

from neo4j import AsyncDriver

from app.config import DEFAULT_WORKSPACE
from app.graph import queries, repo
from app.graph.convert import to_native
from app.models import Decision, Episode, EpisodeResult


def decision_from_node(node: dict[str, Any]) -> Decision:
    """`claim` and `judge` are stored as JSON strings because Neo4j can't hold nested maps."""
    data = to_native(node)
    data["claim"] = json.loads(data["claim"])
    data["judge"] = json.loads(data["judge"]) if data.get("judge") else None
    return Decision(**data)


async def get_episode(
    driver: AsyncDriver, episode_id: str, workspace_id: str = DEFAULT_WORKSPACE
) -> Episode | None:
    records = await repo.execute(driver, queries.GET_EPISODE, workspace_id, id=episode_id)
    return Episode(**to_native(records[0]["ep"])) if records else None


async def set_status(
    driver: AsyncDriver,
    episode_id: str,
    status: str,
    error: str | None = None,
    workspace_id: str = DEFAULT_WORKSPACE,
) -> None:
    await repo.execute(
        driver, queries.SET_EPISODE_STATUS, workspace_id, id=episode_id, status=status, error=error
    )


async def get_result(
    driver: AsyncDriver, episode_id: str, workspace_id: str = DEFAULT_WORKSPACE
) -> EpisodeResult | None:
    records = await repo.execute(driver, queries.GET_EPISODE, workspace_id, id=episode_id)
    if not records:
        return None
    node = to_native(records[0]["ep"])
    decisions = await repo.execute(driver, queries.EPISODE_DECISIONS, workspace_id, id=episode_id)
    return EpisodeResult(
        id=node["id"],
        status=node["status"],
        error=node.get("error"),
        decisions=[decision_from_node(r["decision"]) for r in decisions],
    )
