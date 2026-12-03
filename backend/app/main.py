from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, baseline, memory
from app.clock import Clock, SystemClock
from app.config import get_settings
from app.events import EventHub
from app.graph.db import apply_schema, make_driver
from app.llm.client import LLMClient
from app.llm.embedder import build_embedder
from app.llm.fakes import FakeJudge, SeedReplayExtractor
from app.llm.judge import LLMJudge
from app.registry import load_registry
from app.write.extract import JsonClient, LLMExtractor
from app.write.resolve import Embedder
from app.write.values import CachingJudge, Judge
from app.write.worker import Extractor, Worker


def create_app(
    *,
    extractor: Extractor | None = None,
    judge: Judge | None = None,
    embed: Embedder | None = None,
    embed_query: Embedder | None = None,
    llm: JsonClient | None = None,
    clock: Clock | None = None,
    workers: int | None = None,
) -> FastAPI:
    """Dependencies are injectable so tests can pass gated or custom extractors."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings = get_settings()
        driver = make_driver(settings)
        await apply_schema(driver)
        ext, jdg, emb, query_llm = extractor, judge, embed, llm
        emb_query = embed_query
        registry = load_registry()
        if settings.use_fakes:
            ext = ext or SeedReplayExtractor()
            jdg = jdg or FakeJudge()
        elif ext is None and settings.gemini_api_key:
            # Real episodes become validated claims. Recorded prompts replay from the cache.
            client = LLMClient(settings)
            ext = LLMExtractor(client, registry)
            jdg = jdg or CachingJudge(LLMJudge(client))
            query_llm = query_llm or client
        if emb is None and not settings.use_fakes:
            # Local needs no key; Gemini embeds through the same cached client as the LLM calls.
            shared = query_llm if isinstance(query_llm, LLMClient) else None
            provider = build_embedder(settings, shared)
            emb, emb_query = provider.embed_document, emb_query or provider.embed_query
        the_clock = clock or SystemClock()
        hub = EventHub(the_clock)
        worker = Worker(
            driver, registry, ext, jdg, embed=emb, events=hub, workers=workers or settings.workers
        )
        await worker.start()
        app.state.driver = driver
        app.state.registry = registry
        app.state.clock = the_clock
        app.state.events = hub
        app.state.embed = emb
        app.state.embed_query = emb_query
        app.state.llm = query_llm
        app.state.worker = worker
        try:
            yield
        finally:
            await worker.stop()
            await driver.close()

    app = FastAPI(title="MemoryMesh", lifespan=lifespan)
    # The console runs on another origin and reads /memory/events from the browser.
    origins = [o.strip() for o in get_settings().cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"]
    )
    app.include_router(admin.router)
    app.include_router(memory.router)
    app.include_router(baseline.router)
    return app
