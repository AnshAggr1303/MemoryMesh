from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin
from app.config import get_settings
from app.graph.db import apply_schema, make_driver


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    driver = make_driver(get_settings())
    await apply_schema(driver)
    app.state.driver = driver
    try:
        yield
    finally:
        await driver.close()


def create_app() -> FastAPI:
    app = FastAPI(title="MemoryMesh", lifespan=lifespan)
    app.include_router(admin.router)
    return app
