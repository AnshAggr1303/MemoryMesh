from typing import Any

from fastapi import APIRouter, Depends, Request

from app.api.deps import require_key
from app.graph.db import count_vector_indexes

router = APIRouter(prefix="/admin")


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    driver = request.app.state.driver
    await driver.verify_connectivity()
    return {"neo4j": "ok", "vector_indexes": await count_vector_indexes(driver)}


@router.post("/drain", dependencies=[Depends(require_key)])
async def drain(request: Request) -> dict[str, bool]:
    """Block until the queue is empty: tests and the seed replay use it instead of sleeping."""
    await request.app.state.worker.drain()
    return {"drained": True}
