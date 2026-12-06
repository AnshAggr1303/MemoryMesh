"""Task 8.8: remember() through MCP creates an episode in the real app (own empty graph)."""

import json
from typing import Any

import httpx
import pytest
from authkeys import TEST_API_KEY
from mcp import Client

from app.main import create_app
from app.mcp_server import McpConfig, build_server
from app.models import Claim, Episode
from factories import claim


class StubExtractor:
    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        return [claim("3.13")]


@pytest.mark.integration
@pytest.mark.case("MCP-REMEMBER-CREATES-EPISODE")
async def test_remember_creates_an_episode_and_returns_its_decision(clean_graph: None) -> None:
    app = create_app(extractor=StubExtractor())
    async with app.router.lifespan_context(app):
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")
        cfg = McpConfig(api_key=TEST_API_KEY, user_id="u1", session_id="s1")
        async with Client(build_server(cfg, http)) as client:
            result = await client.call_tool(
                "remember", {"text": "We moved payments-api to Python 3.13", "source": "ops_chat"}
            )
        assert not result.is_error, result.content
        out: dict[str, Any] = json.loads(result.content[0].text)
        assert out["status"] == "done" and out["decisions"][0]["type"] == "NEW"
        got = await http.get(
            f"/memory/episodes/{out['episode_id']}", headers={"X-API-Key": TEST_API_KEY}
        )
    assert got.status_code == 200 and got.json()["status"] == "done"
