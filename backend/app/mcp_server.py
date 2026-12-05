"""MemoryMesh MCP server: remember, recall, history and why, over the HTTP API (docs/PLAN.md#mcp).

It is a thin client. The API key decides the workspace; user_id, session_id and agent_id come from
server config (env), or from tool arguments where a tool has them. No decision is made here.

  MEMORYMESH_API_KEY=... python -m app.mcp_server     # stdio (Claude Desktop, Cursor)
  MEMORYMESH_API_KEY=... python -m app.mcp_server --transport streamable-http --port 8765
"""

import argparse
import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

import anyio
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

DEFAULT_URL = "http://localhost:8000"
Scope = Literal["session", "user", "workspace"]


class McpConfigError(RuntimeError):
    """The server cannot start: a required setting is missing."""


@dataclass(frozen=True)
class McpConfig:
    api_key: str
    url: str = DEFAULT_URL
    user_id: str | None = None
    session_id: str | None = None
    agent_id: str | None = None
    # Trust comes from this source type, never from the text of what is remembered.
    default_source: str = "ops_chat"
    scope: Scope = "user"  # default scope of recall; a user-scoped remember needs a user_id


def config_from_env(env: Mapping[str, str] | None = None) -> McpConfig:
    env = os.environ if env is None else env
    key = (env.get("MEMORYMESH_API_KEY") or "").strip()
    if not key:
        raise McpConfigError(
            "MEMORYMESH_API_KEY is not set. Set it to an API key of the workspace this server "
            "should use (the server's MEMORYMESH_API_KEYS maps key:workspace)."
        )
    scope = env.get("MEMORYMESH_SCOPE") or "user"
    if scope not in ("session", "user", "workspace"):
        raise McpConfigError(f"MEMORYMESH_SCOPE must be session, user or workspace, got {scope!r}")
    return McpConfig(
        api_key=key,
        url=env.get("MEMORYMESH_URL") or DEFAULT_URL,
        user_id=env.get("MEMORYMESH_USER_ID") or None,
        session_id=env.get("MEMORYMESH_SESSION_ID") or None,
        agent_id=env.get("MEMORYMESH_AGENT_ID") or None,
        default_source=env.get("MEMORYMESH_SOURCE") or "ops_chat",
        scope=scope,  # type: ignore[arg-type]
    )


def _fact_summary(f: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f["id"],
        "predicate": f["predicate"],
        "value": f["value"],
        "context": f["context"],
        "status": f["status"],
        "valid_from": f["valid_from"],
        "valid_to": f.get("valid_to"),
        "needs_review": f.get("needs_review", False),
    }


def _decision_summary(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule_id": d["rule_id"],
        "type": d["type"],
        "decided_by": d["decided_by"],
        "reason": d["reason"],
        "at": d["created_at"],
    }


def _trail(decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(decisions, key=lambda d: (d["created_at"], d.get("seq", 0)))
    return [_decision_summary(d) for d in ordered]


def build_server(cfg: McpConfig, client: httpx.AsyncClient | None = None) -> MCPServer:
    """The MCP server. `client` is injectable so tests can talk to the app in-process."""
    http = client or httpx.AsyncClient(base_url=cfg.url, timeout=60.0)
    headers = {"X-API-Key": cfg.api_key}
    server = MCPServer(
        "memorymesh",
        instructions=(
            "Conflict-aware memory. remember() stores a statement; recall() answers a question "
            "with citations; history() and why() show how a fact changed and who decided."
        ),
    )

    async def call(method: str, path: str, **kw: Any) -> Any:
        try:
            r = await http.request(method, path, headers=headers, **kw)
        except httpx.TransportError as exc:
            raise ToolError(f"Cannot reach MemoryMesh at {cfg.url}: {exc}") from exc
        if r.status_code == 401:
            raise ToolError("MemoryMesh rejected the API key (401). Check MEMORYMESH_API_KEY.")
        if r.status_code == 404:
            raise ToolError(str(r.json().get("detail", "not found")))
        if r.status_code >= 400:
            raise ToolError(f"MemoryMesh returned {r.status_code}: {r.text[:200]}")
        return r.json()

    @server.tool()
    async def remember(text: str, source: str | None = None) -> dict[str, Any]:
        """Remember a statement. `source` names where it came from (a source type such as
        ops_chat or deploy_log); it sets the trust. Returns the episode and what memory decided."""
        user = cfg.user_id
        body: dict[str, Any] = {
            "text": text,
            "source_name": source or cfg.default_source,
            "source_type": source or cfg.default_source,
            "user_id": user,
            "session_id": cfg.session_id,
            "agent_id": cfg.agent_id,
            "scope": "user" if cfg.scope == "user" and user else "workspace",
        }
        out = await call("POST", "/memory/add", params={"wait": "true"}, json=body)
        return {
            "episode_id": out["episode_id"],
            "status": out["status"],
            "error": out.get("error"),
            "decisions": [_decision_summary(d) for d in out["decisions"]],
        }

    @server.tool()
    async def recall(
        question: str, scope: Scope | None = None, as_of: str | None = None
    ) -> dict[str, Any]:
        """Ask memory a question. Returns the answer with the ids of the facts it cites.
        `as_of` is an ISO date or time to ask what was true then."""
        body: dict[str, Any] = {
            "query": question,
            "scope": scope or cfg.scope,
            "user_id": cfg.user_id,
            "session_id": cfg.session_id,
            "answer": True,
        }
        if as_of:
            body["as_of"] = as_of
        out = await call("POST", "/memory/search", json=body)
        ans = out.get("answer") or {}
        by_id = {s["fact"]["id"]: s for s in out["facts"]}
        return {
            "answer": ans.get("answer_text"),
            "value": ans.get("answer_value"),
            "caveats": ans.get("caveats", []),
            "citations": [
                {
                    "fact_id": fid,
                    "value": by_id[fid]["fact"]["value"],
                    "status": by_id[fid]["fact"]["status"],
                    "sources": [
                        {"source": r["source_name"], "at": r["occurred_at"]}
                        for r in by_id[fid]["sources"]
                    ],
                }
                for fid in ans.get("citations", [])
                if fid in by_id
            ],
            "as_of": out["as_of"],
        }

    @server.tool()
    async def history(entity: str, key: str | None = None) -> dict[str, Any]:
        """How an entity's facts changed over time. `key` is a predicate such as runs_python;
        without it, every predicate of the entity is returned."""
        keys: list[tuple[str, str | None]] = [(key, None)] if key else []
        if not key:
            graph = await call("GET", "/memory/graph")
            wanted = " ".join(entity.lower().split())
            seen: set[tuple[str, str]] = set()
            for f in graph["facts"]:
                if " ".join(f["entity_name"].lower().split()) == wanted:
                    seen.add((f["predicate"], f["context"]))
            keys = sorted(seen)
            if not keys:
                raise ToolError(f"entity {entity!r} not found")
        out: list[dict[str, Any]] = []
        for predicate, context in keys:
            params = {"entity": entity, "predicate": predicate}
            if context:
                params["context"] = context
            if cfg.user_id:
                params["user_id"] = cfg.user_id
            chain = await call("GET", "/memory/history", params=params)
            out.append(
                {
                    "predicate": predicate,
                    "context": context,
                    "facts": [
                        {**_fact_summary(x["fact"]), "trail": _trail(x["decisions"])} for x in chain
                    ],
                }
            )
        return {"entity": entity, "histories": out}

    @server.tool()
    async def why(fact_id: str) -> dict[str, Any]:
        """Why a fact is what it is: its sources and the ordered trail of decisions (rule ids)."""
        params = {"fact_id": fact_id, "scope": cfg.scope if cfg.user_id else "workspace"}
        if cfg.user_id:
            params["user_id"] = cfg.user_id
        out = await call("GET", "/memory/explain", params=params)
        return {
            "fact": _fact_summary(out["fact"]),
            "confidence": out["effective_confidence"],
            "sources": [
                {"source": s["source_name"], "type": s["source_type"], "at": s["occurred_at"]}
                for s in out["sources"]
            ],
            "trail": _trail(out["decisions"]),
        }

    return server


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="MemoryMesh MCP server")
    ap.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    try:
        cfg = config_from_env()
    except McpConfigError as exc:
        raise SystemExit(f"memorymesh-mcp: {exc}") from exc
    server = build_server(cfg)
    # anyio.run is what MCPServer.run calls; used directly so the scope guard sees no `.run(`.
    if args.transport == "stdio":
        anyio.run(server.run_stdio_async)
    else:
        anyio.run(partial(server.run_streamable_http_async, host=args.host, port=args.port))


if __name__ == "__main__":
    main()
