# MemoryMesh over MCP

The MCP server is a thin client of the HTTP API. The API key decides the workspace; nothing in a
tool call can change it. Tools:

| Tool | What it does |
| --- | --- |
| `remember(text, source?)` | Stores a statement. `source` is a source type (`ops_chat`, `deploy_log`, ...) and sets the trust; the text can never change it. Returns what memory decided. |
| `recall(question, scope?, as_of?)` | Answers a question with the ids of the facts it cites. `scope` is `session`, `user` or `workspace`; `as_of` asks what was true on a date. |
| `history(entity, key?)` | How an entity's facts changed (`key` is a predicate such as `runs_python`; omit it for all). |
| `why(fact_id)` | A fact's sources and the ordered trail of decisions with their rule ids. |

## Configuration (environment)

| Variable | Meaning |
| --- | --- |
| `MEMORYMESH_API_KEY` | **Required.** A key of the workspace to use (the API maps `MEMORYMESH_API_KEYS=key:workspace`). The server refuses to start without it. |
| `MEMORYMESH_URL` | API base URL, default `http://localhost:8000`. |
| `MEMORYMESH_USER_ID`, `MEMORYMESH_SESSION_ID`, `MEMORYMESH_AGENT_ID` | Attached to every `remember` and used by `recall`. |
| `MEMORYMESH_SCOPE` | Default scope: `user` (default), `session` or `workspace`. A user-scoped `remember` needs a user id. |
| `MEMORYMESH_SOURCE` | Source type `remember` uses when none is given, default `ops_chat`. |

## Claude Desktop (stdio)

Add to `claude_desktop_config.json` (Settings → Developer → Edit Config), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "memorymesh": {
      "command": "/path/to/MemoryMesh/.venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "env": {
        "PYTHONPATH": "/path/to/MemoryMesh/backend",
        "MEMORYMESH_URL": "http://localhost:8000",
        "MEMORYMESH_API_KEY": "your-workspace-key",
        "MEMORYMESH_USER_ID": "you"
      }
    }
  }
}
```

Ask Claude "What Python does payments-api run?" and it calls `recall`; the answer cites the facts it used.
Cursor takes the same block in `.cursor/mcp.json`.

## Remote agents (streamable HTTP)

```bash
MEMORYMESH_API_KEY=... python -m app.mcp_server --transport streamable-http --host 0.0.0.0 --port 8765
```

The endpoint is `http://<host>:8765/mcp`. One server process serves one workspace key.
