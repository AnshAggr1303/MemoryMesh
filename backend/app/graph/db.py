from pathlib import Path

from neo4j import AsyncDriver, AsyncGraphDatabase

from app.config import Settings

SCHEMA_FILE = Path(__file__).parent / "schema.cypher"
VECTOR_INDEXES = ("fact_vec", "episode_vec", "entity_vec")


def make_driver(settings: Settings) -> AsyncDriver:
    return AsyncGraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )


def _statements(text: str) -> list[str]:
    return [s.strip() for s in text.split(";") if s.strip()]


async def apply_schema(driver: AsyncDriver) -> None:
    # Names are unique per workspace now; the old global constraint would block a second one.
    await driver.execute_query("DROP CONSTRAINT entity_norm IF EXISTS")
    # Every statement uses IF NOT EXISTS, so reapplying on each start is safe.
    for stmt in _statements(SCHEMA_FILE.read_text()):
        await driver.execute_query(stmt)


async def count_vector_indexes(driver: AsyncDriver) -> int:
    records, _, _ = await driver.execute_query(
        "SHOW INDEXES YIELD name, type WHERE type = 'VECTOR' AND name IN $names "
        "RETURN count(*) AS n",
        names=list(VECTOR_INDEXES),
    )
    return int(records[0]["n"])
