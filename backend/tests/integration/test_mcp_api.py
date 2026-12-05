"""Task 8.8: the MCP tools end to end against the real app on the replayed seed (fakes only).

The MCP server talks to the FastAPI app in-process (ASGI transport), exactly as it would over
HTTP, and a real MCP client talks to the server in-process. The seed is replayed once per module.
"""

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from authkeys import TEST_API_KEY
from mcp import Client
from test_answer_api import AnswerOnlyClient, _reply
from test_retrieve import NOW, QUESTIONS, _replay

from app.clock import FixedClock
from app.main import create_app
from app.mcp_server import McpConfig, build_server
from fakes import HashEmbedder

Q1 = QUESTIONS["q1"]["question"]


@pytest.fixture(scope="module")
def seeded(neo4j_conn: dict[str, str]) -> Iterator[None]:
    _replay(neo4j_conn)
    yield


@asynccontextmanager
async def session(
    api_key: str = TEST_API_KEY, llm: AnswerOnlyClient | None = None
) -> AsyncIterator[Client]:
    """App, MCP server and client in ONE task: anyio cancel scopes cannot be entered in a pytest
    fixture's setup task and left in its teardown task, so no fixture holds the client."""
    reply = _reply("3.12.4", "payments-api runs Python 3.12.4 in prod [F1]", ["F1"])
    app = create_app(
        clock=FixedClock(NOW), embed=HashEmbedder(), llm=llm or AnswerOnlyClient(reply)
    )
    async with app.router.lifespan_context(app):
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")
        async with Client(build_server(McpConfig(api_key=api_key), http)) as client:
            yield client


def data(result: Any) -> Any:
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


@pytest.mark.integration
@pytest.mark.case("MCP-RECALL-CITED")
async def test_recall_answers_3_12_4_with_at_least_one_citation(seeded: None) -> None:
    async with session() as mcp:
        out = data(await mcp.call_tool("recall", {"question": Q1}))
    assert out["value"] == "3.12.4"
    assert len(out["citations"]) >= 1
    cite = out["citations"][0]
    assert cite["value"].endswith("3.12.4") and cite["sources"], "a citation names its sources"


@pytest.mark.integration
@pytest.mark.case("MCP-WHY-RETURNS-TRAIL")
async def test_why_returns_the_decision_trail_with_rule_ids_in_order(seeded: None) -> None:
    async with session() as mcp:
        fact_id = data(await mcp.call_tool("recall", {"question": Q1}))["citations"][0]["fact_id"]
        out = data(await mcp.call_tool("why", {"fact_id": fact_id}))
    trail = out["trail"]
    assert trail and all(d["rule_id"] for d in trail)
    assert [d["at"] for d in trail] == sorted(d["at"] for d in trail), "oldest decision first"
    assert out["fact"]["value"].endswith("3.12.4")


@pytest.mark.integration
@pytest.mark.case("MCP-WHY-RETURNS-TRAIL")
async def test_history_of_python_runs_from_3_10_to_3_12_4(seeded: None) -> None:
    async with session() as mcp:
        out = data(await mcp.call_tool("history", {"entity": "payments-api", "key": "runs_python"}))
    values = [f["value"] for f in out["histories"][0]["facts"]]
    assert any(v.endswith("3.12.4") for v in values) and any(v.endswith("3.10") for v in values)


@pytest.mark.integration
@pytest.mark.case("MCP-WHY-RETURNS-TRAIL")
async def test_an_unknown_fact_is_a_clear_tool_error(seeded: None) -> None:
    async with session() as mcp:
        result = await mcp.call_tool("why", {"fact_id": "no-such-fact"})
    assert result.is_error and "not found" in result.content[0].text


@pytest.mark.integration
@pytest.mark.case("MCP-AUTH-REQUIRED")
async def test_a_wrong_key_is_refused_with_a_clear_error(seeded: None) -> None:
    async with session(api_key="wrong") as client:
        result = await client.call_tool("recall", {"question": Q1})
    assert result.is_error and "rejected the API key" in result.content[0].text
