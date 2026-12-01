"""Entity resolution (spec 2B): alias or name, then vector match, else create."""

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from neo4j import AsyncManagedTransaction

from app.config import THRESHOLDS, Thresholds
from app.graph import queries

Embedder = Callable[[str], Awaitable[list[float]]]
_CANDIDATES = 3  # the index is approximate: take a few and pick by exact cosine
_EPS = 1e-9  # float slack so a cosine of exactly 0.85 still matches


def cosine(a: list[float], b: list[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


@dataclass(frozen=True)
class Resolution:
    entity_id: str
    matched_by: Literal["alias", "vector", "new"]


def normalise_name(name: str) -> str:
    return " ".join(name.lower().split())


async def resolve_entity(
    tx: AsyncManagedTransaction,
    name: str,
    embed: Embedder | None = None,
    cfg: Thresholds = THRESHOLDS,
) -> Resolution:
    """Find the entity a name refers to, or create it. An embedder failure propagates: guessing
    'new' would silently split one service into two."""
    norm = normalise_name(name)
    result = await tx.run(queries.FIND_ENTITY, norm=norm)
    record = await result.single()
    if record is not None:  # an exact name counts as an alias
        return Resolution(str(record["id"]), "alias")

    vector = await embed(name) if embed is not None else None
    if vector is not None:
        result = await tx.run(queries.NEAREST_ENTITIES, k=_CANDIDATES, embedding=vector)
        scored = [
            (cosine(vector, r["embedding"]), str(r["id"]))
            for r in await result.data()
            if r["embedding"] is not None and len(r["embedding"]) == len(vector)
        ]
        if scored:
            best, entity_id = max(scored)
            if best >= cfg.ENTITY_MATCH - _EPS:
                await (await tx.run(queries.ADD_ALIAS, id=entity_id, alias=norm)).consume()
                return Resolution(entity_id, "vector")

    # MERGE on the unique name_norm: if another worker created it first, we get theirs.
    result = await tx.run(
        queries.MERGE_ENTITY, norm=norm, id=uuid4().hex, name=name.strip(), embedding=vector
    )
    record = await result.single()
    assert record is not None
    return Resolution(str(record["id"]), "new")
