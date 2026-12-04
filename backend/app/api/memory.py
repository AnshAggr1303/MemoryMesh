"""POST /memory/add and GET /memory/episodes/{id} (spec 1.5)."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from neo4j import AsyncManagedTransaction
from pydantic import BaseModel, Field

from app.api.deps import require_key, workspace_of
from app.config import THRESHOLDS
from app.events import SSE_KEEPALIVE, sse_frame
from app.graph import episodes, queries, repo
from app.graph.convert import to_native
from app.models import EpisodeIn, ExplainResult, Plan, SearchQuery, SearchResult
from app.read.answer import answer as make_answer
from app.read.history import explain as explain_fact
from app.read.history import history as fact_history
from app.read.search import search
from app.seed import load_timeline
from app.write.disputes import resolve_human
from app.write.emit import Recorder, chain_edges, fact_view
from app.write.forget import delete_user
from app.write.ingest import ingest
from app.write.resolve import normalise_name

router = APIRouter(prefix="/memory", dependencies=[Depends(require_key)])
Scope = Literal["workspace", "user"]


def reader(scope: Scope, user_id: str | None) -> str | None:
    """The user whose own facts a read may include: only `scope=user` names one."""
    if scope == "user":
        if not user_id:
            raise HTTPException(422, "scope=user needs a user_id")
        return user_id
    return None


@router.post("/add")
async def add(body: EpisodeIn, request: Request, wait: bool = False) -> dict[str, Any]:
    state = request.app.state
    if state.worker.extractor is None:
        raise HTTPException(503, "No extractor configured: set USE_FAKES=1 or add an LLM client")
    ws = workspace_of(request)
    episode, created = await ingest(
        state.driver, body, state.clock, state.registry, workspace_id=ws
    )
    if created:
        state.events.publish(
            "episode.received",
            {
                "episode_id": episode.id,
                "source_name": episode.source_name,
                "source_type": episode.source_type,
                "trust": episode.trust,
                "occurred_at": episode.occurred_at.isoformat(),
                "text_preview": episode.text[:80],
            },
            ws,
            episode.user_id if episode.scope == "user" else None,
        )
        state.worker.submit(episode.id, ws)
    if wait:
        await state.worker.wait_done(episode.id, THRESHOLDS.ADD_WAIT_TIMEOUT_S, ws)
    result = await episodes.get_result(state.driver, episode.id, ws)
    assert result is not None
    return {
        "episode_id": episode.id,
        "status": result.status,
        "error": result.error,
        "decisions": [d.model_dump(mode="json") for d in result.decisions],
        "created": created,
    }


@router.get("/episodes")
async def list_episodes(
    request: Request, scope: Scope = "workspace", user_id: str | None = None
) -> list[dict[str, Any]]:
    """Every episode, newest first, with the decisions it produced (the Episodes page)."""
    driver = request.app.state.driver
    ws = workspace_of(request)
    me = reader(scope, user_id)
    eps = await repo.execute(driver, queries.LIST_EPISODES, ws, user_id=me)
    decs = await repo.execute(driver, queries.LIST_EPISODE_DECISIONS, ws, user_id=me)
    by_ep: dict[str, list[dict[str, Any]]] = {}
    for r in decs:
        by_ep.setdefault(r["episode_id"], []).append(
            episodes.decision_from_node(r["decision"]).model_dump(mode="json")
        )
    out = []
    for r in eps:
        ep = to_native(r["ep"])
        ep.pop("content_hash", None)  # an internal dedup key
        out.append(ep | {"decisions": by_ep.get(ep["id"], [])})
    return out


@router.post("/replay-seed")
async def replay_seed(request: Request) -> dict[str, int]:
    """Feed the seed timeline through the normal path; episodes already stored are skipped."""
    state = request.app.state
    if state.worker.extractor is None:
        raise HTTPException(503, "No extractor configured: set USE_FAKES=1 or add an LLM client")
    added = 0
    ws = workspace_of(request)
    for seed in load_timeline():
        ep, created = await ingest(
            state.driver,
            EpisodeIn(
                text=seed.text,
                source_name=seed.source_name,
                source_type=seed.source_type,
                occurred_at=seed.occurred_at,
            ),
            state.clock,
            state.registry,
            workspace_id=ws,
        )
        if created:
            added += 1
            state.worker.submit(ep.id, ws)
            await state.worker.wait_done(ep.id, THRESHOLDS.ADD_WAIT_TIMEOUT_S, ws)
    return {"added": added}


@router.get("/episodes/{episode_id}")
async def get_episode(episode_id: str, request: Request) -> dict[str, Any]:
    result = await episodes.get_result(request.app.state.driver, episode_id, workspace_of(request))
    if result is None:
        raise HTTPException(404, f"episode {episode_id} not found")
    return result.model_dump(mode="json")


class ResolveIn(BaseModel):
    winner_fact_id: str
    reason: str = Field(min_length=1)  # a human override must say why


@router.post("/resolve")
async def resolve(body: ResolveIn, request: Request) -> dict[str, Any]:
    """A person settles a disputed pair: the winner returns to current, the loser is rejected."""
    state = request.app.state
    now = state.clock.now()
    ws = workspace_of(request)

    async def work(tx: AsyncManagedTransaction) -> tuple[list[Plan], list[Any], tuple[str, ...]]:
        rec = Recorder(ws)  # fresh per attempt: the driver may retry this function
        result = await repo.run(tx, queries.GET_FACT_KEY, ws, id=body.winner_fact_id)
        row = await result.single()
        # An unknown fact never reaches the empty key: resolve_human raises LookupError first.
        key = (
            (row["entity_id"], row["predicate"], row["context"], row["scope"], row["user_id"])
            if row
            else ("", "", "")
        )
        before = await chain_edges(tx, *key, workspace_id=ws)
        done = await resolve_human(
            tx,
            body.winner_fact_id,
            body.reason,
            now,
            THRESHOLDS,
            on_plan=rec.add_plan,
            workspace_id=ws,
        )
        return done, await rec.finish(tx, key, before), key

    try:
        async with state.driver.session() as session:
            plans, events, key = await session.execute_write(work)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    owner = key[4] if len(key) > 3 and key[4] else None
    state.events.publish_all(events, ws, owner)  # after the commit
    plan = plans[0]
    return {
        "decision": plan.decision.model_dump(mode="json"),
        "decisions": [p.decision.model_dump(mode="json") for p in plans],  # one per loser
        "winner_id": body.winner_fact_id,
        "loser_id": next(i for i in plan.decision.affected_fact_ids if i != body.winner_fact_id),
    }


@router.get("/events")
async def events(
    request: Request, last_event_id: int | None = None, user_id: str | None = None
) -> StreamingResponse:
    """Server-sent events (spec 2G). A reconnect names its last seq in `Last-Event-ID`."""
    header = request.headers.get("last-event-id")
    last = last_event_id
    if header is not None:
        try:
            last = int(header)
        except ValueError:
            pass  # an unparseable id is the same as none: live only
    hub = request.app.state.events
    ws = workspace_of(request)

    async def frames() -> Any:
        async for event in hub.stream(last, workspace_id=ws, user_id=user_id or None):
            yield SSE_KEEPALIVE if event is None else sse_frame(event)

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/graph")
async def graph(
    request: Request, scope: Scope = "workspace", user_id: str | None = None
) -> dict[str, Any]:
    """The whole graph as the UI draws it, so a reload shows it before any event arrives."""
    driver = request.app.state.driver
    ws = workspace_of(request)
    me = reader(scope, user_id)
    fact_rows = await repo.execute(driver, queries.GRAPH_FACTS, ws, user_id=me)
    edge_rows = await repo.execute(driver, queries.GRAPH_EDGES, ws, user_id=me)
    return {
        "facts": [fact_view(to_native(r["f"]), r["entity_name"]) for r in fact_rows],
        "edges": [{"from": r["from"], "to": r["to"], "type": r["type"]} for r in edge_rows],
    }


@router.post("/search")
async def search_memory(body: SearchQuery, request: Request) -> SearchResult:
    """Ranked facts for a question and, unless `answer` is false, a cited answer."""
    state = request.app.state
    now = state.clock.now()
    ws = workspace_of(request)
    result = await search(
        state.driver,
        state.registry,
        body,
        now,
        embed=state.embed,
        embed_query=state.embed_query,
        client=state.llm,
        workspace_id=ws,
    )
    if body.answer:
        reasons = await _review_reasons(state.driver, [s.fact.id for s in result.facts], ws)
        result.answer = await make_answer(
            body.query,
            result.as_of,
            result.facts,
            state.llm,
            context_named=bool(body.context or result.parsed.context),
            reasons=reasons,
            asked_entities=result.parsed.entities,
            unknown_entities=result.unknown_entities,
        )
    return result


async def _review_reasons(driver: Any, ids: list[str], ws: str) -> dict[str, str]:
    """For a needs_review fact: the dependency that changed, as the caveat should name it."""
    if not ids:
        return {}
    records = await repo.execute(driver, queries.REVIEW_REASONS, ws, ids=ids)
    return {
        r["id"]: f"{r['entity']} {r['predicate']} {r['value']} ({r['status']})" for r in records
    }


@router.get("/history")
async def history(
    request: Request,
    entity: str,
    predicate: str,
    context: str | None = None,
    user_id: str | None = None,
) -> list[ExplainResult]:
    state = request.app.state
    ws = workspace_of(request)
    known = await repo.execute(state.driver, queries.FIND_ENTITY, ws, norm=normalise_name(entity))
    if not known:  # a typo must not look like "no history"
        raise HTTPException(404, f"entity {entity!r} not found")
    return await fact_history(
        state.driver, entity, predicate, context, state.clock.now(), ws, user_id
    )


@router.get("/explain")
async def explain(
    request: Request, fact_id: str, scope: Scope = "workspace", user_id: str | None = None
) -> ExplainResult:
    state = request.app.state
    result = await explain_fact(
        state.driver, fact_id, state.clock.now(), workspace_of(request), reader(scope, user_id)
    )
    if result is None:
        raise HTTPException(404, f"fact {fact_id} not found")
    return result


@router.delete("/users/{user_id}")
async def forget_user(user_id: str, request: Request) -> dict[str, int]:
    """Remove one user's user-scope facts and episodes; workspace facts stay (task 7.4)."""
    return await delete_user(request.app.state.driver, workspace_of(request), user_id)
