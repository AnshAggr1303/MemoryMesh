"""Task 3.4: the in-memory event hub and SSE framing (spec 2G). Pure: no DB, no network."""

import asyncio
import json
from datetime import UTC, datetime

import pytest

from app.clock import FixedClock
from app.events import SSE_KEEPALIVE, Event, EventHub, sse_frame

T0 = datetime(2026, 12, 3, 10, 15, 2, tzinfo=UTC)


def hub(size: int = 2000) -> EventHub:
    return EventHub(FixedClock(T0), size=size)


def fill(h: EventHub, n: int) -> None:
    for i in range(n):
        h.publish("decision.made", {"i": i})


@pytest.mark.case("EVT-ORDERED-SEQ")
def test_seq_starts_at_1_and_grows_by_one_per_event() -> None:
    h = hub()
    got = [h.publish("episode.received", {}).seq for _ in range(5)]
    assert got == [1, 2, 3, 4, 5], "seq must start at 1 and be +1 per event, no gaps"
    assert h.head == 5


@pytest.mark.case("EVT-ORDERED-SEQ")
def test_head_is_zero_when_empty_and_publish_all_keeps_order() -> None:
    h = hub()
    assert h.head == 0
    out = h.publish_all([("a", {"n": 1}), ("b", {"n": 2}), ("c", {"n": 3})])
    assert [(e.seq, e.type) for e in out] == [(1, "a"), (2, "b"), (3, "c")]
    assert [e.seq for e in h.since(0)] == [1, 2, 3]


@pytest.mark.case("EVT-BUFFER-CAP")
def test_ring_buffer_keeps_only_the_last_size_events() -> None:
    h = hub(size=5)
    fill(h, 12)
    assert [e.seq for e in h.since(0)] == [8, 9, 10, 11, 12], "buffer must hold the last 5"
    assert h.head == 12, "head keeps counting past evicted events"


@pytest.mark.case("EVT-BUFFER-CAP")
def test_default_buffer_holds_2000_events() -> None:
    h = EventHub(FixedClock(T0))
    fill(h, 2005)
    got = h.since(None)
    assert len(got) == 2000 and got[0].seq == 6 and got[-1].seq == 2005


@pytest.mark.case("EVT-REPLAY-FROM-LAST-ID")
def test_since_10_starts_at_seq_11() -> None:
    h = hub()
    fill(h, 15)
    got = h.since(10)
    assert [e.seq for e in got] == [11, 12, 13, 14, 15], "reconnect at 10 must resume at 11"


@pytest.mark.case("EVT-REPLAY-FROM-LAST-ID")
def test_since_head_is_empty_and_since_none_or_zero_is_everything() -> None:
    h = hub()
    fill(h, 3)
    assert h.since(3) == []
    assert [e.seq for e in h.since(None)] == [1, 2, 3]
    assert [e.seq for e in h.since(0)] == [1, 2, 3]


@pytest.mark.case("EVT-REPLAY-FROM-LAST-ID")
def test_stream_with_last_seq_replays_buffer_then_continues_live() -> None:
    async def go() -> list[int]:
        h = hub()
        fill(h, 5)
        agen = h.stream(2, keepalive_s=5.0)
        seen: list[int] = []
        for _ in range(3):
            e = await asyncio.wait_for(anext(agen), 2)
            assert e is not None
            seen.append(e.seq)
        h.publish("decision.made", {})
        e = await asyncio.wait_for(anext(agen), 2)
        assert e is not None
        seen.append(e.seq)
        await agen.aclose()
        return seen

    assert asyncio.run(go()) == [3, 4, 5, 6]


@pytest.mark.case("EVT-LIVE-STREAM")
def test_stream_waits_then_yields_events_in_publish_order() -> None:
    async def go() -> tuple[bool, list[int]]:
        h = hub()
        agen = h.stream(0, keepalive_s=5.0)
        task = asyncio.ensure_future(anext(agen))
        await asyncio.sleep(0.02)
        waiting = not task.done()
        h.publish("a", {})
        h.publish("b", {})
        first = await asyncio.wait_for(task, 2)
        second = await asyncio.wait_for(anext(agen), 2)
        await agen.aclose()
        assert first is not None and second is not None
        return waiting, [first.seq, second.seq]

    waiting, seqs = asyncio.run(go())
    assert waiting, "stream must wait while nothing is published"
    assert seqs == [1, 2], "live events must arrive in publish order"


@pytest.mark.case("EVT-KEEPALIVE")
def test_stream_yields_none_when_idle_for_keepalive_s() -> None:
    async def go() -> object:
        agen = hub().stream(0, keepalive_s=0.02)
        got = await asyncio.wait_for(anext(agen), 2)
        await agen.aclose()
        return got

    assert asyncio.run(go()) is None, "an idle stream must yield None as a keepalive"


@pytest.mark.case("EVT-LIVE-ONLY-WITHOUT-LAST-ID")
def test_stream_without_last_seq_skips_buffered_events() -> None:
    async def go() -> int:
        h = hub()
        fill(h, 3)
        agen = h.stream(None, keepalive_s=5.0)
        task = asyncio.ensure_future(anext(agen))
        await asyncio.sleep(0.02)
        h.publish("decision.made", {})
        e = await asyncio.wait_for(task, 2)
        await agen.aclose()
        assert e is not None
        return e.seq

    assert asyncio.run(go()) == 4, "no Last-Event-ID means live only: buffered 1-3 are skipped"


@pytest.mark.case("EVT-SSE-FRAME")
def test_envelope_has_seq_type_iso_utc_z_at_and_payload() -> None:
    e = hub().publish("decision.made", {"x": 1})
    assert e.envelope() == {
        "seq": 1,
        "type": "decision.made",
        "at": "2026-12-03T10:15:02Z",
        "payload": {"x": 1},
    }


@pytest.mark.case("EVT-SSE-FRAME")
def test_sse_frame_is_id_event_data_and_blank_line() -> None:
    e = Event(seq=42, type="decision.made", at=T0, payload={"a": "b"})
    want = f"id: 42\nevent: decision.made\ndata: {json.dumps(e.envelope())}\n\n"
    assert sse_frame(e) == want


@pytest.mark.case("EVT-SSE-FRAME")
def test_keepalive_is_an_sse_comment() -> None:
    assert SSE_KEEPALIVE == ": keepalive\n\n"


@pytest.mark.case("EVT-LAST-ID-AHEAD-OF-HEAD")
async def test_last_id_ahead_of_head_replays_the_whole_buffer() -> None:
    h = hub()
    fill(h, 3)
    agen = h.stream(50, keepalive_s=5.0)
    try:
        got = [await asyncio.wait_for(anext(agen), 1) for _ in range(3)]
    finally:
        await agen.aclose()
    assert [e.seq for e in got if e] == [1, 2, 3], "a restarted server numbers from 1 again"
