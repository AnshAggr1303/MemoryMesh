"""Task 2.3: R13 resolve-by-evidence, human resolve, re-corroboration (pure; spec 1.1, 1.4, 1.6)."""

import pytest

from app.config import THRESHOLDS
from app.models import DecisionType, FactStatus, Relation
from app.write.engine import decide
from factories import claim, episode, fact, predicate, utc

MAR20, MAR22 = utc(2026, 3, 20), utc(2026, 3, 22)
PG = predicate("runs_postgres", half_life_days=90.0)
NO_DECAY = predicate("runs_postgres", half_life_days=None)
PG_CLAIM = claim("16", predicate="runs_postgres")


def pg(fid, conf, confirmed=MAR20, **kw):
    return fact(
        conf, confirmed, id=fid, predicate="runs_postgres", value=fid,
        value_norm=fid, valid_from=MAR20, status=FactStatus.disputed, **kw,
    )  # fmt: skip


def resolve(a, b, pred=PG, at=MAR22):
    from app.write.recovery import resolve_by_evidence

    return resolve_by_evidence(
        a, b, at, pred, episode_id="ep3", claim=PG_CLAIM, cfg=THRESHOLDS, created_at=MAR22
    )


def seed_pair():
    # 15: 0.85 confirmed Mar 20; 16: 0.995 after corroboration on Mar 22
    return pg("15", 0.85), pg("16", 0.995, MAR22)


@pytest.mark.case("ENG-R13-RESOLVE-AT-GAP")
def test_evidence_gap_of_0_158_resolves_to_the_corroborated_fact():
    a, b = seed_pair()
    plan = resolve(a, b)
    assert plan is not None, "R13: gap 0.158 >= RESOLVE_GAP must resolve"
    d = plan.decision
    assert (d.type, d.rule_id, d.decided_by) == (DecisionType.RESOLVE, "R13", "rule")
    assert d.gap == pytest.approx(0.158, abs=0.005), "R13 records the effective gap"
    assert plan.update["16"]["status"] == "current", "winner becomes current"
    assert plan.update["15"]["status"] == "rejected", "loser becomes rejected"


@pytest.mark.case("ENG-R13-RESOLVE-AT-GAP")
def test_resolve_plan_shape_has_no_rejected_by_edge_and_propagates_from_loser():
    a, b = seed_pair()
    plan = resolve(a, b)
    assert plan.edges == [], "R13 must not create REJECTED_BY (only the intern's exists, E3.1)"
    assert plan.create == [] and plan.decision.new_fact_id is None
    assert plan.propagate_from == ["15"], "dependents of the rejected loser are penalised"
    assert plan.rebuild_chain is True
    assert sorted(plan.decision.affected_fact_ids) == ["15", "16"]
    assert plan.decision.episode_id == "ep3" and plan.decision.claim == PG_CLAIM
    assert plan.decision.seq == 1, "R13 decisions sort after the engine's decision (seq 0)"
    assert plan.decision.created_at == MAR22


@pytest.mark.case("ENG-R13-RESOLVE-AT-GAP")
def test_resolution_is_symmetric_in_argument_order():
    a, b = seed_pair()
    assert resolve(a, b).update == resolve(b, a).update, "R13 must not depend on argument order"
    assert resolve(a, b).propagate_from == resolve(b, a).propagate_from


@pytest.mark.case("ENG-R13-RESOLVE-AT-GAP")
def test_winner_with_closed_window_becomes_historical_not_current():
    a = pg("15", 0.60)
    b = pg("16", 0.90, valid_to=utc(2026, 4, 1))
    plan = resolve(a, b)
    assert plan.update["16"]["status"] == "historical", "a closed winner is not current"
    assert plan.update["15"]["status"] == "rejected"


@pytest.mark.case("ENG-R13-RESOLVE-AT-GAP")
def test_gap_exactly_at_resolve_gap_resolves_despite_float_error():
    a, b = pg("15", 0.80), pg("16", 0.90)
    assert abs(0.90 - 0.80) < THRESHOLDS.RESOLVE_GAP, "premise: float gap is 0.09999999999999998"
    plan = resolve(a, b, pred=NO_DECAY)
    assert plan is not None, "GAP_EPS must make a gap of exactly 0.10 resolve (>=, not >)"
    assert plan.update["16"]["status"] == "current"


@pytest.mark.case("ENG-R13-NO-RESOLVE-BELOW-GAP")
def test_gap_of_0_09_leaves_both_facts_disputed():
    a, b = pg("15", 0.80), pg("16", 0.89)
    assert resolve(a, b, pred=NO_DECAY) is None, "R13: gap 0.09 < RESOLVE_GAP means no plan"


@pytest.mark.case("ENG-R13-NO-RESOLVE-BELOW-GAP")
def test_equal_confidence_pair_is_never_resolved():
    assert resolve(pg("15", 0.85), pg("16", 0.85)) is None


def test_human_resolve_applies_the_same_effects_without_a_gap_test():
    from app.write.recovery import resolve_by_human

    a, b = pg("15", 0.85), pg("16", 0.90)  # gap 0.05, below RESOLVE_GAP
    plan = resolve_by_human(
        a, b, episode_id="ep2", claim=PG_CLAIM, reason="DBA confirmed 15", created_at=MAR22
    )
    d = plan.decision
    assert (d.type, d.rule_id, d.decided_by) == (DecisionType.RESOLVE, "HUMAN", "human")
    assert d.reason == "DBA confirmed 15" and d.gap is None
    assert plan.update == {"15": {"status": "current"}, "16": {"status": "rejected"}}
    assert plan.edges == [] and plan.propagate_from == ["16"] and plan.rebuild_chain is True


# ---------- PROP-RECORROBORATION-CLEARS (through decide) ----------

VC = predicate("verified_compatible", half_life_days=None, cardinality="multi", value_type="string")


def corroborate(foo):
    plan = decide(
        claim("foo", predicate="verified_compatible"),
        0.90,
        episode("qa_note", utc(2026, 3, 10), trust=0.90),
        [foo],
        {foo.id: Relation.same},
        VC,
        THRESHOLDS,
        entity_id="e1",
    )
    assert plan.decision.rule_id == "R3", "premise: same value corroborates"
    return plan.update[foo.id]


def foo_fact(**kw):
    return fact(
        id="foo", predicate="verified_compatible", value="foo", value_norm="foo",
        valid_from=utc(2026, 1, 20), last_confirmed_at=utc(2026, 1, 20), **kw,
    )  # fmt: skip


@pytest.mark.case("PROP-RECORROBORATION-CLEARS")
def test_corroborating_a_needs_review_fact_combines_with_pre_review_confidence():
    upd = corroborate(foo_fact(confidence=0.40, needs_review=True, pre_review_confidence=0.80))
    assert upd["confidence"] == pytest.approx(0.98, abs=1e-9), (
        "noisy_or(0.80, 0.90), not (0.40, 0.90)"
    )


@pytest.mark.case("PROP-RECORROBORATION-CLEARS")
def test_corroborating_a_needs_review_fact_clears_the_review_flags():
    upd = corroborate(foo_fact(confidence=0.40, needs_review=True, pre_review_confidence=0.80))
    assert upd["needs_review"] is False, "re-corroboration clears needs_review"
    assert "pre_review_confidence" in upd and upd["pre_review_confidence"] is None


@pytest.mark.case("PROP-RECORROBORATION-CLEARS")
def test_corroborating_a_healthy_fact_still_uses_its_own_confidence():
    upd = corroborate(foo_fact(confidence=0.40))
    assert upd["confidence"] == pytest.approx(0.94, abs=1e-9), "noisy_or(0.40, 0.90)"
