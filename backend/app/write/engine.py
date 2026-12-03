"""The conflict engine: decide() runs rules R0-R12 of spec 1.1. PURE: no I/O, no LLM.

The only LLM-dependent input, the value relation, arrives precomputed in `rels`.
R13 (resolve a dispute by evidence) runs in apply.py after the write.
"""

from collections.abc import Collection, Mapping
from hashlib import sha1

from app.confidence import effective, noisy_or
from app.config import Thresholds
from app.models import (
    Claim,
    Decision,
    DecisionType,
    Episode,
    Fact,
    FactStatus,
    Plan,
    Precision,
    Predicate,
    Relation,
)
from app.write.timeline import resplit
from app.write.timeparse import comparable
from app.write.values import normalise

_CLAIM_END = object()  # sentinel: "use the claim's own valid_to"
LIVE = (FactStatus.current, FactStatus.historical, FactStatus.disputed)
_AGREE = (Relation.same, Relation.refines, Relation.generalizes)


class _Ctx:
    """Everything about the incoming claim that every rule needs."""

    def __init__(
        self, claim: Claim, conf: float, ep: Episode, pred: Predicate, entity_id: str
    ) -> None:
        self.claim, self.conf, self.ep, self.pred, self.entity_id = claim, conf, ep, pred, entity_id
        self.t = claim.valid_from or ep.occurred_at
        # Ids are derived from the inputs so the engine stays deterministic and replayable.
        key = f"{ep.id}|{claim.subject}|{claim.predicate}|{claim.object}|{claim.context}"
        digest = sha1(key.encode()).hexdigest()[:16]
        self.fact_id, self.decision_id = f"f-{digest}", f"d-{digest}"

    def new_fact(
        self,
        status: FactStatus,
        *,
        valid_from: object = None,
        valid_to: object = _CLAIM_END,
        confidence: float | None = None,
        precision: Precision | None = None,
    ) -> Fact:
        c = self.claim
        value_norm = normalise(c.object, self.pred.value_type)
        return Fact(
            id=self.fact_id,
            entity_id=self.entity_id,
            predicate=c.predicate,
            value=c.object,
            value_norm=value_norm,
            context=c.context,
            valid_from=valid_from or self.t,  # type: ignore[arg-type]
            valid_to=c.valid_to if valid_to is _CLAIM_END else valid_to,  # type: ignore[arg-type]
            precision=precision or c.precision,
            time_basis=c.time_basis,
            recorded_at=self.ep.ingested_at,
            confidence=self.conf if confidence is None else confidence,
            last_confirmed_at=self.ep.occurred_at,
            status=status,
            text=f"{c.subject} {c.predicate} {value_norm} ({c.context})",
            workspace_id=self.ep.workspace_id,
            scope=self.ep.scope,
            user_id=(self.ep.user_id or "") if self.ep.scope == "user" else "",
        )

    def decision(
        self,
        dtype: DecisionType,
        rule: str,
        reason: str,
        *,
        new: Fact | None = None,
        affected: list[str] | None = None,
        rel: Relation | None = None,
        gap: float | None = None,
    ) -> Decision:
        return Decision(
            id=self.decision_id,
            episode_id=self.ep.id,
            type=dtype,
            rule_id=rule,
            decided_by="rule",
            reason=reason,
            claim=self.claim,
            new_fact_id=new.id if new else None,
            affected_fact_ids=affected or [],
            relation=rel,
            gap=gap,
            created_at=self.ep.ingested_at,
        )


def _contains(f: Fact, t: object) -> bool:
    return f.valid_from <= t and (f.valid_to is None or t < f.valid_to)  # type: ignore[operator]


def _coexist(x: _Ctx, rule: str, reason: str) -> Plan:
    n = x.new_fact(FactStatus.current)
    return Plan(decision=x.decision(DecisionType.COEXIST, rule, reason, new=n), create=[n])


def _duplicate(x: _Ctx, rule: str, e: Fact, rel: Relation) -> Plan:
    update: dict[str, object] = {
        "confidence": noisy_or(e.confidence, x.conf),
        "last_confirmed_at": x.ep.occurred_at,
    }
    if e.needs_review and e.pre_review_confidence is not None:
        # A fresh source re-confirms a fact whose base changed: restore its confidence from
        # before the penalty and combine, instead of building on the halved value (spec 1.6).
        update["confidence"] = noisy_or(e.pre_review_confidence, x.conf)
        update["needs_review"] = False
        update["pre_review_confidence"] = None
    # An earlier, comparable claim means the fact has held for longer than we knew.
    if x.t < e.valid_from and comparable(x.t, x.claim.precision, e.valid_from, e.precision):
        update["valid_from"] = x.t
    why = "same value" if rel is Relation.same else "less specific value agrees"
    return Plan(
        decision=x.decision(
            DecisionType.DUPLICATE,
            rule,
            f"Corroborates existing fact: {why}",
            affected=[e.id],
            rel=rel,
        ),
        update={e.id: update},
        edges=[(e.id, "FROM_SOURCE", x.ep.id)],
    )


def _dispute(x: _Ctx, rule: str, e: Fact, rel: Relation, gap: float | None, why: str) -> Plan:
    n = x.new_fact(FactStatus.disputed)
    return Plan(
        decision=x.decision(
            DecisionType.DISPUTE, rule, why, new=n, affected=[e.id], rel=rel, gap=gap
        ),
        create=[n],
        update={e.id: {"status": FactStatus.disputed.value}},
        edges=[(n.id, "CONFLICTS_WITH", e.id)],
    )


def _after_gate(
    x: _Ctx, e: Fact, anchors: list[Fact], same_ctx: list[Fact], rel: Relation, gap: float | None
) -> Plan:
    """Rules R7-R12: the claim survived the trust gate, now time and value decide."""
    if rel is Relation.unclear:
        return _dispute(
            x, "R7", e, rel, gap, "Judge unsure how the values relate: never overwrite on a guess"
        )
    if rel is Relation.refines and x.t >= e.valid_from:
        # Inherit E's whole window: a refinement of a closed fact must not reopen the key.
        end = e.valid_to if x.claim.valid_to is None else x.claim.valid_to
        n = x.new_fact(
            FactStatus.current if end is None else FactStatus.historical,
            valid_from=e.valid_from,
            valid_to=end,
            confidence=noisy_or(e.confidence, x.conf),
        )
        return Plan(
            decision=x.decision(
                DecisionType.REFINE,
                "R8",
                "More specific value of the same fact",
                new=n,
                affected=[e.id],
                rel=rel,
                gap=gap,
            ),  # fmt: skip
            create=[n],
            update={e.id: {"status": FactStatus.refined.value}},
            edges=[(n.id, "REFINES", e.id)],
        )
    if rel is Relation.compatible:
        n = x.new_fact(FactStatus.current)
        return Plan(
            decision=x.decision(
                DecisionType.COEXIST,
                "R9",
                "Values are compatible: both hold",
                new=n,
                affected=[e.id],
                rel=rel,
                gap=gap,
            ),  # fmt: skip
            create=[n],
        )
    if not comparable(x.t, x.claim.precision, e.valid_from, e.precision):
        return _dispute(
            x, "R10", e, rel, gap, "Different values with overlapping time windows: order unknown"
        )
    if e.valid_to is None and x.t > e.valid_from and x.claim.valid_to is None:
        # A disputed pair has two open facts; a later change closes both (spec 1.4).
        closing = [a for a in anchors if a.valid_to is None and x.t > a.valid_from] or [e]
        n = x.new_fact(FactStatus.current)
        closed = {"valid_to": x.t, "status": FactStatus.historical.value}
        return Plan(
            decision=x.decision(
                DecisionType.SUPERSEDE,
                "R11",
                "Later change replaces the open fact",
                new=n,
                affected=[a.id for a in closing],
                rel=rel,
                gap=gap,
            ),  # fmt: skip
            create=[n],
            update={a.id: dict(closed) for a in closing},
            edges=[(n.id, "SUPERSEDES", a.id) for a in closing],
            propagate_from=[a.id for a in closing],
        )
    # R12: the claim lands in the past, so the timeline is re-split and N is historical.
    n0 = x.new_fact(FactStatus.historical)
    try:
        created, updates = resplit(same_ctx, n0)
    except ValueError:
        # Two anchors, one still open: the order is not known well enough to split.
        return _dispute(x, "R10", e, rel, gap, "Cannot place the claim in the timeline: disputed")
    edges = [(c.id, "SPLIT_FROM", fid) for c in created[1:] for fid in updates]
    return Plan(
        decision=x.decision(
            DecisionType.BACKFILL,
            "R12",
            "Late fact about the past: timeline re-split",
            new=created[0],
            affected=list(updates) or [e.id],
            rel=rel,
            gap=gap,
        ),  # fmt: skip
        create=created,
        update=updates,
        edges=edges,
        rebuild_chain=True,
    )


def decide(
    claim: Claim,
    conf: float,
    episode: Episode,
    facts: list[Fact],
    rels: Mapping[str, Relation],
    pred: Predicate,
    cfg: Thresholds,
    *,
    entity_id: str,
    fact_sources: Mapping[str, Collection[str]] | None = None,
) -> Plan:
    """Evaluate one claim against the facts of its (entity, predicate); first rule to match wins.

    `fact_sources` maps a fact id to the source_names behind it; R5 needs it to tell an
    independent source from the same one repeating itself.
    """
    x = _Ctx(claim, conf, episode, pred, entity_id)
    same_ctx = [f for f in facts if f.context == claim.context and f.status in LIVE]

    if not same_ctx:
        if any(f.context != claim.context and f.status in LIVE for f in facts):
            return _coexist(x, "R1", "Same property, but only in another context")
        n = x.new_fact(FactStatus.current)
        return Plan(
            decision=x.decision(DecisionType.NEW, "R0", "First fact for this key", new=n),
            create=[n],
        )

    if pred.cardinality == "multi":
        matches = [f for f in same_ctx if rels.get(f.id) in _AGREE]
        if not matches:
            return _coexist(x, "R2", "Multi-valued predicate: another value is added")
        same_ctx = matches

    first = min(same_ctx, key=lambda f: f.valid_from)
    anchors = [f for f in same_ctx if _contains(f, x.t)]
    if anchors:
        candidates = anchors
    elif x.t < first.valid_from:
        candidates = [first]  # before the first change point, F1 stands in for the anchor
    else:
        candidates = [max((f for f in same_ctx if f.valid_from <= x.t), key=lambda f: f.valid_from)]

    # Agreement is checked before the trust gap, so a weak but agreeing claim still corroborates.
    for rule, wanted in (("R3", Relation.same), ("R4", Relation.generalizes)):
        for c in candidates:
            if rels.get(c.id) is wanted:
                return _duplicate(x, rule, c, wanted)

    revived: Fact | None = None
    if fact_sources is not None:
        for r in facts:
            sources = fact_sources.get(r.id) or ()
            if (
                r.status is FactStatus.rejected
                and r.context == claim.context
                and rels.get(r.id) is Relation.same
                and sources
                and episode.source_name not in sources
            ):
                revived = r  # independent corroboration of a rejected claim
                x.conf = noisy_or(x.conf, r.confidence)
                break

    if anchors:
        e = max(anchors, key=lambda f: effective(f, episode.occurred_at, pred))
        gap: float | None = effective(e, episode.occurred_at, pred) - x.conf
    else:
        e, gap = candidates[0], None  # no anchor, nothing to out-vote

    if gap is not None and gap + cfg.GAP_EPS >= cfg.REJECT_GAP:
        n = x.new_fact(FactStatus.rejected)
        return Plan(
            decision=x.decision(
                DecisionType.REJECT,
                "R6",
                "Existing fact is much more trusted than this claim",
                new=n,
                affected=[e.id],
                rel=rels.get(e.id),
                gap=gap,
            ),  # fmt: skip
            create=[n],
            edges=[(n.id, "REJECTED_BY", e.id)],
        )

    # A missing relation means we know too little: dispute, never overwrite on a guess.
    plan = _after_gate(x, e, anchors, same_ctx, rels.get(e.id, Relation.unclear), gap)
    if revived is None:
        return plan

    new_id = plan.decision.new_fact_id
    revive = plan.decision.model_copy(
        update={
            "type": DecisionType.REVIVE,
            "rule_id": "R5",
            "reason": "Independent source corroborates a rejected claim",
            "judge": {"inner_rule": plan.decision.rule_id},
        }
    )
    edges = plan.edges + ([(new_id, "REVIVES", revived.id)] if new_id else [])
    return plan.model_copy(update={"decision": revive, "edges": edges})
