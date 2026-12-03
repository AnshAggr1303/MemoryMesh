"""Settle disputed pairs inside a transaction: by evidence (R13) after a write, or by a person."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from neo4j import AsyncManagedTransaction

from app.config import DEFAULT_WORKSPACE, Thresholds
from app.graph import queries, repo
from app.graph.convert import to_native
from app.models import Claim, Episode, Fact, Plan, Predicate
from app.write.apply import apply
from app.write.keys import fact_key
from app.write.propagate import propagate
from app.write.recovery import resolve_by_evidence, resolve_by_human

OnPlan = Callable[[Plan, list[dict[str, Any]]], None]


async def _apply_and_propagate(
    tx: AsyncManagedTransaction,
    plan: Plan,
    cfg: Thresholds,
    on_plan: OnPlan | None,
    workspace_id: str,
) -> None:
    await apply(plan, tx, workspace_id)
    rows = await propagate(plan.propagate_from, tx, cfg, workspace_id)
    if on_plan is not None:
        on_plan(plan, rows)  # lets the caller report what was applied (the event stream)


async def settle_touched(
    tx: AsyncManagedTransaction,
    fact_ids: list[str],
    *,
    ep: Episode,
    claim: Claim,
    pred: Predicate,
    cfg: Thresholds,
    on_plan: OnPlan | None = None,
    workspace_id: str = DEFAULT_WORKSPACE,
) -> list[Plan]:
    """R13 post-check: settle every disputed pair that the write just touched."""
    if not fact_ids:
        return []
    result = await repo.run(tx, queries.DISPUTED_PAIRS, workspace_id, ids=fact_ids)
    seen: set[frozenset[str]] = set()
    done: list[Plan] = []
    settled: set[str] = set()
    for row in await result.data():
        a, b = Fact(**to_native(row["a"])), Fact(**to_native(row["b"]))
        key = frozenset((a.id, b.id))
        if key in seen or a.id in settled or b.id in settled:
            continue
        seen.add(key)
        plan = resolve_by_evidence(
            a,
            b,
            ep.occurred_at,
            pred,
            episode_id=ep.id,
            claim=claim,
            cfg=cfg,
            created_at=ep.ingested_at,
        )
        if plan is None:
            continue  # lead too small: both stay disputed
        await _apply_and_propagate(tx, plan, cfg, on_plan, workspace_id)
        settled.update((a.id, b.id))
        done.append(plan)
    return done


async def resolve_human(
    tx: AsyncManagedTransaction,
    winner_id: str,
    reason: str,
    now: datetime,
    cfg: Thresholds,
    on_plan: OnPlan | None = None,
    workspace_id: str = DEFAULT_WORKSPACE,
) -> list[Plan]:
    """A person picks the winner of a disputed pair. LookupError: unknown fact; ValueError: the
    fact is not part of a disputed pair."""
    ws = workspace_id
    result = await repo.run(tx, queries.GET_FACT, ws, id=winner_id)
    rows = await result.data()
    if not rows:
        raise LookupError(f"fact {winner_id} not found")
    winner = Fact(**to_native(rows[0]["fact"]))
    # The lock key comes from properties that never change, so reading them first is safe.
    await repo.run(
        tx,
        queries.LOCK_KEY,
        ws,
        key=fact_key(ws, winner.scope, winner.user_id, winner.entity_id, winner.predicate),
    )
    # Re-read under the lock: the pair may have been settled while we waited.
    result = await repo.run(tx, queries.GET_FACT, ws, id=winner_id)
    winner = Fact(**to_native((await result.data())[0]["fact"]))
    if winner.status.value != "disputed":
        raise ValueError(f"fact {winner_id} is {winner.status.value}, not disputed")
    result = await repo.run(tx, queries.DISPUTE_PARTNERS, ws, id=winner_id)
    losers = [Fact(**to_native(r["fact"])) for r in await result.data()]
    if not losers:
        raise ValueError(f"fact {winner_id} has no disputed partner")

    result = await repo.run(tx, queries.LATEST_SOURCE_EPISODE, ws, id=winner_id)
    episode = await result.single()
    result = await repo.run(tx, queries.ENTITY_NAME_OF_FACT, ws, id=winner_id)
    entity = await result.single()
    if episode is None or entity is None:
        raise ValueError(f"fact {winner_id} has no source episode to attach the decision to")
    claim = Claim(
        subject=entity["name"],
        predicate=winner.predicate,
        object=winner.value,
        context=winner.context,
        valid_from=winner.valid_from,
        valid_to=winner.valid_to,
        time_basis=winner.time_basis,
        precision=winner.precision,
        extraction_confidence=winner.confidence,  # Claim validates the 0..1 range
        evidence=reason,
    )
    plans = []
    for loser in losers:
        plan = resolve_by_human(
            winner,
            loser,
            episode_id=episode["id"],
            claim=claim,
            reason=reason,
            created_at=now,
        )
        await _apply_and_propagate(tx, plan, cfg, on_plan, ws)
        plans.append(plan)
    return plans
