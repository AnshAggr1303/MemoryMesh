"""Task 3.4: the event stream of a full seed replay E1-E11 (spec 2G, 3.1). Fakes only."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_seed_replay import _db, _rows, _wipe

from app.clock import FixedClock
from app.config import get_settings
from app.events import Event
from app.main import create_app
from seed_files import load_timeline

ALL_TYPES = {
    "episode.received",
    "claims.extracted",
    "entity.resolved",
    "decision.made",
    "fact.upserted",
    "edge.created",
    "edge.removed",
    "propagation.applied",
    "dispute.resolved",
    "episode.done",
}
FACTVIEW_KEYS = {
    "id", "entity_id", "entity_name", "predicate", "value", "context",
    "status", "confidence", "valid_from", "valid_to", "needs_review",
}  # fmt: skip


@dataclass
class Run:
    events: list[Event]
    episode_ids: dict[str, str]  # seed id -> episode id
    stored: dict[str, dict[str, Any]]  # fact id -> props + entity


def _iso(s: str | None) -> datetime | None:
    return None if s is None else datetime.fromisoformat(s.replace("Z", "+00:00"))


@pytest.fixture(scope="module")
def run(neo4j_conn: dict[str, str]) -> Iterator[Run]:
    _wipe(neo4j_conn)
    episodes = load_timeline()
    clock = FixedClock(episodes[0].occurred_at)
    ids: dict[str, str] = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("USE_FAKES", "1")
        get_settings.cache_clear()
        try:
            with TestClient(create_app(clock=clock)) as c:
                for ep in episodes:
                    clock.t = ep.occurred_at
                    r = c.post(
                        "/memory/add?wait=true",
                        json={
                            "text": ep.text,
                            "source_name": ep.source_name,
                            "source_type": ep.source_type,
                            "occurred_at": ep.occurred_at.isoformat(),
                        },
                    )
                    assert r.json()["status"] == "done", f"{ep.id}: {r.text}"
                    ids[ep.id] = r.json()["episode_id"]
                events = c.app.state.events.since(0)
        finally:
            get_settings.cache_clear()

    async def _read(driver: Any) -> dict[str, dict[str, Any]]:
        rows = await _rows(
            driver,
            "MATCH (f:Fact)-[:ABOUT]->(e:Entity) RETURN f {.*, embedding: null} AS f, "
            "e.name AS entity",
        )
        return {r["f"]["id"]: {**r["f"], "entity": r["entity"]} for r in rows}

    yield Run(events, ids, _db(neo4j_conn, _read))


def of(run: Run, type_: str, seed_id: str | None = None) -> list[Event]:
    out = [e for e in run.events if e.type == type_]
    if seed_id is not None:
        out = [e for e in out if e.payload.get("episode_id") == run.episode_ids[seed_id]]
    return out


@pytest.mark.integration
@pytest.mark.case("EVT-ORDERED-SEQ")
def test_seq_is_strictly_increasing_from_1_with_no_gaps_over_the_whole_replay(run: Run) -> None:
    seqs = [e.seq for e in run.events]
    assert len(seqs) > 11, "premise: the replay produced events"
    assert seqs == list(range(1, len(seqs) + 1)), "seq must run 1..n with no gaps or repeats"


@pytest.mark.integration
@pytest.mark.case("EVT-DECISION-PAYLOAD")
def test_e6_decision_made_is_reject_r6_gap_044_by_rule(run: Run) -> None:
    got = of(run, "decision.made", "E6")
    assert len(got) == 1, "E6 makes exactly one decision"
    p = got[0].payload
    assert p["type"] == "REJECT"
    assert p["rule_id"] == "R6"
    assert p["gap"] == pytest.approx(0.44, abs=0.005)
    assert p["decided_by"] == "rule"


@pytest.mark.integration
@pytest.mark.case("EVT-DECISION-PAYLOAD")
def test_decision_made_payload_has_the_documented_keys(run: Run) -> None:
    want = {
        "decision_id", "episode_id", "type", "rule_id", "decided_by", "reason",
        "relation", "gap", "new_fact_id", "affected_fact_ids",
    }  # fmt: skip
    for e in of(run, "decision.made"):
        assert set(e.payload) == want, f"seq {e.seq} decision.made keys"


@pytest.mark.integration
@pytest.mark.case("EVT-E11-DECISIONS-AND-DISPUTE")
def test_e11_emits_duplicate_r3_then_resolve_r13_then_dispute_resolved(run: Run) -> None:
    ds = of(run, "decision.made", "E11")
    assert [(e.payload["type"], e.payload["rule_id"]) for e in ds] == [
        ("DUPLICATE", "R3"),
        ("RESOLVE", "R13"),
    ]
    disputes = [e for e in run.events if e.type == "dispute.resolved"]
    assert len(disputes) == 1, "the seed settles exactly one dispute"
    assert disputes[0].seq > ds[1].seq, "dispute.resolved follows the R13 decision.made"
    p = disputes[0].payload
    assert set(p) == {"winner_id", "loser_id", "decided_by", "gap"}
    assert p["winner_id"] in ds[1].payload["affected_fact_ids"]
    assert p["loser_id"] in ds[1].payload["affected_fact_ids"]


@pytest.mark.integration
@pytest.mark.case("EVT-SEED-ALL-TYPES")
def test_replay_emits_every_event_type_except_episode_failed(run: Run) -> None:
    got = {e.type for e in run.events}
    assert got == ALL_TYPES, f"missing {ALL_TYPES - got}, unexpected {got - ALL_TYPES}"


@pytest.mark.integration
@pytest.mark.case("EVT-EPISODE-LIFECYCLE")
def test_each_episode_received_precedes_its_done_and_done_lists_its_decisions(run: Run) -> None:
    for seed_id, eid in run.episode_ids.items():
        rec = of(run, "episode.received", seed_id)
        done = of(run, "episode.done", seed_id)
        assert len(rec) == 1 and len(done) == 1, f"{seed_id}: one received and one done"
        assert rec[0].seq < done[0].seq, f"{seed_id}: received must precede done"
        made = [e.payload["decision_id"] for e in of(run, "decision.made", seed_id)]
        assert done[0].payload["decisions"] == made, f"{seed_id}: done.decisions"
        assert isinstance(done[0].payload["ms"], int) and done[0].payload["ms"] >= 0
        assert done[0].payload["episode_id"] == eid


@pytest.mark.integration
@pytest.mark.case("EVT-EPISODE-LIFECYCLE")
def test_episode_received_payload_has_80_char_preview(run: Run) -> None:
    e1 = of(run, "episode.received", "E1")[0].payload
    assert set(e1) == {
        "episode_id",
        "source_name",
        "source_type",
        "trust",
        "occurred_at",
        "text_preview",
    }
    text = load_timeline()[0].text
    assert e1["text_preview"] == text[:80]


@pytest.mark.integration
@pytest.mark.case("EVT-FACT-STATE-IS-FINAL")
def test_fact_upserted_carries_exactly_the_factview_keys(run: Run) -> None:
    ups = of(run, "fact.upserted")
    assert ups, "premise"
    for e in ups:
        assert set(e.payload["fact"]) == FACTVIEW_KEYS, f"seq {e.seq}: FactView keys"


@pytest.mark.integration
@pytest.mark.case("EVT-FACT-STATE-IS-FINAL")
def test_last_fact_upserted_of_every_fact_equals_its_stored_state(run: Run) -> None:
    last: dict[str, dict[str, Any]] = {}
    for e in of(run, "fact.upserted"):
        last[e.payload["fact"]["id"]] = e.payload["fact"]
    assert set(last) == set(run.stored), "every stored fact must have been upserted"
    for fid, view in last.items():
        s = run.stored[fid]
        label = f"{s['predicate']}/{s['context']}={s['value']}"
        assert view["status"] == s["status"], f"{label}: status"
        assert view["confidence"] == pytest.approx(s["confidence"], abs=0.005), label
        assert view["entity_name"] == s["entity"] and view["entity_id"] == s["entity_id"]
        assert (view["predicate"], view["value"], view["context"]) == (
            s["predicate"], s["value"], s["context"],
        )  # fmt: skip
        assert _iso(view["valid_from"]) == s["valid_from"], f"{label}: valid_from"
        assert _iso(view["valid_to"]) == s.get("valid_to"), f"{label}: valid_to"
        assert bool(view["needs_review"]) == bool(s.get("needs_review", False)), label


@pytest.mark.integration
@pytest.mark.case("EVT-EDGE-CREATED-ONCE-PER-TRANSACTION")
def test_no_edge_is_created_twice_in_one_claim_transaction(run: Run) -> None:
    seen: set[tuple[str, str, str]] = set()
    for e in run.events:
        if e.type in ("entity.resolved", "episode.done"):  # a new claim's transaction follows
            seen = set()
        if e.type == "edge.created":
            edge = (e.payload["from"], e.payload["to"], e.payload["type"])
            assert edge not in seen, f"{edge} announced twice in one transaction (seq {e.seq})"
            seen.add(edge)
