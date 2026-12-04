"""Helpers to read GET /memory/events without a hanging client: call the ASGI app directly."""

import asyncio
import json
from typing import Any

from authkeys import TEST_API_KEY

from app.clock import FixedClock
from app.events import EventHub
from app.main import create_app
from factories import utc


def hub_app() -> Any:
    """The real app with only the event hub attached (the endpoint needs nothing else)."""
    app = create_app()
    app.state.events = EventHub(FixedClock(utc(2026, 12, 3, 10)))
    return app


def parse_frames(raw: str) -> list[dict[str, str]]:
    frames = []
    for block in raw.split("\n\n"):
        if not block.strip() or block.startswith(":"):
            continue  # keepalive comment
        f = dict(line.split(": ", 1) for line in block.split("\n"))
        f["json"] = json.loads(f["data"])  # type: ignore[assignment]
        frames.append(f)
    return frames


async def read_sse(
    app: Any,
    *,
    n: int,
    headers: dict[str, str] | None = None,
    query: str = "",
    timeout: float = 3.0,
    during: Any = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """Run GET /memory/events until n real frames arrived (or timeout), then cancel the app.

    `during` is an optional async callable run once the request has started (to publish).
    Returns (response start message, frames, raw body)."""
    start: dict[str, Any] = {}
    body: list[bytes] = []

    async def receive() -> dict[str, Any]:
        await asyncio.Event().wait()  # the client never disconnects by itself
        raise AssertionError("unreachable")

    async def send(msg: dict[str, Any]) -> None:
        if msg["type"] == "http.response.start":
            start.update(msg)
        elif msg["type"] == "http.response.body":
            body.append(msg.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/memory/events",
        "raw_path": b"/memory/events",
        "query_string": query.encode(),
        "root_path": "",
        "headers": [
            (k.lower().encode(), v.encode())
            for k, v in ({"X-API-Key": TEST_API_KEY} | (headers or {})).items()
        ],
        "client": ("testclient", 5000),
        "server": ("testserver", 80),
        "app": app,
    }
    task = asyncio.ensure_future(app(scope, receive, send))
    if during is not None:
        await asyncio.sleep(0.05)
        await during()
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end and len(parse_frames(b"".join(body).decode())) < n:
        await asyncio.sleep(0.01)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001 - we only want the bytes
        pass
    raw = b"".join(body).decode()
    return start, parse_frames(raw), raw
