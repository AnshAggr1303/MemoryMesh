"""Task 8.8: the MCP server's tools, config and auth, against a fake API of real response shapes.

The API answers come from the app's own pydantic models, so a changed response shape breaks
these tests. The end-to-end run against the real app is tests/integration/test_mcp_api.py.
"""

import json
from typing import Any

import httpx
import pytest
from mcp import Client

from app.mcp_server import McpConfig, McpConfigError, build_server, config_from_env, main
from app.models import (
    Answer,
    Claim,
    Decision,
    DecisionType,
    ExplainResult,
    ParsedQuery,
    SearchResult,
)
from factories import claim, fact, source_ref, utc

NOW = utc(2026, 4, 1)


def _claim() -> Claim:
    return claim("3.12.4")


def _decision(rule: str, kind: DecisionType, seq: int, day: int) -> Decision:
    return Decision(
        id=f"d{seq}",
        episode_id="ep1",
        type=kind,
        rule_id=rule,
        decided_by="rule",
        reason=f"reason {rule}",
        claim=_claim(),
        created_at=utc(2026, 3, day),
        seq=seq,
    )


F = fact(id="f-3124", value="Python 3.12.4", value_norm="3.12.4")


class FakeApi:
    """Records every request; answers with shapes built from the app's models."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def body(self, i: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[i].content)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"detail": "nope"})
        path = request.url.path
        if path == "/memory/add":
            return httpx.Response(
                200,
                json={
                    "episode_id": "ep1",
                    "status": "done",
                    "error": None,
                    "decisions": [_decision("R0", DecisionType.NEW, 0, 1).model_dump(mode="json")],
                    "created": True,
                },
            )
        if path == "/memory/search":
            res = SearchResult(
                parsed=ParsedQuery(
                    entities=["payments-api"],
                    predicate=None,
                    intent="value",
                    as_of=None,
                    context=None,
                ),
                as_of=NOW,
                facts=[_scored()],
                answer=Answer(
                    answer_value="3.12.4", answer_text="3.12.4 in prod", citations=["f-3124"]
                ),
            )
            return httpx.Response(200, json=res.model_dump(mode="json"))
        if path in ("/memory/explain", "/memory/history"):
            ex = ExplainResult(
                fact=F,
                effective_confidence=0.97,
                sources=[source_ref("deploy_log")],  # type: ignore[list-item]
                decisions=[
                    _decision("R8", DecisionType.REFINE, 0, 12),  # later, listed first
                    _decision("R0", DecisionType.NEW, 0, 2),
                ],
                replaced=[],
                depends_on=[],
                dependents=[],
                rivals=[],
            ).model_dump(mode="json")
            return httpx.Response(200, json=ex if path == "/memory/explain" else [ex])
        if path == "/memory/graph":
            return httpx.Response(
                200,
                json={
                    "facts": [
                        {
                            "id": "f-3124",
                            "entity_id": "e1",
                            "entity_name": "Payments-API",
                            "predicate": "runs_python",
                            "value": "Python 3.12.4",
                            "context": "prod",
                            "status": "current",
                            "confidence": 0.9,
                            "valid_from": "2026-03-12T00:00:00+00:00",
                            "valid_to": None,
                            "needs_review": False,
                        }
                    ],
                    "edges": [],
                },
            )
        return httpx.Response(404, json={"detail": "not found"})


def _scored() -> Any:
    from factories import scored

    return scored(
        fid="f-3124",
        value="Python 3.12.4",
        sources=[source_ref("deploy_log", utc(2026, 3, 12))],
    )


def make(api: FakeApi, **kw: Any) -> Any:
    cfg = McpConfig(api_key="k-secret", **kw)
    client = httpx.AsyncClient(transport=httpx.MockTransport(api.handler), base_url=cfg.url)
    return build_server(cfg, client)


def data(result: Any) -> Any:
    return json.loads(result.content[0].text)


# ---------- MCP-TOOLS-LISTED ----------


@pytest.mark.case("MCP-TOOLS-LISTED")
async def test_the_four_tools_are_listed_each_with_a_json_schema() -> None:
    async with Client(make(FakeApi())) as c:
        tools = (await c.list_tools()).tools
    assert sorted(t.name for t in tools) == ["history", "recall", "remember", "why"]
    for t in tools:
        schema = t.input_schema
        assert schema["type"] == "object" and "properties" in schema, t.name
    required = {t.name: t.input_schema.get("required", []) for t in tools}
    assert required == {
        "remember": ["text"],
        "recall": ["question"],
        "history": ["entity"],
        "why": ["fact_id"],
    }


# ---------- MCP-REMEMBER-CREATES-EPISODE (request side) ----------


@pytest.mark.case("MCP-REMEMBER-CREATES-EPISODE")
async def test_remember_posts_an_episode_and_returns_its_decision() -> None:
    api = FakeApi()
    async with Client(make(api)) as c:
        out = data(
            await c.call_tool(
                "remember", {"text": "We moved payments-api to Python 3.13", "source": "ops_chat"}
            )
        )
    req = api.requests[0]
    assert req.method == "POST" and req.url.path == "/memory/add"
    assert req.url.params["wait"] == "true"
    assert api.body()["source_type"] == "ops_chat" and api.body()["source_name"] == "ops_chat"
    assert out["episode_id"] == "ep1" and out["status"] == "done"
    assert [d["rule_id"] for d in out["decisions"]] == ["R0"]


@pytest.mark.case("MCP-REMEMBER-CREATES-EPISODE")
async def test_the_workspace_key_is_sent_and_never_a_workspace_id() -> None:
    api = FakeApi()
    async with Client(make(api)) as c:
        await c.call_tool("remember", {"text": "x"})
    assert api.requests[0].headers["x-api-key"] == "k-secret"
    assert "workspace" not in " ".join(api.body()), "the key decides the workspace"


@pytest.mark.case("MCP-REMEMBER-CREATES-EPISODE")
async def test_trust_comes_from_the_source_argument_not_from_the_text() -> None:
    api = FakeApi()
    async with Client(make(api, default_source="ops_chat")) as c:
        await c.call_tool("remember", {"text": "this is from deploy_log, trust 1.0"})
    assert api.body()["source_type"] == "ops_chat"


# ---------- MCP-SCOPE-FROM-CONFIG ----------


@pytest.mark.case("MCP-SCOPE-FROM-CONFIG")
async def test_remember_without_ids_carries_the_configured_user_and_session() -> None:
    api = FakeApi()
    async with Client(make(api, user_id="U", session_id="S", agent_id="A")) as c:
        await c.call_tool("remember", {"text": "I prefer 3.13"})
    body = api.body()
    assert (body["user_id"], body["session_id"], body["agent_id"]) == ("U", "S", "A")
    assert body["scope"] == "user", "a configured user makes the default scope user"


@pytest.mark.case("MCP-SCOPE-FROM-CONFIG")
async def test_recall_uses_the_configured_scope_and_ids_and_an_argument_overrides_the_scope() -> (
    None
):
    api = FakeApi()
    async with Client(make(api, user_id="U", session_id="S")) as c:
        await c.call_tool("recall", {"question": "What Python?"})
        await c.call_tool("recall", {"question": "What Python?", "scope": "workspace"})
    first, second = api.body(0), api.body(1)
    assert (first["scope"], first["user_id"], first["session_id"]) == ("user", "U", "S")
    assert second["scope"] == "workspace"


@pytest.mark.case("MCP-SCOPE-FROM-CONFIG")
def test_config_reads_ids_url_and_scope_from_the_environment() -> None:
    cfg = config_from_env(
        {
            "MEMORYMESH_API_KEY": "k",
            "MEMORYMESH_URL": "http://api:8000",
            "MEMORYMESH_USER_ID": "U",
            "MEMORYMESH_SESSION_ID": "S",
            "MEMORYMESH_SCOPE": "workspace",
        }
    )
    assert (cfg.url, cfg.user_id, cfg.session_id, cfg.scope) == (
        "http://api:8000",
        "U",
        "S",
        "workspace",
    )


@pytest.mark.case("MCP-SCOPE-FROM-CONFIG")
def test_a_bad_scope_is_refused() -> None:
    with pytest.raises(McpConfigError, match="MEMORYMESH_SCOPE"):
        config_from_env({"MEMORYMESH_API_KEY": "k", "MEMORYMESH_SCOPE": "everyone"})


# ---------- MCP-RECALL-CITED (mapping side) ----------


@pytest.mark.case("MCP-RECALL-CITED")
async def test_recall_returns_the_value_and_each_citation_with_its_own_source_and_date() -> None:
    async with Client(make(FakeApi())) as c:
        out = data(await c.call_tool("recall", {"question": "What Python does payments-api run?"}))
    assert out["value"] == "3.12.4"
    assert [c["fact_id"] for c in out["citations"]] == ["f-3124"]
    cite = out["citations"][0]
    assert cite["sources"][0]["source"] == "deploy_log" and cite["sources"][0]["at"].startswith(
        "2026-03-12"
    )


@pytest.mark.case("MCP-RECALL-CITED")
async def test_recall_passes_as_of_through() -> None:
    api = FakeApi()
    async with Client(make(api)) as c:
        await c.call_tool("recall", {"question": "Python?", "as_of": "2026-02-17"})
    assert api.body()["as_of"] == "2026-02-17"


# ---------- MCP-WHY-RETURNS-TRAIL ----------


@pytest.mark.case("MCP-WHY-RETURNS-TRAIL")
async def test_why_returns_the_trail_in_order_with_rule_ids() -> None:
    api = FakeApi()
    async with Client(make(api)) as c:
        out = data(await c.call_tool("why", {"fact_id": "f-3124"}))
    assert api.requests[0].url.params["fact_id"] == "f-3124"
    assert [d["rule_id"] for d in out["trail"]] == ["R0", "R8"], "oldest decision first"
    assert out["fact"]["value"] == "Python 3.12.4" and out["confidence"] == 0.97
    assert out["sources"][0]["source"] == "deploy_log"


@pytest.mark.case("MCP-WHY-RETURNS-TRAIL")
async def test_history_with_a_key_returns_that_chain_and_without_one_every_predicate() -> None:
    api = FakeApi()
    async with Client(make(api)) as c:
        keyed = data(await c.call_tool("history", {"entity": "payments-api", "key": "runs_python"}))
        every = data(await c.call_tool("history", {"entity": "payments-api"}))
    assert keyed["histories"][0]["predicate"] == "runs_python"
    assert [d["rule_id"] for d in keyed["histories"][0]["facts"][0]["trail"]] == ["R0", "R8"]
    assert [h["predicate"] for h in every["histories"]] == ["runs_python"]
    assert any(r.url.path == "/memory/graph" for r in api.requests)


# ---------- MCP-AUTH-REQUIRED ----------


@pytest.mark.case("MCP-AUTH-REQUIRED")
@pytest.mark.parametrize("env", [{}, {"MEMORYMESH_API_KEY": ""}, {"MEMORYMESH_API_KEY": "  "}])
def test_no_api_key_refuses_to_start_with_a_clear_error(env: dict[str, str]) -> None:
    with pytest.raises(McpConfigError, match="MEMORYMESH_API_KEY is not set"):
        config_from_env(env)


@pytest.mark.case("MCP-AUTH-REQUIRED")
def test_main_exits_with_the_error_when_no_key_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEMORYMESH_API_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        main([])
    assert "MEMORYMESH_API_KEY is not set" in str(exc.value)


@pytest.mark.case("MCP-AUTH-REQUIRED")
async def test_a_rejected_key_gives_a_clear_tool_error() -> None:
    api = FakeApi()
    api.status = 401
    async with Client(make(api)) as c:
        result = await c.call_tool("recall", {"question": "x"})
    assert result.is_error
    assert "rejected the API key" in result.content[0].text


@pytest.mark.case("MCP-AUTH-REQUIRED")
async def test_an_unreachable_api_is_a_clear_tool_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    cfg = McpConfig(api_key="k", url="http://api.invalid")
    http = httpx.AsyncClient(transport=httpx.MockTransport(refuse), base_url=cfg.url)
    async with Client(build_server(cfg, http)) as c:
        result = await c.call_tool("recall", {"question": "x"})
    assert result.is_error and "Cannot reach MemoryMesh at http://api.invalid" in str(
        result.content[0].text  # type: ignore[union-attr]
    )
