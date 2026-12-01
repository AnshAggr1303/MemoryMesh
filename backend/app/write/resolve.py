"""Entity resolution (spec 2B). Alias or name match, else create; vector matching is task 3.3."""

from uuid import uuid4

from neo4j import AsyncManagedTransaction

from app.graph import queries


def normalise_name(name: str) -> str:
    return " ".join(name.lower().split())


async def resolve_entity(tx: AsyncManagedTransaction, name: str) -> str:
    """Return the id of the entity this name refers to, creating it if it is new."""
    norm = normalise_name(name)
    result = await tx.run(queries.FIND_ENTITY, norm=norm)
    record = await result.single()
    if record is not None:
        return str(record["id"])
    # MERGE on the unique name_norm: if another worker created it first, we get theirs.
    result = await tx.run(queries.MERGE_ENTITY, norm=norm, id=uuid4().hex, name=name.strip())
    record = await result.single()
    assert record is not None
    return str(record["id"])
