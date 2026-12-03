"""Save an Episode, deduplicated by content_hash (spec 1.8). Enqueuing is the caller's job."""

import hashlib
from uuid import uuid4

from neo4j import AsyncDriver

from app.clock import Clock
from app.config import DEFAULT_WORKSPACE
from app.graph import queries, repo
from app.graph.convert import as_utc, to_native
from app.models import Episode, EpisodeIn
from app.registry import Registry


async def ingest(
    driver: AsyncDriver,
    ep: EpisodeIn,
    clock: Clock,
    registry: Registry,
    *,
    episode_id: str | None = None,
    workspace_id: str = DEFAULT_WORKSPACE,
) -> tuple[Episode, bool]:
    """Return (episode, created). Re-adding the same content returns the existing episode."""
    now = as_utc(clock.now())
    # UTC before hashing, so the same instant written as Z or +05:30 is one episode.
    occurred_at = as_utc(ep.occurred_at) if ep.occurred_at else now
    material = ep.source_name + occurred_at.isoformat() + ep.text
    if workspace_id != DEFAULT_WORKSPACE or ep.scope != "workspace":
        # Another workspace (or a user's private copy) must never dedupe into this episode.
        material = f"{workspace_id}|{ep.scope}|{ep.user_id or ''}|{material}"
    content_hash = hashlib.sha256(material.encode()).hexdigest()
    new_id = episode_id or uuid4().hex
    episode = Episode(
        id=new_id,
        workspace_id=workspace_id,
        text=ep.text,
        source_name=ep.source_name,
        source_type=ep.source_type,
        user_id=ep.user_id,
        session_id=ep.session_id,
        agent_id=ep.agent_id,
        scope=ep.scope,
        occurred_at=occurred_at,
        ingested_at=now,
        trust=registry.trust_for(ep.source_type),
        content_hash=content_hash,
        status="pending",
    )
    # The unique content_hash constraint makes MERGE race-safe: a duplicate gets the old node.
    records = await repo.execute(
        driver,
        queries.MERGE_EPISODE,
        workspace_id,
        content_hash=content_hash,
        props=episode.model_dump(),
        id=new_id,
    )
    return Episode(**to_native(records[0]["ep"])), bool(records[0]["created"])
