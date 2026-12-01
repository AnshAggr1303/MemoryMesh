"""POST /memory/add and GET /memory/episodes/{id} (spec 1.5)."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.config import THRESHOLDS
from app.graph import episodes
from app.models import EpisodeIn
from app.write.ingest import ingest

router = APIRouter(prefix="/memory")


@router.post("/add")
async def add(body: EpisodeIn, request: Request, wait: bool = False) -> dict[str, Any]:
    state = request.app.state
    if state.worker.extractor is None:
        raise HTTPException(503, "No extractor configured: set USE_FAKES=1 or add an LLM client")
    episode, created = await ingest(state.driver, body, state.clock, state.registry)
    if created:
        state.worker.submit(episode.id)
    if wait:
        await state.worker.wait_done(episode.id, THRESHOLDS.ADD_WAIT_TIMEOUT_S)
    result = await episodes.get_result(state.driver, episode.id)
    assert result is not None
    return {
        "episode_id": episode.id,
        "status": result.status,
        "error": result.error,
        "decisions": [d.model_dump(mode="json") for d in result.decisions],
        "created": created,
    }


@router.get("/episodes/{episode_id}")
async def get_episode(episode_id: str, request: Request) -> dict[str, Any]:
    result = await episodes.get_result(request.app.state.driver, episode_id)
    if result is None:
        raise HTTPException(404, f"episode {episode_id} not found")
    return result.model_dump(mode="json")
