"""Turns a Plan from the pure engine into Cypher, inside one Neo4j transaction (spec 2C).

The caller owns the transaction (`session.execute_write`), so any error here rolls back the
whole plan: a decision is never recorded without its effects.
"""

import json
from datetime import datetime
from enum import Enum
from typing import Any

from neo4j import AsyncManagedTransaction
from pydantic import BaseModel

from app.graph import queries
from app.graph.convert import as_utc
from app.models import Plan


def _plain(value: Any) -> Any:
    """Enums become strings, aware datetimes a UTC offset: forms Neo4j stores consistently."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return as_utc(value)  # one stored representation per instant
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _props(model: BaseModel, **overrides: Any) -> dict[str, Any]:
    props: dict[str, Any] = _plain({**model.model_dump(), **overrides})
    return props


def _json(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value, default=str)


async def _run(tx: AsyncManagedTransaction, query: str, **params: Any) -> Any:
    result = await tx.run(query, **params)
    return await result.single()


async def _require(tx: AsyncManagedTransaction, query: str, what: str, **params: Any) -> None:
    """Run a statement that must match exactly one thing, else fail the transaction."""
    record = await _run(tx, query, **params)
    if record is None or record.get("n", record.get("id")) in (0, None):
        raise LookupError(f"{what}: referenced node not found ({params})")


async def rebuild_chain(
    tx: AsyncManagedTransaction, entity_id: str, predicate: str, context: str
) -> None:
    await tx.run(queries.REBUILD_CHAIN, entity_id=entity_id, predicate=predicate, context=context)


async def apply(plan: Plan, tx: AsyncManagedTransaction) -> None:
    d = plan.decision

    for fact_id, fields in plan.update.items():
        await _require(tx, queries.UPDATE_FACT, "update fact", id=fact_id, fields=_plain(fields))

    for fact in plan.create:
        await _require(
            tx,
            queries.CREATE_FACT,
            "create fact",
            entity_id=fact.entity_id,
            episode_id=d.episode_id,
            props=_props(fact),
            at=d.created_at,
        )

    for from_id, rel, to_id in plan.edges:
        if rel == "FROM_SOURCE":
            await _require(
                tx, queries.FACT_FROM_SOURCE, rel, from_id=from_id, to_id=to_id, at=d.created_at
            )
        elif rel in queries.FACT_EDGES:
            await _require(tx, queries.FACT_EDGES[rel], rel, from_id=from_id, to_id=to_id)
        else:
            raise ValueError(f"unknown edge type {rel!r}")

    props = _props(d, claim=d.claim.model_dump_json(), judge=_json(d.judge))
    await _require(
        tx, queries.CREATE_DECISION, "create decision", episode_id=d.episode_id, props=props
    )
    # Every fact a plan creates was decided by it: a backfill makes a split copy as well.
    decided = dict.fromkeys(
        [*([d.new_fact_id] if d.new_fact_id else []), *(f.id for f in plan.create)]
    )
    for fact_id in decided:
        await _require(tx, queries.DECISION_DECIDED, "decided", decision_id=d.id, fact_id=fact_id)
    for fact_id in d.affected_fact_ids:
        await _require(tx, queries.DECISION_AFFECTED, "affected", decision_id=d.id, fact_id=fact_id)

    if plan.rebuild_chain:
        if plan.create:
            await rebuild_chain(tx, plan.create[0].entity_id, d.claim.predicate, d.claim.context)
        elif d.affected_fact_ids:
            # A settled dispute creates nothing: the key comes from a fact it changed.
            record = await _run(tx, queries.GET_FACT_KEY, id=d.affected_fact_ids[0])
            if record is None:
                raise LookupError(f"fact {d.affected_fact_ids[0]} not found for chain rebuild")
            await rebuild_chain(tx, record["entity_id"], record["predicate"], record["context"])
        else:
            raise ValueError("rebuild_chain needs a created or affected fact to find the key")
