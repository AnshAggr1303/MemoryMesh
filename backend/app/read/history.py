"""History of a key and the full explanation of one fact (spec 2C)."""

from datetime import datetime
from typing import Any

from neo4j import AsyncDriver

from app.confidence import effective
from app.graph import queries
from app.graph.convert import to_native
from app.graph.episodes import decision_from_node
from app.models import EpisodeRef, ExplainResult, Fact
from app.registry import load_registry
from app.write.resolve import normalise_name


def _result(row: Any, at: datetime) -> ExplainResult:
    fact = Fact(**to_native(row["fact"]))
    preds = load_registry().predicates
    decisions = sorted(
        (decision_from_node(d) for d in row["decisions"]), key=lambda d: (d.created_at, d.seq)
    )
    return ExplainResult(
        fact=fact,
        effective_confidence=effective(fact, at, preds[fact.predicate]),
        sources=[EpisodeRef(**to_native(s)) for s in row["sources"]],
        decisions=decisions,
        replaced=[Fact(**to_native(x)) for x in row["replaced"]],
        rivals=[Fact(**to_native(x)) for x in row["rivals"]],
        depends_on=[Fact(**to_native(x)) for x in row["depends_on"]],
        dependents=[Fact(**to_native(x)) for x in row["dependents"]],
    )


async def history(
    driver: AsyncDriver, entity: str, predicate: str, context: str | None, at: datetime
) -> list[ExplainResult]:
    """Every version of one key (all statuses), oldest first, each with its decisions."""
    records, _, _ = await driver.execute_query(
        queries.HISTORY, entity=normalise_name(entity), predicate=predicate, context=context
    )
    return [_result(r, at) for r in records]


async def explain(driver: AsyncDriver, fact_id: str, at: datetime) -> ExplainResult | None:
    records, _, _ = await driver.execute_query(queries.EXPLAIN, id=fact_id)
    return _result(records[0], at) if records else None
