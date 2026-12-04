"""The event stream (spec 2G): a numbered ring buffer that SSE clients replay and follow."""

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.clock import Clock
from app.config import DEFAULT_WORKSPACE, THRESHOLDS

SSE_KEEPALIVE = ": keepalive\n\n"


@dataclass(frozen=True)
class Event:
    seq: int
    type: str
    at: datetime
    payload: dict[str, Any]
    workspace_id: str = DEFAULT_WORKSPACE
    user_id: str | None = None  # set for a user-scope event: only that user's stream gets it

    def visible_to(self, workspace_id: str, user_id: str | None) -> bool:
        return self.workspace_id == workspace_id and (
            self.user_id is None or self.user_id == user_id
        )

    def envelope(self) -> dict[str, Any]:
        at = self.at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"seq": self.seq, "type": self.type, "at": at, "payload": self.payload}


def sse_frame(event: Event) -> str:
    data = json.dumps(event.envelope(), default=str)
    return f"id: {event.seq}\nevent: {event.type}\ndata: {data}\n\n"


class EventHub:
    """Single-process hub: publish() is sync, so events of one transaction stay contiguous."""

    def __init__(self, clock: Clock, size: int = THRESHOLDS.EVENT_BUFFER) -> None:
        self._clock = clock
        self._buffer: deque[Event] = deque(maxlen=size)
        self._head = 0
        self._waiters: set[asyncio.Future[None]] = set()

    @property
    def head(self) -> int:
        return self._head

    def publish(
        self,
        type: str,
        payload: dict[str, Any],
        workspace_id: str = DEFAULT_WORKSPACE,
        user_id: str | None = None,
    ) -> Event:
        self._head += 1
        event = Event(self._head, type, self._clock.now(), payload, workspace_id, user_id)
        self._buffer.append(event)
        for waiter in self._waiters:
            if not waiter.done():
                waiter.set_result(None)
        self._waiters.clear()
        return event

    def publish_all(
        self,
        items: list[tuple[str, dict[str, Any]]],
        workspace_id: str = DEFAULT_WORKSPACE,
        user_id: str | None = None,
    ) -> list[Event]:
        return [self.publish(t, p, workspace_id, user_id) for t, p in items]

    def since(self, last_seq: int | None) -> list[Event]:
        after = last_seq or 0
        return [e for e in self._buffer if e.seq > after]

    async def stream(
        self,
        last_seq: int | None = None,
        keepalive_s: float = THRESHOLDS.SSE_KEEPALIVE_S,
        workspace_id: str = DEFAULT_WORKSPACE,
        user_id: str | None = None,
    ) -> AsyncIterator[Event | None]:
        """Replay what the client missed (when it names a seq), then follow live.

        Yields None when nothing happened for `keepalive_s`. Without a seq the client only gets
        events published from now on.
        """
        cursor = self._head if last_seq is None else last_seq
        if cursor > self._head:  # the server restarted and numbers from 1 again: replay it all
            cursor = 0
        while True:
            pending = self.since(cursor)
            if not pending:
                waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
                self._waiters.add(waiter)
                try:
                    await asyncio.wait_for(asyncio.shield(waiter), keepalive_s)
                except TimeoutError:
                    yield None
                finally:
                    self._waiters.discard(waiter)
                    waiter.cancel()
                continue
            for event in pending:
                cursor = event.seq
                if event.visible_to(workspace_id, user_id):  # a client never sees another's events
                    yield event
