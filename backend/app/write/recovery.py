"""Recovery paths for disputes (spec 1.1 R13, 1.4). PURE: no I/O, no LLM.

A disputed pair is settled either by evidence (a clear lead in effective confidence) or by a
person. Both reject the loser and return the winner to current, or to historical if it has
since been closed. No REJECTED_BY edge is made: only an engine rejection (R6) has one.
"""

from datetime import datetime
from hashlib import sha1

from app.confidence import effective
from app.config import Thresholds
from app.models import Claim, Decision, DecisionType, Fact, FactStatus, Plan, Predicate


def _settle(
    winner: Fact,
    loser: Fact,
    *,
    episode_id: str,
    claim: Claim,
    created_at: datetime,
    rule_id: str,
    decided_by: str,
    reason: str,
    gap: float | None,
) -> Plan:
    digest = sha1(f"{episode_id}|{rule_id}|{winner.id}|{loser.id}".encode()).hexdigest()[:16]
    won = FactStatus.current if winner.valid_to is None else FactStatus.historical
    decision = Decision(
        id=f"d-{digest}",
        episode_id=episode_id,
        type=DecisionType.RESOLVE,
        rule_id=rule_id,
        decided_by=decided_by,  # type: ignore[arg-type]
        reason=reason,
        claim=claim,
        affected_fact_ids=[winner.id, loser.id],
        gap=gap,
        created_at=created_at,
        seq=1,
    )
    return Plan(
        decision=decision,
        update={winner.id: {"status": won.value}, loser.id: {"status": FactStatus.rejected.value}},
        # The loser stops being true, so its dependents are penalised (spec 1.6).
        propagate_from=[loser.id],
        rebuild_chain=True,
    )


def resolve_by_evidence(
    a: Fact,
    b: Fact,
    at: datetime,
    pred: Predicate,
    *,
    episode_id: str,
    claim: Claim,
    cfg: Thresholds,
    created_at: datetime,
) -> Plan | None:
    """R13: settle a disputed pair when one side leads by RESOLVE_GAP; otherwise leave it."""
    ea, eb = effective(a, at, pred), effective(b, at, pred)
    gap = abs(ea - eb)
    if gap + cfg.GAP_EPS < cfg.RESOLVE_GAP:
        return None
    winner, loser = (a, b) if ea >= eb else (b, a)
    return _settle(
        winner,
        loser,
        episode_id=episode_id,
        claim=claim,
        created_at=created_at,
        rule_id="R13",
        decided_by="rule",
        reason=f"Clear lead in confidence ({gap:.3f} >= {cfg.RESOLVE_GAP}) settles the dispute",
        gap=gap,
    )


def resolve_by_human(
    winner: Fact,
    loser: Fact,
    *,
    episode_id: str,
    claim: Claim,
    reason: str,
    created_at: datetime,
) -> Plan:
    """A person picks the winner: same effects as R13, with no gap test."""
    return _settle(
        winner,
        loser,
        episode_id=episode_id,
        claim=claim,
        created_at=created_at,
        rule_id="HUMAN",
        decided_by="human",
        reason=reason,
        gap=None,
    )
