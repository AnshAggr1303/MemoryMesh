"""Task 3.4: GET /memory/events and the events the write path publishes (spec 2G)."""

import asyncio
from typing import Any

import pytest
from events_helpers import hub_app, read_sse
from fastapi.testclient import TestClient
from flow import Flow, Run, facts_by_value, new_script

from app.events import Event, EventHub
from app.main import create_app
from factories import claim, episode_in, utc

MAR20 = utc(2026, 3, 20)


def fill(h: EventHub, n: int) -> None:
    for i in range(n):
        h.publish("decision.made", {"i": i})


def ids(frames: list[dict[str, Any]]) -> list[int]:
    return [int(f["id"]) for f in frames]


# ---- the endpoint (no DB needed: only the hub is attached) ----
@pytest.mark.case("EVT-REPLAY-FROM-LAST-ID")
def test_last_event_id_header_10_replays_from_seq_11() -> None:
    app = hub_app()
    fill(app.state.events, 15)
    start, frames, _ = asyncio.run(read_sse(app, n=5, headers={"Last-Event-ID": "10"}))
    assert ids(frames)[:5] == [11, 12, 13, 14, 15], "Last-Event-ID 10 must resume at id 11"
    assert frames[0]["event"] == "decision.made"
    assert frames[0]["json"]["seq"] == 11


@pytest.mark.case("EVT-ENDPOINT-LAST-EVENT-ID")
def test_endpoint_sends_event_stream_headers() -> None:
    app = hub_app()
    fill(app.state.events, 1)
    start, _, _ = asyncio.run(read_sse(app, n=1, headers={"Last-Event-ID": "0"}))
    h = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    assert start["status"] == 200
    assert h["content-type"].startswith("text/event-stream")
    assert h["cache-control"] == "no-cache"
    assert h["x-accel-buffering"] == "no"


@pytest.mark.case("EVT-ENDPOINT-LAST-EVENT-ID")
def test_query_param_last_event_id_also_sets_the_reconnect_point() -> None:
    app = hub_app()
    fill(app.state.events, 6)
    _, frames, _ = asyncio.run(read_sse(app, n=2, query="last_event_id=4"))
    assert ids(frames)[:2] == [5, 6]


@pytest.mark.case("EVT-ENDPOINT-LAST-EVENT-ID")
def test_unparseable_last_event_id_is_treated_as_absent() -> None:
    app = hub_app()
    h = app.state.events
    fill(h, 3)

    async def publish() -> None:
        h.publish("decision.made", {"live": True})

    _, frames, _ = asyncio.run(
        read_sse(app, n=1, headers={"Last-Event-ID": "not-a-number"}, during=publish)
    )
    assert ids(frames) == [4], "a bad Last-Event-ID must behave like none: live only, no replay"


@pytest.mark.case("EVT-LIVE-ONLY-WITHOUT-LAST-ID")
def test_endpoint_without_last_event_id_sends_only_new_events() -> None:
    app = hub_app()
    h = app.state.events
    fill(h, 3)

    async def publish() -> None:
        h.publish("fact.upserted", {"fact": {}})

    _, frames, _ = asyncio.run(read_sse(app, n=1, during=publish))
    assert ids(frames) == [4] and frames[0]["event"] == "fact.upserted", (
        "no Last-Event-ID: buffered events 1-3 must not be replayed"
    )


@pytest.mark.case("EVT-SSE-FRAME")
def test_endpoint_frames_are_id_event_data() -> None:
    app = hub_app()
    fill(app.state.events, 1)
    _, frames, raw = asyncio.run(read_sse(app, n=1, headers={"Last-Event-ID": "0"}))
    assert raw.startswith("id: 1\nevent: decision.made\ndata: {")
    assert frames[0]["json"]["at"] == "2026-12-03T10:00:00Z"


# ---- the write path ----
def types_of(events: list[Event]) -> list[str]:
    return [e.type for e in events]


@pytest.mark.integration
@pytest.mark.case("EVT-FAILED-EPISODE")
def test_failing_extractor_emits_episode_failed_with_error_and_no_episode_done(
    clean_graph: None,
) -> None:
    class Boom:
        async def extract_claims(self, ep: Any, known: list[str]) -> list[Any]:
            raise RuntimeError("boom-extractor")

    with TestClient(create_app(extractor=Boom())) as c:  # type: ignore[arg-type]
        r = c.post("/memory/add?wait=true", json=episode_in().model_dump(mode="json"))
        events = c.app.state.events.since(0)
    assert r.json()["status"] == "failed"
    failed = [e for e in events if e.type == "episode.failed"]
    assert len(failed) == 1, "exactly one episode.failed"
    assert failed[0].payload["episode_id"] == r.json()["episode_id"]
    assert "boom-extractor" in failed[0].payload["error"]
    assert "episode.done" not in types_of(events), "a failed episode must not emit episode.done"
    assert types_of(events)[0] == "episode.received"


@pytest.mark.integration
@pytest.mark.case("EVT-DUPLICATE-ADD-NO-RECEIVED")
def test_adding_the_same_content_twice_emits_one_episode_received(clean_graph: None) -> None:
    ext, script = new_script()
    body = episode_in().model_dump(mode="json")
    script[body["text"]] = [claim("3.10")]
    with TestClient(create_app(extractor=ext)) as c:
        first = c.post("/memory/add?wait=true", json=body).json()
        head = c.app.state.events.head
        second = c.post("/memory/add?wait=true", json=body).json()
        events = c.app.state.events.since(0)
    assert first["created"] is True and second["created"] is False, "premise"
    assert types_of(events).count("episode.received") == 1
    assert c.app.state.events.head == head, "a duplicate add must publish nothing"


@pytest.mark.integration
@pytest.mark.case("EVT-HUMAN-RESOLVE-EVENTS")
def test_human_resolve_publishes_decision_fact_and_dispute_events(
    clean_graph: None, run_db: Run
) -> None:
    ext, script = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        flow = Flow(c, script)
        pg = lambda v: claim(  # noqa: E731
            v, predicate="runs_postgres", valid_from=MAR20, time_basis="stated"
        )
        flow.add("monitoring", MAR20, [pg("15")])
        flow.add("ops_chat", MAR20, [pg("16")])  # gap 0.05: stays disputed
        pgs = run_db(lambda d: facts_by_value(d, "runs_postgres"))
        head = c.app.state.events.head
        r = c.post(
            "/memory/resolve",
            json={"winner_fact_id": pgs["15"]["id"], "reason": "DBA confirmed 15"},
        )
        new = c.app.state.events.since(head)
    assert r.status_code == 200, r.text
    assert [e.seq for e in new] == list(range(head + 1, head + 1 + len(new))), "contiguous"
    assert new[0].type == "decision.made"
    p = new[0].payload
    assert (p["type"], p["rule_id"], p["decided_by"]) == ("RESOLVE", "HUMAN", "human")
    assert p["reason"] == "DBA confirmed 15"
    upserts = {e.payload["fact"]["id"]: e.payload["fact"] for e in new if e.type == "fact.upserted"}
    assert upserts[pgs["15"]["id"]]["status"] == "current", "winner returns to current"
    assert upserts[pgs["16"]["id"]]["status"] == "rejected", "loser is rejected"
    disputes = [e.payload for e in new if e.type == "dispute.resolved"]
    assert len(disputes) == 1
    assert disputes[0]["winner_id"] == pgs["15"]["id"]
    assert disputes[0]["loser_id"] == pgs["16"]["id"]
    assert disputes[0]["decided_by"] == "human"
    assert isinstance(disputes[0]["gap"], float | int)
