from typing import Any

from fastapi import APIRouter, Request

from app.graph.db import count_vector_indexes

router = APIRouter(prefix="/admin")


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    driver = request.app.state.driver
    await driver.verify_connectivity()
    return {"neo4j": "ok", "vector_indexes": await count_vector_indexes(driver)}
