"""Link a new fact to the facts it says it relies on (DEPENDS_ON, spec 2B)."""

from neo4j import AsyncManagedTransaction

from app.config import DEFAULT_WORKSPACE
from app.graph import queries, repo
from app.models import Claim
from app.registry import Registry
from app.write.resolve import normalise_name
from app.write.values import normalise


async def link_dependencies(
    tx: AsyncManagedTransaction,
    fact_id: str,
    claim: Claim,
    registry: Registry,
    workspace_id: str = DEFAULT_WORKSPACE,
    user_id: str = "",
) -> list[str]:
    """(fact)-[:DEPENDS_ON]->(target) for each depends_on ref that resolves; others are skipped.

    A ref names an entity, predicate and optional value. Nothing is ever created for it: an
    unknown entity or value just means we can't say what the fact relies on (spec: never infer).
    """
    linked: list[str] = []
    for ref in claim.depends_on:
        pred = registry.predicates.get(ref.predicate)
        if pred is None:
            continue
        value_norm = normalise(ref.value, pred.value_type) if ref.value else None
        result = await repo.run(
            tx,
            queries.DEPENDENCY_TARGETS,
            workspace_id,
            user_id=user_id,
            norm=normalise_name(ref.entity),
            predicate=ref.predicate,
            value_norm=value_norm,
            fact_id=fact_id,
        )
        targets = await result.data()
        if not targets:
            continue
        # Prefer the dependent's own context (prod relies on prod); newest version first.
        same = [t for t in targets if t["context"] == claim.context]
        target_id = (same or targets)[0]["id"]
        await repo.run(tx, queries.LINK_DEPENDS_ON, workspace_id, from_id=fact_id, to_id=target_id)
        linked.append(target_id)
    return linked
