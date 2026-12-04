"""The write pipeline (spec 1.5, 2H): queue, stage A (extract, resolve), stage B (locked tx).

Stage B is one Neo4j write transaction per claim whose first statement takes the FactKey
lock, so correctness never depends on running a single worker.
"""

import asyncio
import contextlib
import logging
import time
from typing import Any, Protocol

from neo4j import AsyncDriver, AsyncManagedTransaction

from app.config import DEFAULT_WORKSPACE, THRESHOLDS, Thresholds
from app.events import EventHub
from app.graph import episodes, queries, repo
from app.graph.convert import to_native
from app.models import Claim, Episode, Fact, FactStatus, Plan, Predicate, Relation
from app.registry import Registry
from app.write.apply import apply
from app.write.dependencies import link_dependencies
from app.write.disputes import settle_touched
from app.write.emit import Event, Recorder, chain_edges
from app.write.engine import decide
from app.write.keys import fact_key
from app.write.propagate import propagate
from app.write.resolve import Embedder, resolve_entity
from app.write.values import Judge, relation

log = logging.getLogger("app.write.worker")


class Extractor(Protocol):
    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]: ...


async def _no_judge(predicate: Predicate, old: str, new: str) -> dict[str, Any]:
    # relation() turns any failure into `unclear`, so a missing judge disputes, never guesses.
    raise RuntimeError("no value judge configured")


class Worker:
    def __init__(
        self,
        driver: AsyncDriver,
        registry: Registry,
        extractor: Extractor | None,
        judge: Judge | None,
        *,
        embed: Embedder | None = None,
        events: EventHub | None = None,
        workers: int = 1,
        cfg: Thresholds = THRESHOLDS,
    ) -> None:
        self._driver = driver
        self._registry = registry
        self.extractor = extractor
        self._judge: Judge = judge or _no_judge
        self._embed = embed
        self._events = events
        self._n = workers
        self._cfg = cfg
        self._queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()  # (workspace, episode), FIFO
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        self._tasks = [asyncio.create_task(self._consume()) for _ in range(self._n)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await t
        self._tasks = []

    def _publish(self, items: list[Event], ep: Episode | None, workspace_id: str = "") -> None:
        if self._events is not None:
            user = ep.user_id if ep is not None and ep.scope == "user" else None
            ws = ep.workspace_id if ep is not None else workspace_id
            self._events.publish_all(items, ws, user)

    def submit(self, episode_id: str, workspace_id: str = DEFAULT_WORKSPACE) -> None:
        self._queue.put_nowait((workspace_id, episode_id))

    async def drain(self) -> None:
        """Return when the queue is empty and every taken episode has finished."""
        await self._queue.join()

    async def wait_done(
        self, episode_id: str, timeout: float, workspace_id: str = DEFAULT_WORKSPACE
    ) -> bool:
        """Poll the stored status, so it also works for episodes finished before we asked."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            ep = await episodes.get_episode(self._driver, episode_id, workspace_id)
            if ep is None or ep.status in ("done", "failed"):
                return ep is not None
            if loop.time() >= end:
                return False
            await asyncio.sleep(self._cfg.WAIT_POLL_S)

    async def _consume(self) -> None:
        while True:
            workspace_id, episode_id = await self._queue.get()
            try:
                await self._process(episode_id, workspace_id)
            except Exception as exc:  # never let one bad episode kill the consumer
                ep = None
                with contextlib.suppress(Exception):  # who may see the failure: the owner's scope
                    ep = await episodes.get_episode(self._driver, episode_id, workspace_id)
                self._publish(
                    [
                        (
                            "episode.failed",
                            {"episode_id": episode_id, "error": f"{type(exc).__name__}: {exc}"},
                        )
                    ],
                    ep,
                    workspace_id,
                )
                # Even if recording the failure fails (database down), keep consuming: a dead
                # consumer would make drain() wait forever on items nobody takes.
                with contextlib.suppress(Exception):
                    await episodes.set_status(
                        self._driver,
                        episode_id,
                        "failed",
                        f"{type(exc).__name__}: {exc}",
                        workspace_id,
                    )
            finally:
                self._queue.task_done()

    async def _process(self, episode_id: str, workspace_id: str = DEFAULT_WORKSPACE) -> None:
        ep = await episodes.get_episode(self._driver, episode_id, workspace_id)
        if ep is None:
            return
        started = time.monotonic()
        await episodes.set_status(self._driver, episode_id, "processing", None, workspace_id)
        if self.extractor is None:
            raise RuntimeError("no extractor configured")
        names = await repo.execute(self._driver, queries.ENTITY_NAMES, workspace_id)
        claims = await self.extractor.extract_claims(ep, [r["name"] for r in names])
        self._publish(
            [
                (
                    "claims.extracted",
                    {
                        "episode_id": ep.id,
                        "claims": [
                            {
                                "subject": c.subject,
                                "predicate": c.predicate,
                                "object": c.object,
                                "context": c.context,
                                "valid_from": c.valid_from.isoformat() if c.valid_from else None,
                                "time_basis": c.time_basis.value,
                            }
                            for c in claims
                        ],
                    },
                )
            ],
            ep,
        )
        decision_ids: list[str] = []
        for claim in claims:
            decision_ids += await self._stage_b(ep, claim)
        await episodes.set_status(self._driver, episode_id, "done", None, workspace_id)
        ms = int((time.monotonic() - started) * 1000)
        self._publish(
            [("episode.done", {"episode_id": ep.id, "decisions": decision_ids, "ms": ms})], ep
        )

    async def _stage_b(self, ep: Episode, claim: Claim) -> list[str]:
        pred = self._registry.predicates.get(claim.predicate)
        if pred is None:  # claim validation is task 3.2; until then an unknown predicate fails
            raise ValueError(f"unknown predicate {claim.predicate!r}")
        async with self._driver.session() as session:
            resolved = await session.execute_write(
                resolve_entity, claim.subject, self._embed, self._cfg, ep.workspace_id
            )
            entity_id = resolved.entity_id
            self._publish(
                [
                    (
                        "entity.resolved",
                        {
                            "name": claim.subject,
                            "entity_id": entity_id,
                            "created": resolved.matched_by == "new",
                            "matched_by": resolved.matched_by,
                        },
                    )
                ],
                ep,
            )

            async def work(
                tx: AsyncManagedTransaction,
            ) -> tuple[list[Event], list[str], list[tuple[str, str]]]:
                rec = Recorder(
                    ep.workspace_id
                )  # fresh per attempt: the driver may retry this function
                events = await self._decide_and_apply(tx, ep, claim, pred, entity_id, rec)
                created = [(f.id, f.text) for p, _ in rec.plans for f in p.create]
                return events, rec.decision_ids, created

            events, decision_ids, created = await session.execute_write(work)
        self._publish(events, ep)  # only after the commit
        await self._embed_facts(created, ep.workspace_id)
        return decision_ids

    async def _embed_facts(self, created: list[tuple[str, str]], workspace_id: str) -> None:
        """Give new facts a vector for search. Best effort: a fact without one is still found by
        keyword and entity, so an embedder outage must not fail the episode."""
        if self._embed is None:
            return
        for fact_id, text in created:
            try:
                vector = await self._embed(text)
                await repo.execute(
                    self._driver,
                    queries.SET_FACT_EMBEDDING,
                    workspace_id,
                    id=fact_id,
                    embedding=vector,
                )
            except Exception as exc:
                log.warning("fact %s not embedded: %s", fact_id, exc)

    async def _decide_and_apply(
        self,
        tx: AsyncManagedTransaction,
        ep: Episode,
        claim: Claim,
        pred: Predicate,
        entity_id: str,
        rec: Recorder,
    ) -> list[Event]:
        # The lock statement must come first: it queues competing writers on this key.
        ws = ep.workspace_id
        scope, user_id = ep.scope, (ep.user_id or "") if ep.scope == "user" else ""
        result = await repo.run(
            tx,
            queries.LOCK_AND_CANDIDATES,
            ws,
            key=fact_key(ws, scope, user_id, entity_id, claim.predicate),
            entity_id=entity_id,
            predicate=claim.predicate,
            scope=scope,
            user_id=user_id,
        )
        facts = [Fact(**to_native(r["fact"])) for r in await result.data()]
        key = (entity_id, claim.predicate, claim.context, scope, user_id)
        chain_before = await chain_edges(tx, *key, workspace_id=ws)

        sources: dict[str, list[str]] = {}
        if facts:
            result = await repo.run(tx, queries.FACT_SOURCES, ws, ids=[f.id for f in facts])
            sources = {r["id"]: r["sources"] for r in await result.data()}

        rels: dict[str, Relation] = {}
        verdicts: dict[str, dict[str, Any]] = {}
        for f in facts:
            if f.context != claim.context:
                continue  # facts only conflict within one context
            rels[f.id], verdict = await relation(claim.object, f.value, pred, self._judge)
            if verdict is not None:
                verdicts[f.id] = verdict

        confidence = (
            min(
                max(claim.extraction_confidence, self._cfg.EXTRACT_CONF_MIN),
                self._cfg.EXTRACT_CONF_MAX,
            )
            * ep.trust
        )
        plan = decide(
            claim, confidence, ep, facts, rels, pred, self._cfg,
            entity_id=entity_id, fact_sources=sources,
        )  # fmt: skip
        # Keep the judge's raw verdict on the decision so the UI can show who decided.
        if plan.decision.judge is None:
            verdict = next(
                (verdicts[i] for i in plan.decision.affected_fact_ids if i in verdicts), None
            )
            if verdict is not None:
                plan = plan.model_copy(
                    update={"decision": plan.decision.model_copy(update={"judge": verdict})}
                )
        await apply(plan, tx, ws)
        await self._after_apply(tx, plan, ep, claim, pred, rec)
        return await rec.finish(tx, key, chain_before)

    async def _after_apply(
        self,
        tx: AsyncManagedTransaction,
        plan: Plan,
        ep: Episode,
        claim: Claim,
        pred: Predicate,
        rec: Recorder,
    ) -> None:
        """In the write's transaction: link dependencies, penalise dependents, settle disputes."""
        created = plan.create[0] if plan.create else None
        if created is not None and claim.depends_on and created.status is not FactStatus.rejected:
            linked = await link_dependencies(
                tx, created.id, claim, self._registry, ep.workspace_id, created.user_id
            )
            rec.add_links([(created.id, "DEPENDS_ON", t) for t in linked])
        rec.add_plan(plan, await propagate(plan.propagate_from, tx, self._cfg, ep.workspace_id))
        touched = (
            {f.id for f in plan.create} | set(plan.update) | set(plan.decision.affected_fact_ids)
        )
        await settle_touched(
            tx,
            sorted(touched),
            ep=ep,
            claim=claim,
            pred=pred,
            cfg=self._cfg,
            on_plan=rec.add_plan,
            workspace_id=ep.workspace_id,
        )
