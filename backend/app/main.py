from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin, memory
from app.clock import Clock, SystemClock
from app.config import get_settings
from app.graph.db import apply_schema, make_driver
from app.llm.client import LLMClient
from app.llm.fakes import FakeJudge, SeedReplayExtractor
from app.registry import load_registry
from app.write.extract import LLMExtractor
from app.write.values import Judge
from app.write.worker import Extractor, Worker


def create_app(
    *,
    extractor: Extractor | None = None,
    judge: Judge | None = None,
    clock: Clock | None = None,
    workers: int | None = None,
) -> FastAPI:
    """Dependencies are injectable so tests can pass gated or custom extractors."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings = get_settings()
        driver = make_driver(settings)
        await apply_schema(driver)
        ext, jdg = extractor, judge
        registry = load_registry()
        if settings.use_fakes:
            ext = ext or SeedReplayExtractor()
            jdg = jdg or FakeJudge()
        elif ext is None and settings.gemini_api_key:
            # Real episodes become validated claims. Recorded prompts replay from the cache.
            ext = LLMExtractor(LLMClient(settings), registry)
        worker = Worker(driver, registry, ext, jdg, workers=workers or settings.workers)
        await worker.start()
        app.state.driver = driver
        app.state.registry = registry
        app.state.clock = clock or SystemClock()
        app.state.worker = worker
        try:
            yield
        finally:
            await worker.stop()
            await driver.close()

    app = FastAPI(title="MemoryMesh", lifespan=lifespan)
    app.include_router(admin.router)
    app.include_router(memory.router)
    return app
