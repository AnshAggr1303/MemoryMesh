"""Forget a user (task 7.4): their user-scope facts and every episode they wrote."""

from neo4j import AsyncDriver, AsyncManagedTransaction

from app.config import DEFAULT_WORKSPACE
from app.graph import queries, repo


async def delete_user(
    driver: AsyncDriver, workspace_id: str = DEFAULT_WORKSPACE, user_id: str = ""
) -> dict[str, int]:
    """Workspace facts the user corroborated stay; they only lose that source."""
    if not user_id:
        raise ValueError("user_id is required")

    async def work(tx: AsyncManagedTransaction) -> dict[str, int]:
        out = {}
        for key, query in (
            ("decisions", queries.DELETE_USER_DECISIONS),
            ("facts", queries.DELETE_USER_FACTS),
            ("episodes", queries.DELETE_USER_EPISODES),
        ):
            result = await repo.run(tx, query, workspace_id, user_id=user_id)
            record = await result.single()
            out[key] = int(record["n"]) if record else 0
        return out

    async with driver.session() as session:
        counts: dict[str, int] = await session.execute_write(work)
    return {"facts": counts["facts"], "episodes": counts["episodes"]}
