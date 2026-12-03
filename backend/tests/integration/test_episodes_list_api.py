"""GET /memory/episodes and POST /memory/replay-seed: what the Episodes page shows."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from factories import episode_in

NEWER = datetime(2026, 3, 2, tzinfo=UTC)
OLDER = datetime(2026, 1, 5, tzinfo=UTC)


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.mark.integration
@pytest.mark.case("API-EPISODES-LIST")
def test_episodes_list_newest_first_with_decisions(use_fakes: None, clean_graph: None) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/memory/episodes").json() == []
        # The older episode goes in last, so insertion order differs from occurred_at order.
        newer = c.post(
            "/memory/add?wait=true", json=episode_in(occurred_at=NEWER).model_dump(mode="json")
        ).json()
        older = c.post(
            "/memory/add?wait=true",
            json=episode_in(text="Another note.", occurred_at=OLDER).model_dump(mode="json"),
        ).json()
        rows = c.get("/memory/episodes").json()
    assert [r["id"] for r in rows] == [newer["episode_id"], older["episode_id"]]
    row = rows[0]
    assert {"id", "text", "source_name", "source_type", "trust", "occurred_at", "status"} <= set(
        row
    )
    assert row["status"] == "done"
    assert [d["type"] for d in row["decisions"]] == ["NEW"]


@pytest.mark.integration
@pytest.mark.case("API-REPLAY-SEED")
def test_replay_seed_stores_the_timeline_once(use_fakes: None, clean_graph: None) -> None:
    with TestClient(create_app()) as c:
        first = c.post("/memory/replay-seed")
        assert first.status_code == 200
        assert first.json() == {"added": 11}
        assert c.post("/memory/replay-seed").json() == {"added": 0}
        rows = c.get("/memory/episodes").json()
    assert len(rows) == 11
    assert all(r["status"] == "done" for r in rows)
