import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.mark.case("API-CORS-CONSOLE-ORIGIN")
def test_console_origin_allowed_other_origin_not() -> None:
    # No lifespan: the CORS middleware answers a preflight before any route runs.
    c = TestClient(create_app())
    ask = {"Access-Control-Request-Method": "GET"}
    ok = c.options("/memory/events", headers={"Origin": "http://localhost:3000", **ask})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    bad = c.options("/memory/events", headers={"Origin": "http://evil.example", **ask})
    assert "access-control-allow-origin" not in bad.headers
