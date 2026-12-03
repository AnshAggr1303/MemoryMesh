# MemoryMesh — Plan v2 (decided 2 Dec 2026)

**Product:** an open-source, self-hosted, conflict-aware memory layer for any agent, used over MCP or HTTP,
with a web console for people. Demo domain: infrastructure ops. The engine is domain-agnostic.

> Pitch line: *Multi-tenant, scoped, conflict-aware memory for any agent, over MCP.*

## Decisions

| Topic | Decision |
|---|---|
| Positioning | Open source, self-hosted only (Apache-2.0). No hosted cloud, no billing. |
| Embeddings | Local EmbeddingGemma-300m by default (768-d, same Neo4j indexes). Gemini embeddings stay as an option. |
| LLM | Gemini, only for extraction, value judge, question parsing and answer wording. Rules decide. |
| Scoping | workspace → user → session. Facts live at workspace or user scope; sessions are provenance. |
| Auth | API keys in `.env`, one key → one workspace. No login screens. |
| MCP | Server with `remember`, `recall`, `history`, `why`; stdio + streamable HTTP. |
| UI | docs/ui (Geist Sans + Geist Mono, minimal-first, details on hover/click). |

## In scope (tasks 7.x–9.x in tasks/tasks.yaml)

1. **7.1** entity guard · **7.2** dependency phrasing (eval)
2. **7.3** local embedder *(risk:high)*
3. **7.4** scoping *(risk:high)* · **7.5** API keys
4. **7.6** eval freeze, dev + held-out seeds
5. **8.1–8.7** console: shell, home graph, fact panel, Episodes, Timeline, Search ⌘K (+ Compare with RAG), Evaluation
6. **8.8** MCP server
7. **9.1** one-command self-host *(risk:high)* · **9.2** Playwright e2e of the demo flows · **9.3** README

## Out of scope (say "roadmap" in the pitch)
Hosted cloud, sign-in/SSO, billing, review-queue workflow, other domains' predicate packs.

## Embeddings
`EMBED_PROVIDER=local|gemini`. Local: query/document prompts, L2-normalised, cached weights, works offline.
Re-check `ENTITY_MATCH` (0.85) against the entity-resolution tests; change only in config, with evidence in the PR.
Entity resolution (not the R0–R13 rules): names are normalised (lowercase, `_` and space → `-`) and version/number
tokens (`v\d+`, standalone `\d+`) are extracted. A vector merge needs cosine ≥ `ENTITY_MATCH` AND equal version
tokens, because embeddings barely see `-v2` (billing-api/billing-api-v2 scores 0.93). An explicit alias always
overrides. When unsure, split.
The eval baseline uses the same embedder, so the comparison stays fair.

## Scoping
- Episode: `workspace_id, user_id, session_id, agent_id`.
- FactKey: `(scope, entity, predicate, context)`, scope ∈ {workspace, user}.
- Conflicts only within a scope. A user fact never overrides a workspace fact; both are shown, labelled.
- `scope=session|user|workspace` on ask/recall. Default **user** = user facts + workspace facts.
  Session = facts whose provenance is that session.
- Every query goes through one repository layer that requires `workspace_id` (tested).

## Auth
`MEMORYMESH_API_KEYS=key1:workspaceA,key2:workspaceB`. The key decides the workspace, never the request body.
`/admin/health` is open; everything else needs `X-API-Key`.

## MCP
`remember(text, source?)`, `recall(question, scope?, as_of?)`, `history(entity, key?)`, `why(fact_id)`.
Workspace from the key; user/session from server config or tool args.

## Self-host
`cp .env.example .env` → add keys → `docker compose up` → neo4j, api, worker, web, mcp-http.
`scripts/smoke_selfhost.sh` proves it on a clean clone.

## Demo (≈3 min)
1. Problem (20 s): agents remember but never update; gossip = truth.
2. Live (90 s): replay → graph grows; ⌘K "What Python…?" with Compare with RAG; Why?; slider to Feb 17 → 3.11.
3. Proof (30 s): Evaluation page, held-out seeds, same model/prompt/embedder.
4. How (30 s): rules decide, LLM extracts; bitemporal + provenance; MCP in Claude Desktop.

## Schedule
- **Wed 2 night:** 7.1, 7.2, 8.1 (autopilot) · 7.3 PR waits for review
- **Thu 3:** review 7.3 → 7.4 (review) → 7.5; UI 8.2–8.5 in parallel
- **Fri 4:** 7.6 eval, 8.6, 8.7, 8.8 MCP, 9.1 (review)
- **Sat 5:** **feature freeze 12:00.** 9.2 e2e, human testing and fixes only
- **Sun 6:** 9.3 README, demo video, submit before 18:00

## How it is built
Same pipeline: `tasks/tasks.yaml` + `tests/cases.yaml` → `scripts/create_issues.py` → `scripts/autopilot.sh`
runs `/ship-task` per issue → PR (tests first, reviewer subagent, CI) → squash auto-merge.
risk:high PRs are labelled `needs-human`; autopilot moves on to the next ready task while they wait.
