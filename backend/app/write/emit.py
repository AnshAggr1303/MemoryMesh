"""What a stage-B transaction tells the event stream (spec 2G).

A Recorder collects the plans applied inside one transaction; `finish` reads the final state of
the facts they touched and returns the events in order. The caller publishes them only after the
transaction commits, so a rolled-back write never shows up in the stream.
"""

from typing import Any

from neo4j import AsyncManagedTransaction

from app.config import DEFAULT_WORKSPACE
from app.graph import queries, repo
from app.graph.convert import to_native
from app.models import DecisionType, Plan

Event = tuple[str, dict[str, Any]]
Edge = tuple[str, str, str]  # (from_id, type, to_id)


async def chain_edges(
    tx: AsyncManagedTransaction,
    entity_id: str,
    predicate: str,
    context: str,
    scope: str = "workspace",
    user_id: str = "",
    *,
    workspace_id: str = DEFAULT_WORKSPACE,
) -> set[Edge]:
    result = await repo.run(
        tx,
        queries.CHAIN_EDGES,
        workspace_id,
        entity_id=entity_id,
        predicate=predicate,
        context=context,
        scope=scope,
        user_id=user_id,
    )
    return {(r["a"], "SUPERSEDES", r["b"]) for r in await result.data()}


def _iso(value: Any) -> str | None:
    return None if value is None else str(value.isoformat())


def fact_view(f: dict[str, Any], entity_name: str) -> dict[str, Any]:
    """The fact as the UI sees it, shared by fact.upserted events and GET /memory/graph."""
    return {
        **{k: f[k] for k in ("id", "entity_id", "predicate", "value", "context")},
        "entity_name": entity_name,
        "status": f["status"],
        "confidence": f["confidence"],
        "valid_from": _iso(f["valid_from"]),
        "valid_to": _iso(f.get("valid_to")),
        "needs_review": bool(f.get("needs_review", False)),
    }


def _edge(edge: Edge) -> dict[str, str]:
    return {"from": edge[0], "to": edge[2], "type": edge[1]}


def decision_payload(plan: Plan) -> dict[str, Any]:
    d = plan.decision
    return {
        "decision_id": d.id,
        "episode_id": d.episode_id,
        "type": d.type.value,
        "rule_id": d.rule_id,
        "decided_by": d.decided_by,
        "reason": d.reason,
        "relation": d.relation.value if d.relation else None,
        "gap": None if d.gap is None else round(d.gap, 4),
        "new_fact_id": d.new_fact_id,
        "affected_fact_ids": list(d.affected_fact_ids),
    }


class Recorder:
    def __init__(self, workspace_id: str = DEFAULT_WORKSPACE) -> None:
        self.workspace_id = workspace_id
        self.plans: list[tuple[Plan, list[dict[str, Any]]]] = []
        self._links: list[Edge] = []  # DEPENDS_ON links made for the main claim

    def add_plan(self, plan: Plan, propagated: list[dict[str, Any]]) -> None:
        self.plans.append((plan, propagated))

    def add_links(self, edges: list[Edge]) -> None:
        self._links.extend(edges)

    @property
    def decision_ids(self) -> list[str]:
        return [p.decision.id for p, _ in self.plans]

    async def _views(self, tx: AsyncManagedTransaction) -> dict[str, dict[str, Any]]:
        ids = sorted({i for plan, rows in self.plans for i in _fact_ids(plan, rows)})
        if not ids:
            return {}
        result = await repo.run(tx, queries.FACT_VIEWS, self.workspace_id, ids=ids)
        views: dict[str, dict[str, Any]] = {}
        for row in await result.data():
            f = to_native(row["f"])
            views[f["id"]] = fact_view(f, row["entity_name"])
        return views

    async def finish(
        self,
        tx: AsyncManagedTransaction,
        key: tuple[str, ...],  # (entity_id, predicate, context[, scope, user_id])
        chain_before: set[Edge],
    ) -> list[Event]:
        """Events for everything recorded, with each fact in its state at the end of the tx."""
        views = await self._views(tx)
        after = await chain_edges(tx, *key, workspace_id=self.workspace_id)
        events: list[Event] = []
        last = len(self.plans) - 1
        for i, (plan, rows) in enumerate(self.plans):
            d = plan.decision
            events.append(("decision.made", decision_payload(plan)))
            events += [("fact.upserted", {"fact": views[f]}) for f in _fact_ids(plan, rows)]
            edges: list[Edge] = [(f.id, "ABOUT", f.entity_id) for f in plan.create]
            edges += [
                (a, rel, b)
                for a, rel, b in plan.edges
                if rel not in ("FROM_SOURCE", "SUPERSEDES")  # SUPERSEDES comes from the chain diff
            ]
            if i == 0:
                edges += self._links
            events += [("edge.created", _edge(e)) for e in dict.fromkeys(edges)]
            # Assumes every SUPERSEDES edge links facts of one (entity, predicate, context) key.
            if i == last:  # the chain was rebuilt once, for the whole transaction
                events += [("edge.removed", _edge(e)) for e in sorted(chain_before - after)]
                events += [("edge.created", _edge(e)) for e in sorted(after - chain_before)]
            if rows:
                events.append(
                    (
                        "propagation.applied",
                        {
                            # With several bases the rows can't say which one reached whom.
                            "base_fact_id": plan.propagate_from[0],
                            "dependents": [
                                {k: r[k] for k in ("id", "hops", "confidence", "status")}
                                for r in rows
                            ],
                        },
                    )
                )
            if d.type is DecisionType.RESOLVE:
                winner, loser = d.affected_fact_ids[:2]
                # A person's decision has no gap test; show how far apart the facts were anyway.
                gap = d.gap
                if gap is None:
                    gap = abs(views[winner]["confidence"] - views[loser]["confidence"])
                events.append(
                    (
                        "dispute.resolved",
                        {
                            "winner_id": winner,
                            "loser_id": loser,
                            "decided_by": d.decided_by,
                            "gap": round(gap, 4),
                        },
                    )
                )
        return events


def _fact_ids(plan: Plan, rows: list[dict[str, Any]]) -> list[str]:
    d = plan.decision
    ids = [f.id for f in plan.create] + list(plan.update) + list(d.affected_fact_ids)
    if d.new_fact_id:
        ids.append(d.new_fact_id)
    ids += [r["id"] for r in rows]
    return list(dict.fromkeys(ids))
