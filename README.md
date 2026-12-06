# MemoryMesh

**Conflict-aware, bitemporal memory for AI agents. When two sources disagree, rules decide which one wins, and every decision can be explained.**

## The problem

On 10 March an intern writes in Slack: *"pretty sure payments-api prod is still on Python 3.10."*
Eight days earlier the deploy bot logged the upgrade to 3.12, and a health check later reports 3.12.4.

A memory layer that stores text and retrieves by similarity now holds three "facts" about the same
service, and the newest one is wrong. The agent that reads them answers 3.10, or hedges, or picks
whichever line ranked highest. Agents remember, but they never *update*: gossip becomes truth.

MemoryMesh keeps what each source said, but it decides what is **currently true** with a fixed rule
table. The intern's message is stored and **rejected** (rule R6, "the existing fact is far more
trusted"); `payments-api` stays on 3.12.4; and anyone can ask *why*.

## Standout features

1. **Rules decide, the LLM only reads.** Thirteen explicit rules (R0 to R13) in a pure Python engine choose NEW, DUPLICATE, REJECT, REFINE, SUPERSEDE, DISPUTE, BACKFILL and more. The model extracts claims and words answers; it never makes a decision.
2. **Bitemporal.** Every fact has a valid time (when it was true) and a recorded time (when memory learned it), so you can ask "what was true on 17 Feb?" and "what did we believe on 10 March?".
3. **Source trust.** Each source type carries a trust level (deploy log 0.95, ops chat 0.90, intern Slack 0.50, ...). A weak, later claim cannot overwrite a strong one.
4. **Confidence with decay and corroboration.** Confidence decays on a per-predicate half-life and rises when independent sources agree (noisy-OR).
5. **Corrections rewrite history.** A late correction ("it ran 3.11 for five days in February") is backfilled into the timeline instead of becoming "current".
6. **Disputes stay open.** When two equally credible claims clash, both are marked `disputed` and shown that way; a later, stronger source settles it (R13). Memory never overwrites on a guess.
7. **Dependency propagation.** "foo was verified on Python 3.10" depends on that fact; when Python changes, foo is flagged `needs review` instead of silently staying "verified".
8. **Explainable.** `why(fact_id)` returns the sources and the ordered trail of decisions with rule ids and reasons. Every answer cites the facts it used.
9. **Scoped and injection-proof.** One API key maps to one workspace; facts live at workspace or user scope, and every query is workspace-filtered in one repository layer. Text inside an episode can never set its own trust, source, scope or decision.

It also ships a web console (graph, fact panel, episodes, timeline, search with a side-by-side comparison against a RAG baseline, evaluation page) and an MCP server.

## Architecture

```mermaid
flowchart LR
    subgraph Agents
      A1[Claude Desktop / Cursor] -->|MCP stdio| M[MCP server]
      A2[Remote agent] -->|MCP streamable HTTP| M
      A3[Any client] -->|HTTP + X-API-Key| API
    end
    M --> API[FastAPI]
    UI[Next.js console] --> API
    API --> Q[(queue)]
    Q --> W[Worker]
    W --> X[extract: Gemini claims, Python validation]
    X --> R[resolve entity: alias, vector, create]
    R --> E{{conflict engine R0-R13<br/>pure Python}}
    E --> G[(Neo4j<br/>facts, episodes, decisions)]
    API -->|search| RP[read path: vector + keyword + entity, RRF, rank]
    RP --> G
    RP --> L[Gemini answer wording + citations]
```

The write path is one locked transaction per (entity, predicate). The engine (`engine.py`,
`timeline.py`, `confidence.py`, `values.py`) does no I/O, so its behaviour is unit-tested against a
catalogue of named cases (`tests/cases.yaml`). See `docs/spec.md` for the full design.

## Quickstart

Requirements: Docker, Python 3.12+, Node with pnpm, and a Gemini API key for live extraction and answers.

```bash
git clone <this repo> && cd MemoryMesh
cp .env.example .env
#   GEMINI_API_KEY=<your key>
#   MEMORYMESH_API_KEYS=dev-key:default     # key:workspace; scripts and the seed use `default`
#   MEMORYMESH_API_KEY=dev-key              # the key the console and scripts send

docker compose up -d neo4j
python3 -m venv .venv && source .venv/bin/activate
pip install -e "./backend[dev]"
make dev-reset                              # fresh local Neo4j + replay of the seed timeline (no LLM key needed)

cd backend && uvicorn app.main:create_app --factory --port 8000    # API + worker, first start downloads the local embedder

# in a second terminal
cd frontend && pnpm install
cp .env.example .env.local && sed -i.bak 's/^NEXT_PUBLIC_API_KEY=.*/NEXT_PUBLIC_API_KEY=dev-key/' .env.local
pnpm dev                                    # http://localhost:3000
```

`make dev-reset` wipes the local dev Neo4j volume, so run it only on a throwaway database.
Try ⌘K in the console: *"What Python does payments-api run?"* answers 3.12.4 with its sources, and
the slider on the Timeline page shows 3.11 on 17 February.

Checks: `make check` (lint, types, unit tests) and `make test-int` (needs Neo4j; wipes it).

## MCP: use it from Claude Desktop

Tools: `remember(text, source?)`, `recall(question, scope?, as_of?)`, `history(entity, key?)`, `why(fact_id)`.
The API key picks the workspace; user and session come from the server's environment.

Add to `claude_desktop_config.json` and restart Claude Desktop:

```json
{
  "mcpServers": {
    "memorymesh": {
      "command": "/path/to/MemoryMesh/.venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "env": {
        "PYTHONPATH": "/path/to/MemoryMesh/backend",
        "MEMORYMESH_URL": "http://localhost:8000",
        "MEMORYMESH_API_KEY": "dev-key",
        "MEMORYMESH_USER_ID": "you"
      }
    }
  }
}
```

Remote agents: `MEMORYMESH_API_KEY=... python -m app.mcp_server --transport streamable-http --port 8765`.
More in [docs/mcp.md](docs/mcp.md).

## Scoping model

- Hierarchy: **workspace → user → session** (plus `agent_id` as provenance).
- A fact lives at workspace or user scope; sessions are provenance, not a store.
- Conflicts are resolved **within a scope** only: a user's private fact never overrides a workspace fact; both are shown, labelled.
- `scope=session|user|workspace` on search and recall. The default, `user`, is that user's facts plus the workspace's.
- One API key maps to one workspace (`MEMORYMESH_API_KEYS=key:workspace`); the workspace is never read from the request body. Every Cypher query takes `workspace_id`, and a test fails if one does not.
- Deleting a user removes their facts and recomputes confidence of what depended on them.

## Results

Synthetic infrastructure-ops worlds (20 services, 180 days, up to 40 questions per seed). Both systems get
the same episodes, embedder, model and answer prompt; only the memory layer differs. Generated by
`python eval/multiseed.py`, full report in [eval/results_multiseed.md](eval/results_multiseed.md).

| Dev seeds 1337, 7 (pass rate, per-seed counts) | MemoryMesh | RAG with dates |
| --- | --- | --- |
| overall | **97.5%** (39/40, 39/40) | 85.0% (34/40, 34/40) |
| current | 100% (8/8, 8/8) | 93.8% (7/8, 8/8) |
| as-of | 100% (10/10, 10/10) | 85.0% (9/10, 8/10) |
| conflict | 100% (8/8, 8/8) | 75.0% (6/8, 6/8) |
| dependency | 83.3% (5/6, 5/6) | 66.7% (4/6, 4/6) |
| stale answers (lower is better) | 0/40, 0/40 | 3/40, 2/40 |

Embeddings are local `bge-base-en-v1.5` for both systems; model `gemini-3.5-flash-lite`. Measured speed and
token use are in [docs/metrics.md](docs/metrics.md): about 1.7 s p50 to remember a fact and 2.3 s p50 to answer
a question, on a laptop.

Held-out seeds: **not run yet** (next step).

## Limitations

- **Dev seeds only.** The generator and the rules were developed against seeds 1337 and 7. Held-out seeds have not been run, so these numbers can be optimistic. Two seeds is a small sample; read the ranges.
- **Synthetic data.** The eval worlds are generated; real conversations are messier than the planted conflicts.
- **Extraction variance.** On the dependency questions the answer model sometimes names a value from a neighbouring service when nothing matches; the extraction model's output also varies between runs, which is why the demo replays a recorded cache.
- **Injection tests are behavioural.** We test that text cannot change trust, source, scope or decisions, and that the demo injection is rejected. The extraction prompt itself has not been hardened against injection, and this is not a security audit.
- **Narrow domain.** One predicate pack (infrastructure ops: Python and Postgres versions, owner, region, compatibility). Other domains need their own predicates.
- **Self-hosted only.** No hosted service, sign-in or billing. API keys come from `.env`.
- Human resolution of disputes, and an end-to-end browser test of the demo flows, are on the roadmap.

## How it differs from prior art

- **Mem0** stores and updates memories chosen by an LLM; the model decides what to add, update or delete. MemoryMesh takes the decision out of the model: a rule table with a trust gap, and a recorded reason for each decision.
- **Zep / Graphiti** builds a temporal knowledge graph with valid and invalid times. MemoryMesh is in the same family and adds explicit source trust, decay, disputes held open, backfilled corrections, dependency propagation and a rule id on every decision.
- **Letta (MemGPT)** gives an agent self-managed memory tiers; the agent edits its own memory. MemoryMesh is a shared, multi-tenant layer that agents call over MCP or HTTP, and no agent can edit it by saying so.

These are our reading of public documentation; we did not benchmark against them.

## Third-party services and models

- **Google Gemini** (`gemini-3.5-flash-lite` by default): claim extraction, the "unsure" value judge, question parsing and answer wording. Needs your API key. Embeddings can also use Gemini (`EMBED_PROVIDER=gemini`).
- **BAAI/bge-base-en-v1.5** via sentence-transformers: the default local embedder (768-d, runs offline after the first download).
- **Neo4j 5** (Community, via Docker): graph, vector and full-text indexes.
- Also: FastAPI, Next.js, React Flow, the official MCP Python SDK.

## License

[Apache-2.0](LICENSE).
