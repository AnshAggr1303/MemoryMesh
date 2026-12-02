"""Fusion and ranking of retrieved facts (spec 2F). PURE: no I/O, no LLM."""

from dataclasses import dataclass
from datetime import datetime

from app.confidence import effective
from app.config import THRESHOLDS, Thresholds
from app.models import EpisodeRef, Fact, FactStatus, Predicate, ScoredFact


@dataclass(frozen=True)
class Candidate:
    fact: Fact
    entity_name: str
    sources: list[EpisodeRef]


def fuse(lists: dict[str, list[str]], k: int = THRESHOLDS.RRF_K) -> dict[str, float]:
    """Reciprocal rank fusion of best-first id lists, scaled so the best fact has r = 1.0."""
    raw: dict[str, float] = {}
    for ids in lists.values():
        for rank, fact_id in enumerate(ids, start=1):
            raw[fact_id] = raw.get(fact_id, 0.0) + 1.0 / (k + rank)
    top = max(raw.values(), default=0.0)
    return {i: v / top for i, v in raw.items()} if top else {}


def drop_shadowed_globals(cands: list[Candidate], context: str | None) -> list[Candidate]:
    """With a context asked for, a global fact yields to a fact of that context for the same key."""
    if context is None:
        return cands
    shadowed = {
        (c.fact.entity_id, c.fact.predicate)
        for c in cands
        if c.fact.context == context and context != "global"
    }
    return [
        c
        for c in cands
        if not (c.fact.context == "global" and (c.fact.entity_id, c.fact.predicate) in shadowed)
    ]


def rank(
    cands: list[Candidate],
    r: dict[str, float],
    at: datetime,
    preds: dict[str, Predicate],
    cfg: Thresholds = THRESHOLDS,
) -> list[ScoredFact]:
    """score = r * (0.5 + 0.5 * c_eff) * (0.9 if disputed). A fact missing from `r` was reached
    by expansion only, so it keeps a fixed low relevance. No recency term: the as-of filter has
    already removed everything not valid at `at`."""
    # Capped at the weakest direct hit, so "below every direct hit" holds even for a hit that one
    # list ranked far down (its r can be under 0.3).
    expansion_r = min([cfg.RANK_EXPANSION_R, *r.values()])
    scored: list[ScoredFact] = []
    for c in cands:
        f = c.fact
        c_eff = effective(f, at, preds[f.predicate])
        rel = r.get(f.id, expansion_r)
        penalty = cfg.RANK_DISPUTED_FACTOR if f.status is FactStatus.disputed else 1.0
        score = rel * (cfg.RANK_CONF_FLOOR + (1 - cfg.RANK_CONF_FLOOR) * c_eff) * penalty
        flags = []
        if f.status is FactStatus.disputed:
            flags.append("disputed")
        if f.needs_review:
            flags.append("needs_review")
        if f.time_basis.value == "implicit":
            flags.append("implicit_time")
        scored.append(
            ScoredFact(
                fact=f,
                entity_name=c.entity_name,
                score=score,
                effective_confidence=c_eff,
                sources=c.sources,
                flags=flags,  # type: ignore[arg-type]
            )
        )
    # On equal scores a direct hit comes before an expansion-only fact, then newer, then by id.
    scored.sort(
        key=lambda s: (-s.score, s.fact.id not in r, -s.fact.valid_from.timestamp(), s.fact.id)
    )
    return scored
