"""Save an Episode, deduplicated by content_hash (spec 1.8). Enqueuing is the caller's job."""

import hashlib
from uuid import uuid4

from neo4j import AsyncDriver

from app.clock import Clock
from app.graph import queries
from app.graph.convert import to_native
from app.models import Episode, EpisodeIn
from app.registry import Registry


async def ingest(
    driver: AsyncDriver,
    ep: EpisodeIn,
    clock: Clock,
    registry: Registry,
    *,
    episode_id: str | None = None,
) -> tuple[Episode, bool]:
    """Return (episode, created). Re-adding the same content returns the existing episode."""
    now = clock.now()
    occurred_at = ep.occurred_at or now
    content_hash = hashlib.sha256(
        (ep.source_name + occurred_at.isoformat() + ep.text).encode()
    ).hexdigest()
    new_id = episode_id or uuid4().hex
    episode = Episode(
        id=new_id,
        text=ep.text,
        source_name=ep.source_name,
        source_type=ep.source_type,
        occurred_at=occurred_at,
        ingested_at=now,
        trust=registry.trust_for(ep.source_type),
        content_hash=content_hash,
        status="pending",
    )
    # The unique content_hash constraint makes MERGE race-safe: a duplicate gets the old node.
    records, _, _ = await driver.execute_query(
        queries.MERGE_EPISODE,
        content_hash=content_hash,
        props=episode.model_dump(),
        id=new_id,
    )
    return Episode(**to_native(records[0]["ep"])), bool(records[0]["created"])
