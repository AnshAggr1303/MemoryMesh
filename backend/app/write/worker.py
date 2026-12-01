"""The write pipeline (spec 1.5, 2H): queue, stage A (extract, resolve), stage B (locked tx).

Stage B is one Neo4j write transaction per claim whose first statement takes the FactKey
lock, so correctness never depends on running a single worker.
"""

import asyncio
import contextlib
from typing import Any, Protocol

from neo4j import AsyncDriver, AsyncManagedTransaction

from app.config import THRESHOLDS, Thresholds
from app.graph import episodes, queries
from app.graph.convert import to_native
from app.models import Claim, Episode, Fact, FactStatus, Plan, Predicate, Relation
from app.registry import Registry
from app.write.apply import apply
from app.write.dependencies import link_dependencies
from app.write.disputes import settle_touched
from app.write.engine import decide
from app.write.propagate import propagate
from app.write.resolve import Embedder, resolve_entity
from app.write.values import Judge, relation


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
        workers: int = 1,
        cfg: Thresholds = THRESHOLDS,
    ) -> None:
        self._driver = driver
        self._registry = registry
        self.extractor = extractor
        self._judge: Judge = judge or _no_judge
        self._embed = embed
        self._n = workers
        self._cfg = cfg
        self._queue: asyncio.Queue[str] = asyncio.Queue()  # FIFO by arrival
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

    def submit(self, episode_id: str) -> None:
        self._queue.put_nowait(episode_id)

    async def drain(self) -> None:
        """Return when the queue is empty and every taken episode has finished."""
        await self._queue.join()

    async def wait_done(self, episode_id: str, timeout: float) -> bool:
        """Poll the stored status, so it also works for episodes finished before we asked."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            ep = await episodes.get_episode(self._driver, episode_id)
            if ep is None or ep.status in ("done", "failed"):
                return ep is not None
            if loop.time() >= end:
                return False
            await asyncio.sleep(self._cfg.WAIT_POLL_S)

    async def _consume(self) -> None:
        while True:
            episode_id = await self._queue.get()
            try:
                await self._process(episode_id)
            except Exception as exc:  # never let one bad episode kill the consumer
                # Even if recording the failure fails (database down), keep consuming: a dead
                # consumer would make drain() wait forever on items nobody takes.
                with contextlib.suppress(Exception):
                    await episodes.set_status(
                        self._driver, episode_id, "failed", f"{type(exc).__name__}: {exc}"
                    )
            finally:
                self._queue.task_done()

    async def _process(self, episode_id: str) -> None:
        ep = await episodes.get_episode(self._driver, episode_id)
        if ep is None:
            return
        await episodes.set_status(self._driver, episode_id, "processing")
        if self.extractor is None:
            raise RuntimeError("no extractor configured")
        names, _, _ = await self._driver.execute_query(queries.ENTITY_NAMES)
        claims = await self.extractor.extract_claims(ep, [r["name"] for r in names])
        for claim in claims:
            await self._stage_b(ep, claim)
        await episodes.set_status(self._driver, episode_id, "done")

    async def _stage_b(self, ep: Episode, claim: Claim) -> None:
        pred = self._registry.predicates.get(claim.predicate)
        if pred is None:  # claim validation is task 3.2; until then an unknown predicate fails
            raise ValueError(f"unknown predicate {claim.predicate!r}")
        async with self._driver.session() as session:
            resolved = await session.execute_write(resolve_entity, claim.subject, self._embed)
            entity_id = resolved.entity_id

            async def work(tx: AsyncManagedTransaction) -> None:
                await self._decide_and_apply(tx, ep, claim, pred, entity_id)

            await session.execute_write(work)

    async def _decide_and_apply(
        self,
        tx: AsyncManagedTransaction,
        ep: Episode,
        claim: Claim,
        pred: Predicate,
        entity_id: str,
    ) -> None:
        # The lock statement must come first: it queues competing writers on this key.
        result = await tx.run(
            queries.LOCK_AND_CANDIDATES,
            key=f"{entity_id}|{claim.predicate}",
            entity_id=entity_id,
            predicate=claim.predicate,
        )
        facts = [Fact(**to_native(r["fact"])) for r in await result.data()]

        sources: dict[str, list[str]] = {}
        if facts:
            result = await tx.run(queries.FACT_SOURCES, ids=[f.id for f in facts])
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
        await apply(plan, tx)
        await self._after_apply(tx, plan, ep, claim, pred)

    async def _after_apply(
        self, tx: AsyncManagedTransaction, plan: Plan, ep: Episode, claim: Claim, pred: Predicate
    ) -> None:
        """In the write's transaction: link dependencies, penalise dependents, settle disputes."""
        created = plan.create[0] if plan.create else None
        if created is not None and claim.depends_on and created.status is not FactStatus.rejected:
            await link_dependencies(tx, created.id, claim, self._registry)
        await propagate(plan.propagate_from, tx, self._cfg)
        touched = (
            {f.id for f in plan.create} | set(plan.update) | set(plan.decision.affected_fact_ids)
        )
        await settle_touched(tx, sorted(touched), ep=ep, claim=claim, pred=pred, cfg=self._cfg)
