"""Idempotent ingest (spec 1.8): same source_name + occurred_at + text is one episode."""

import hashlib
from collections.abc import Callable
from typing import Any

import pytest

from app.clock import FixedClock
from app.registry import load_registry
from app.write.ingest import ingest
from factories import episode_in, utc


@pytest.mark.integration
@pytest.mark.case("DB-INGEST-IDEMPOTENT")
def test_same_content_ingested_twice_returns_same_episode_and_creates_one_node(
    clean_graph: None, run_db: Callable[..., Any]
) -> None:
    ep_in = episode_in()
    clock = FixedClock(utc(2026, 1, 6))

    async def go(driver: Any) -> tuple[Any, bool, Any, bool, int]:
        reg = load_registry()
        first, c1 = await ingest(driver, ep_in, clock, reg)
        clock.t = utc(2026, 1, 7)  # a later clock must not make the content differ
        second, c2 = await ingest(driver, ep_in, clock, reg)
        async with driver.session() as s:
            res = await s.run("MATCH (e:Episode) RETURN count(e) AS n")
            n = (await res.single())["n"]
        return first, c1, second, c2, n

    first, c1, second, c2, n = run_db(go)
    expected_hash = hashlib.sha256(
        (ep_in.source_name + utc(2026, 1, 5).isoformat() + ep_in.text).encode()
    ).hexdigest()
    assert c1 is True, "first ingest must report created"
    assert c2 is False, "idempotent ingest: re-adding must report created=False"
    assert second.id == first.id, "idempotent ingest: same content must return the same episode id"
    assert first.content_hash == expected_hash, "content_hash = sha256(source+occurred_at+text)"
    assert first.status == "pending", "a new episode starts pending"
    assert first.trust == pytest.approx(0.90, abs=0.005)
    assert n == 1, "idempotent ingest: exactly one Episode node"


@pytest.mark.integration
@pytest.mark.case("DB-INGEST-DIFFERENT-OCCURRED-AT")
def test_same_text_on_another_day_is_a_new_episode(
    clean_graph: None, run_db: Callable[..., Any]
) -> None:
    clock = FixedClock(utc(2026, 1, 6))

    async def go(driver: Any) -> tuple[Any, bool, Any, bool]:
        reg = load_registry()
        a, ca = await ingest(driver, episode_in(occurred_at=utc(2026, 1, 5)), clock, reg)
        b, cb = await ingest(driver, episode_in(occurred_at=utc(2026, 1, 20)), clock, reg)
        return a, ca, b, cb

    a, ca, b, cb = run_db(go)
    assert ca is True and cb is True, "a different occurred_at is new content"
    assert a.id != b.id and a.content_hash != b.content_hash


@pytest.mark.integration
@pytest.mark.case("DB-DATETIME-NAIVE-IS-UTC")
def test_naive_occurred_at_is_utc_and_dedupes_with_the_aware_equivalent(
    clean_graph: None, run_db: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import time
    from datetime import UTC, datetime

    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    clock = FixedClock(utc(2026, 1, 6))
    naive = episode_in(occurred_at=datetime(2026, 1, 5))  # no timezone at all
    aware = episode_in(occurred_at=utc(2026, 1, 5))

    async def go(driver: Any) -> tuple[Any, bool, Any, bool]:
        reg = load_registry()
        a, ca = await ingest(driver, naive, clock, reg)
        b, cb = await ingest(driver, aware, clock, reg)
        return a, ca, b, cb

    try:
        a, ca, b, cb = run_db(go)
    finally:
        monkeypatch.undo()
        time.tzset()
    assert a.occurred_at == datetime(2026, 1, 5, tzinfo=UTC), "naive input is UTC, not server-local"
    assert ca is True and cb is False, "the same instant, written two ways, is one episode"
    assert a.id == b.id
