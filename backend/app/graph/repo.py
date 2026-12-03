"""The one door to Neo4j for data queries: every call names its workspace (task 7.4)."""

from typing import Any

from neo4j import AsyncDriver, AsyncManagedTransaction


def _require(workspace_id: str | None) -> str:
    if not workspace_id:
        raise ValueError("workspace_id is required for every graph query")
    return workspace_id


async def execute(
    driver: AsyncDriver, query: str, workspace_id: str | None, **params: Any
) -> list[Any]:
    records, _, _ = await driver.execute_query(query, **params, workspace_id=_require(workspace_id))
    return list(records)


async def run(
    tx: AsyncManagedTransaction, query: str, workspace_id: str | None, **params: Any
) -> Any:
    return await tx.run(query, **params, workspace_id=_require(workspace_id))
