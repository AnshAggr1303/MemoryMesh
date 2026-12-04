"""Entity resolution (spec 2B): alias or name, then vector match, else create."""

import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from neo4j import AsyncManagedTransaction

from app.config import DEFAULT_WORKSPACE, THRESHOLDS, Thresholds
from app.graph import lookup, queries, repo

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
    """Lowercase, with '_' and spaces as '-', so 'payments_api' and 'Payments API' are one name."""
    return "-".join(name.lower().replace("_", " ").split())


_VERSION_TOKEN = re.compile(r"v?\d+")


def version_tokens(name: str) -> tuple[str, ...]:
    """The 'v2' / '3' parts of a name. Embeddings barely see them, so they must match exactly."""
    parts = re.split(r"[^a-z0-9]+", normalise_name(name))
    return tuple(p for p in parts if _VERSION_TOKEN.fullmatch(p))


def is_same_entity(
    name_a: str, name_b: str, similarity: float, cfg: Thresholds = THRESHOLDS
) -> bool:
    """Vector match rule: similar enough AND the same version tokens. When unsure, split."""
    return similarity >= cfg.ENTITY_MATCH - _EPS and version_tokens(name_a) == version_tokens(
        name_b
    )


async def resolve_entity(
    tx: AsyncManagedTransaction,
    name: str,
    embed: Embedder | None = None,
    cfg: Thresholds = THRESHOLDS,
    workspace_id: str = DEFAULT_WORKSPACE,
) -> Resolution:
    """Find the entity a name refers to, or create it. An embedder failure propagates: guessing
    'new' would silently split one service into two."""
    norm = normalise_name(name)
    result = await repo.run(tx, queries.FIND_ENTITY, workspace_id, norm=norm)
    record = await result.single()
    if record is not None:  # an exact name counts as an alias
        return Resolution(str(record["id"]), "alias")

    vector = await embed(name) if embed is not None else None
    if vector is not None:
        near = await lookup.widened_tx(
            tx, queries.NEAREST_ENTITIES, workspace_id, _CANDIDATES, cfg, embedding=vector
        )
        scored = [
            (sim, str(r["id"]))
            for r in near
            if r["embedding"] is not None and len(r["embedding"]) == len(vector)
            if is_same_entity(norm, str(r["name_norm"]), sim := cosine(vector, r["embedding"]), cfg)
        ]
        if scored:
            _, entity_id = max(scored)
            await (
                await repo.run(tx, queries.ADD_ALIAS, workspace_id, id=entity_id, alias=norm)
            ).consume()
            return Resolution(entity_id, "vector")

    # MERGE on the unique name_norm: if another worker created it first, we get theirs.
    result = await repo.run(
        tx,
        queries.MERGE_ENTITY,
        workspace_id,
        norm=norm,
        id=uuid4().hex,
        name=name.strip(),
        embedding=vector,
    )
    record = await result.single()
    assert record is not None
    return Resolution(str(record["id"]), "new")
