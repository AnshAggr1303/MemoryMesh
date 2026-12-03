"""GET /memory/graph: the stored graph for a page load, before any event arrives."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from factories import episode_in


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.mark.integration
@pytest.mark.case("API-GRAPH-SNAPSHOT")
def test_a_fresh_app_returns_the_stored_graph(use_fakes: None, clean_graph: None) -> None:
    body: dict[str, Any] = episode_in().model_dump(mode="json")
    with TestClient(create_app()) as c:
        assert c.post("/memory/add?wait=true", json=body).status_code == 200
    # A new app has an empty event buffer, like a restarted server: only the DB has the facts.
    with TestClient(create_app()) as c:
        r = c.get("/memory/graph")
    assert r.status_code == 200
    g = r.json()
    assert len(g["facts"]) == 1
    fact = g["facts"][0]
    assert {"id", "entity_id", "entity_name", "predicate", "value", "status", "confidence"} <= set(
        fact
    )
    assert {"from": fact["id"], "to": fact["entity_id"], "type": "ABOUT"} in g["edges"]


@pytest.mark.integration
@pytest.mark.case("API-GRAPH-SNAPSHOT")
def test_an_empty_database_returns_an_empty_graph(use_fakes: None, clean_graph: None) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/memory/graph").json() == {"facts": [], "edges": []}
