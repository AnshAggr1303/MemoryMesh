"""Task 7.5: the key gate in front of every route. The gate answers before any DB access, so the
app runs without its lifespan (no Neo4j) and a missing driver would show up as a 500, not a 401."""

import logging
from typing import Any

import pytest
from auth_helpers import KEYS, key, set_keys
from fastapi.testclient import TestClient

from app.main import create_app

SECRET = "sk-very-secret-value-123"


def anon_client() -> TestClient:
    c = TestClient(create_app(), raise_server_exceptions=False)
    c.headers.pop("X-API-Key")
    return c


def guarded_routes() -> list[tuple[str, str]]:
    """Every (method, path) the app documents, bar the open health check."""
    out = []
    for path, ops in create_app().openapi()["paths"].items():
        if path == "/admin/health":
            continue
        concrete = path.replace("{user_id}", "u").replace("{episode_id}", "e")
        out += [(m.upper(), concrete) for m in ops]
    return sorted(out)


def call(c: TestClient, method: str, path: str, **kw: Any) -> Any:
    body = {"json": {}} if method in {"POST", "PUT", "PATCH"} else {}
    return c.request(method, path, **body, **kw)


@pytest.mark.case("AUTH-MISSING-KEY-401")
def test_the_route_walk_covers_the_memory_admin_and_baseline_routes() -> None:
    paths = {p for _, p in guarded_routes()}
    assert {
        "/memory/add",
        "/memory/events",
        "/admin/drain",
        "/baseline/ask",
        "/memory/users/u",
    } <= paths


@pytest.mark.case("AUTH-MISSING-KEY-401")
@pytest.mark.parametrize(("method", "path"), guarded_routes())
def test_every_route_but_health_answers_401_without_a_key(method: str, path: str) -> None:
    r = call(anon_client(), method, path)
    assert r.status_code == 401, f"{method} {path} must require X-API-Key"


@pytest.mark.case("AUTH-MISSING-KEY-401")
@pytest.mark.parametrize("path", ["/memory/graph", "/memory/episodes"])
def test_an_empty_key_header_is_401(path: str) -> None:
    r = call(anon_client(), "GET", path, headers={"X-API-Key": ""})
    assert r.status_code == 401, "an empty key is a missing key"


@pytest.mark.case("AUTH-MISSING-KEY-401")
def test_with_no_keys_configured_even_a_key_is_401(monkeypatch: pytest.MonkeyPatch) -> None:
    set_keys(monkeypatch, "")
    r = call(anon_client(), "GET", "/memory/graph", headers=key("anything"))
    assert r.status_code == 401, "no keys configured must fail closed, not open"


@pytest.mark.case("AUTH-WRONG-KEY-401")
def test_unknown_key_on_ask_is_401() -> None:
    # The case says /memory/ask; the question endpoint is POST /memory/search.
    r = anon_client().post("/memory/search", json={"query": "x"}, headers=key("wrong"))
    assert r.status_code == 401, "an unknown key is refused"


@pytest.mark.case("AUTH-WRONG-KEY-401")
@pytest.mark.parametrize("path", ["/memory/graph", "/memory/episodes", "/memory/events"])
def test_unknown_key_is_401_on_reads(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_keys(monkeypatch, KEYS)
    r = call(anon_client(), "GET", path, headers=key("wrong"))
    assert r.status_code == 401, "an unknown key is refused"


@pytest.mark.case("AUTH-KEY-NOT-LOGGED")
def test_401_body_and_logs_never_contain_the_submitted_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "app"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    r = call(anon_client(), "GET", "/memory/graph", headers=key(SECRET))
    assert r.status_code == 401
    assert SECRET not in r.text, "the 401 body must not echo the key"
    assert SECRET not in str(dict(r.headers)), "no response header may echo the key"
    assert SECRET not in caplog.text, "the rejected key must not be logged"
