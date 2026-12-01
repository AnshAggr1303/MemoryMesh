from datetime import timedelta

import pytest

from app.config import THRESHOLDS
from app.models import DecisionType, FactStatus, Plan, Relation, TimeBasis
from app.write.engine import decide
from factories import claim, episode, fact, predicate, utc

JAN5, FEB15, FEB20, FEB28 = utc(2026, 1, 5), utc(2026, 2, 15), utc(2026, 2, 20), utc(2026, 2, 28)
MAR2, MAR10, MAR12, MAR20 = utc(2026, 3, 2), utc(2026, 3, 10), utc(2026, 3, 12), utc(2026, 3, 20)
APR2 = utc(2026, 4, 2)
R = Relation


def run(clm, conf, ep, facts, rels, pred=None, fact_sources=None) -> Plan:
    return decide(
        clm,
        conf,
        ep,
        facts,
        rels,
        pred or predicate(),
        THRESHOLDS,
        entity_id="e1",
        fact_sources=fact_sources,
    )


# ---------- R0 / R1 / R2 ----------


@pytest.mark.case("ENG-R0-NEW-FIRST-FACT")
def test_first_fact_for_key_is_new_current_with_source_trust_confidence():
    ep = episode("runbook", JAN5, trust=0.90)
    plan = run(claim("Python 3.10"), 0.90, ep, [], {})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.NEW, "R0")
    assert len(plan.create) == 1 and plan.create[0].status == FactStatus.current
    assert plan.create[0].confidence == pytest.approx(0.90), "new fact confidence = conf"
    assert plan.decision.new_fact_id == plan.create[0].id
    assert plan.update == {} and plan.edges == [], "R0 touches nothing else"


@pytest.mark.case("ENG-R1-COEXIST-OTHER-CONTEXT")
def test_claim_in_new_context_coexists_and_leaves_other_context_untouched():
    prod = fact(0.90, last_confirmed_at=MAR2)
    plan = run(
        claim("Python 3.13", context="staging"),
        0.95,
        episode("deploy_log", MAR10),
        [prod],
        {"f1": R.different},
    )
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.COEXIST, "R1")
    assert plan.create[0].status == FactStatus.current and plan.create[0].context == "staging"
    assert plan.update == {}, "prod fact must be untouched"


@pytest.mark.case("ENG-R2-COEXIST-MULTI-VALUED")
def test_multi_valued_predicate_with_unrelated_value_coexists():
    pred = predicate("verified_compatible", None, cardinality="multi", value_type="string")
    foo = fact(0.80, last_confirmed_at=JAN5, value="foo", value_norm="foo", predicate=pred.name)
    plan = run(
        claim("bar", predicate=pred.name),
        0.80,
        episode("qa_note", MAR2),
        [foo],
        {"f1": R.different},
        pred,
    )
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.COEXIST, "R2")
    assert plan.create[0].status == FactStatus.current
    assert plan.update == {}, "foo stays current"


# ---------- R3 / R4 ----------


@pytest.mark.case("ENG-R3-DUPLICATE-CORROBORATES")
def test_same_value_corroborates_with_noisy_or_and_adds_no_fact():
    ep = episode("ops_chat", MAR2)
    e = fact(0.95, last_confirmed_at=MAR2)
    plan = run(claim("Python 3.12"), 0.90, ep, [e], {"f1": R.same})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.DUPLICATE, "R3")
    assert plan.create == [], "no new fact on duplicate"
    assert plan.update["f1"]["confidence"] == pytest.approx(0.995, abs=1e-9)
    assert plan.update["f1"]["last_confirmed_at"] == ep.occurred_at
    assert ("f1", "FROM_SOURCE", ep.id) in plan.edges, "source is added to the fact"
    assert plan.decision.affected_fact_ids == ["f1"] and plan.decision.new_fact_id is None


@pytest.mark.case("ENG-R3-WEAK-DUPLICATE-NOT-REJECTED")
def test_weak_agreeing_claim_is_duplicate_not_reject():
    e = fact(0.995, last_confirmed_at=MAR2)
    plan = run(claim("Python 3.12"), 0.50, episode("intern_slack", MAR2), [e], {"f1": R.same})
    assert plan.decision.type == DecisionType.DUPLICATE, "agreement is checked before trust gap"
    assert plan.decision.rule_id == "R3"
    assert plan.create == [], "a weak duplicate must not be stored as rejected"


@pytest.mark.case("ENG-R3-EARLIER-DUPLICATE-EXTENDS")
def test_earlier_comparable_duplicate_moves_valid_from_back():
    e = fact(0.90, last_confirmed_at=MAR2)
    clm = claim("Python 3.12", valid_from=FEB28, time_basis=TimeBasis.stated)
    plan = run(clm, 0.90, episode("runbook", MAR10), [e], {"f1": R.same})
    assert plan.decision.type == DecisionType.DUPLICATE
    assert plan.update["f1"]["valid_from"] == FEB28, "valid_from moves to 2026-02-28"


@pytest.mark.case("ENG-R4-GENERALIZE-CORROBORATES")
def test_less_specific_claim_corroborates_specific_fact_via_r4():
    e = fact(0.995, last_confirmed_at=MAR2, value="Python 3.12.4", value_norm="3.12.4")
    ep = episode("ops_chat", MAR10)
    plan = run(claim("3.12"), 0.90, ep, [e], {"f1": R.generalizes})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.DUPLICATE, "R4")
    assert plan.create == [], "no new fact"
    assert plan.update["f1"]["confidence"] == pytest.approx(0.9995, abs=1e-9), "3.12.4 corroborated"
    assert ("f1", "FROM_SOURCE", ep.id) in plan.edges


# ---------- R5 ----------


def _rejected_310(conf: float):
    return fact(
        conf,
        last_confirmed_at=MAR10,
        id="r1",
        status=FactStatus.rejected,
        value="Python 3.10",
        value_norm="3.10",
    )


@pytest.mark.case("ENG-R5-REVIVE-INDEPENDENT-SOURCE")
def test_independent_source_revives_rejected_claim_with_combined_confidence():
    cur = fact(0.60, last_confirmed_at=MAR12, valid_from=MAR2)  # 0.60 effective on Mar 12
    ep = episode("monitoring", MAR12)
    plan = run(
        claim("Python 3.10"),
        0.50,
        ep,
        [cur, _rejected_310(0.50)],
        {"f1": R.different, "r1": R.same},
        fact_sources={"r1": {"priya"}},
    )
    assert plan.decision.type == DecisionType.REVIVE and plan.decision.rule_id == "R5"
    assert plan.create[0].confidence == pytest.approx(0.75, abs=1e-9), "noisy-or(0.50, 0.50)"
    assert plan.create[0].status != FactStatus.rejected, "gap 0.60-0.75 < 0.30, not rejected again"
    assert (plan.create[0].id, "REVIVES", "r1") in plan.edges
    assert plan.decision.judge is not None and "inner_rule" in plan.decision.judge


@pytest.mark.case("ENG-R5-REVIVE-STILL-REJECTED")
def test_revival_that_still_loses_the_gap_stores_rejected_with_combined_confidence():
    cur = fact(0.995, last_confirmed_at=MAR12, valid_from=MAR2)
    plan = run(
        claim("Python 3.10"),
        0.50,
        episode("monitoring", MAR12),
        [cur, _rejected_310(0.30)],
        {"f1": R.different, "r1": R.same},
        fact_sources={"r1": {"priya"}},
    )
    assert plan.decision.type == DecisionType.REJECT and plan.decision.rule_id == "R6"
    assert plan.create[0].status == FactStatus.rejected
    assert plan.create[0].confidence == pytest.approx(0.65, abs=1e-9), "combined noisy-or(0.5,0.3)"


@pytest.mark.case("ENG-R5-NO-REVIVE-SAME-SOURCE")
def test_same_source_repeating_itself_is_rejected_again():
    cur = fact(0.90, last_confirmed_at=MAR12, valid_from=MAR2)
    plan = run(
        claim("Python 3.10"),
        0.50,
        episode("priya", MAR12),
        [cur, _rejected_310(0.50)],
        {"f1": R.different, "r1": R.same},
        fact_sources={"r1": {"priya"}},
    )
    assert plan.decision.type == DecisionType.REJECT and plan.decision.rule_id == "R6"
    assert plan.create[0].confidence == pytest.approx(0.50), "no noisy-or without independence"
    assert not any(e[1] == "REVIVES" for e in plan.edges), "same source_name is not independent"


# ---------- R6 ----------


@pytest.mark.case("ENG-R6-REJECT-WEAK-LATER-CLAIM")
def test_weak_later_claim_is_rejected_not_superseded():
    old = fact(
        0.90,
        last_confirmed_at=JAN5,
        valid_from=JAN5,
        valid_to=MAR2,
        id="a",
        value="Python 3.10",
        value_norm="3.10",
    )
    cur = fact(0.995, last_confirmed_at=MAR2, valid_from=MAR2, id="b")
    plan = run(
        claim("Python 3.10"),
        0.50,
        episode("intern_slack", MAR10),
        [old, cur],
        {"a": R.same, "b": R.different},
    )
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.REJECT, "R6")
    assert plan.decision.gap == pytest.approx(0.44, abs=0.005)
    assert plan.create[0].status == FactStatus.rejected
    assert (plan.create[0].id, "REJECTED_BY", "b") in plan.edges
    assert plan.update == {}, "3.12 untouched; closed 3.10 is not an anchor at Mar 10"


@pytest.mark.case("ENG-R6-STALE-FACT-EASIER-TO-OVERTURN")
def test_decayed_open_fact_is_not_rejection_anchor_gap_negative():
    start = utc(2026, 1, 1)
    now = start + timedelta(days=180)  # effective 0.90 * 2^-2 = 0.225
    old = fact(0.90, last_confirmed_at=start, valid_from=start)
    plan = run(claim("Python 3.13"), 0.50, episode("ops_chat", now), [old], {"f1": R.different})
    assert plan.decision.type != DecisionType.REJECT, "0.225 - 0.50 is below REJECT_GAP"
    assert plan.decision.type == DecisionType.SUPERSEDE, "goes on to the time rules"
    assert plan.decision.gap == pytest.approx(-0.275, abs=0.005)


# ---------- R7 - R11 ----------


@pytest.mark.case("ENG-R7-UNSURE-JUDGE-DISPUTES")
def test_unclear_relation_disputes_and_overwrites_nothing():
    pred = predicate("owner_team", 180.0, value_type="string")
    e = fact(
        0.85, last_confirmed_at=MAR2, value="Platform", value_norm="platform", predicate=pred.name
    )
    plan = run(
        claim("Infra", predicate=pred.name),
        0.90,
        episode("ops_chat", MAR10),
        [e],
        {"f1": R.unclear},
        pred,
    )
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.DISPUTE, "R7")
    assert plan.create[0].status == FactStatus.disputed
    assert plan.update["f1"]["status"] == "disputed"
    assert "valid_to" not in plan.update["f1"], "never overwrite on a guess"


@pytest.mark.case("ENG-R8-REFINE-VERSION-PATCH")
def test_patch_version_refines_and_inherits_valid_from():
    e = fact(0.995, last_confirmed_at=MAR2, valid_from=MAR2)
    plan = run(claim("Python 3.12.4"), 0.90, episode("health_check", MAR12), [e], {"f1": R.refines})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.REFINE, "R8")
    n = plan.create[0]
    assert n.valid_from == MAR2, "new fact inherits E.valid_from"
    assert n.confidence == pytest.approx(0.9995, abs=1e-9)
    assert n.status == FactStatus.current
    assert plan.update["f1"]["status"] == "refined"
    assert (n.id, "REFINES", "f1") in plan.edges
    assert plan.propagate_from == [], "a refinement does not penalise dependents"


@pytest.mark.case("ENG-R9-COEXIST-COMPATIBLE")
def test_compatible_relation_coexists_with_existing_fact():
    e = fact(0.90, last_confirmed_at=MAR2)
    plan = run(claim("Python 3.13"), 0.90, episode("ops_chat", MAR10), [e], {"f1": R.compatible})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.COEXIST, "R9")
    assert plan.create[0].status == FactStatus.current
    assert plan.update == {}, "existing fact stays current"


@pytest.mark.case("ENG-R10-DISPUTE-SAME-DAY")
def test_same_day_different_value_disputes_both():
    pred = predicate("runs_postgres")
    e = fact(
        0.85,
        last_confirmed_at=MAR20,
        valid_from=MAR20,
        predicate=pred.name,
        value="Postgres 15",
        value_norm="15",
    )
    plan = run(
        claim("Postgres 16", predicate=pred.name),
        0.90,
        episode("ops_chat", MAR20),
        [e],
        {"f1": R.different},
        pred,
    )
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.DISPUTE, "R10")
    assert plan.create[0].status == FactStatus.disputed
    assert plan.update["f1"]["status"] == "disputed"
    assert (plan.create[0].id, "CONFLICTS_WITH", "f1") in plan.edges
    assert "valid_to" not in plan.update["f1"], "E.valid_to untouched"


@pytest.mark.case("ENG-R11-SUPERSEDE-LATER-CHANGE")
def test_later_comparable_different_value_supersedes_open_fact():
    e = fact(0.90, last_confirmed_at=JAN5, valid_from=JAN5, value="Python 3.10", value_norm="3.10")
    clm = claim("Python 3.12", valid_from=MAR2, time_basis=TimeBasis.relative)
    plan = run(clm, 0.95, episode("deploy_log", MAR2), [e], {"f1": R.different})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.SUPERSEDE, "R11")
    assert plan.update["f1"] == {"valid_to": MAR2, "status": "historical"}
    assert plan.create[0].status == FactStatus.current
    assert (plan.create[0].id, "SUPERSEDES", "f1") in plan.edges
    assert plan.propagate_from == ["f1"], "dependents of 3.10 are queued for review"


# ---------- R12 ----------


@pytest.mark.case("ENG-R12-BACKFILL-INSIDE-CLOSED")
def test_claim_inside_closed_interval_plans_three_way_split():
    e = fact(
        0.90,
        last_confirmed_at=JAN5,
        valid_from=JAN5,
        valid_to=MAR2,
        id="e",
        value="Python 3.10",
        value_norm="3.10",
    )
    clm = claim("Python 3.11", valid_from=FEB15, valid_to=FEB20, time_basis=TimeBasis.stated)
    plan = run(clm, 0.80, episode("email", APR2), [e], {"e": R.different})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.BACKFILL, "R12")
    assert plan.rebuild_chain is True
    n, copy = plan.create
    assert (n.valid_from, n.valid_to, n.status) == (FEB15, FEB20, FactStatus.historical)
    assert (copy.valid_from, copy.valid_to, copy.value_norm) == (FEB20, MAR2, "3.10")
    assert (copy.id, "SPLIT_FROM", "e") in plan.edges, "E' is linked SPLIT_FROM E"
    assert plan.update == {"e": {"valid_to": FEB15}}, "E truncated at t"
    assert plan.decision.new_fact_id == n.id


@pytest.mark.case("ENG-R12-BACKFILL-BEFORE-FIRST")
def test_claim_before_first_fact_backfills_and_skips_reject_gate():
    first = fact(
        0.90, last_confirmed_at=JAN5, valid_from=JAN5, value="Python 3.10", value_norm="3.10"
    )
    clm = claim("Python 3.9", valid_from=utc(2025, 11, 1), time_basis=TimeBasis.stated)
    # gap would be 0.90 - 0.50 = 0.40 >= REJECT_GAP if R6 were (wrongly) applied
    plan = run(clm, 0.50, episode("email", JAN5), [first], {"f1": R.different})
    assert plan.decision.type == DecisionType.BACKFILL, "no anchor before F1, so no R6"
    n = plan.create[0]
    assert (n.valid_from, n.valid_to, n.status) == (utc(2025, 11, 1), JAN5, FactStatus.historical)
    assert plan.update == {}, "F1 is not modified"
    assert plan.rebuild_chain is True


@pytest.mark.case("ENG-R3-EARLIER-NOT-COMPARABLE-NO-MOVE")
def test_earlier_duplicate_in_same_window_does_not_move_valid_from():
    e = fact(0.90, last_confirmed_at=MAR2, valid_from=MAR2)
    # a month-precision claim for March overlaps the day-precision fact on Mar 2
    clm = claim("Python 3.12", valid_from=utc(2026, 3, 1), precision="month")
    plan = run(clm, 0.90, episode("runbook", MAR10), [e], {"f1": R.same})
    assert plan.decision.type == DecisionType.DUPLICATE
    assert "valid_from" not in plan.update["f1"], "order unknown, so the start is not moved"


@pytest.mark.case("ENG-R8-REFINE-KEEPS-CLOSED-INTERVAL")
def test_refine_of_closed_fact_stays_closed_and_historical():
    a = fact(0.90, last_confirmed_at=JAN5, valid_from=JAN5, valid_to=MAR2, id="a")
    b = fact(0.995, last_confirmed_at=MAR2, valid_from=MAR2, id="b", value="Python 3.12")
    clm = claim("Python 3.10.4", valid_from=utc(2026, 2, 1), time_basis=TimeBasis.stated)
    plan = run(
        clm, 0.90, episode("health_check", MAR10), [a, b], {"a": R.refines, "b": R.different}
    )
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.REFINE, "R8")
    n = plan.create[0]
    assert n.valid_to == MAR2, "inherits E's end, so it cannot overlap the later fact"
    assert n.status == FactStatus.historical


@pytest.mark.case("ENG-R11-CLOSES-WHOLE-DISPUTED-PAIR")
def test_supersede_closes_both_facts_of_a_disputed_pair():
    pred = predicate("runs_postgres")
    kw = dict(
        last_confirmed_at=MAR20,
        valid_from=MAR20,
        status=FactStatus.disputed,
        predicate=pred.name,
    )
    a, b = fact(0.85, id="a", **kw), fact(0.80, id="b", **kw)
    apr20 = utc(2026, 4, 20)
    plan = run(
        claim("Postgres 17", predicate=pred.name, valid_from=apr20),
        0.95,
        episode("deploy_log", apr20),
        [a, b],
        {"a": R.different, "b": R.different},
        pred,
    )
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.SUPERSEDE, "R11")
    closed = {"valid_to": apr20, "status": "historical"}
    assert plan.update == {"a": closed, "b": closed}, "both open facts of the pair are closed"
    n = plan.create[0].id
    assert (n, "SUPERSEDES", "a") in plan.edges and (n, "SUPERSEDES", "b") in plan.edges
    assert sorted(plan.propagate_from) == ["a", "b"]


@pytest.mark.case("ENG-R11-BOUNDED-CLAIM-KEEPS-TAIL")
def test_bounded_claim_on_open_fact_splits_and_keeps_open_tail():
    a = fact(0.90, last_confirmed_at=JAN5, valid_from=JAN5, id="a")
    clm = claim("Python 3.11", valid_from=FEB15, valid_to=FEB20, time_basis=TimeBasis.stated)
    plan = run(clm, 0.80, episode("email", APR2), [a], {"a": R.different})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.BACKFILL, "R12")
    n, tail = plan.create
    assert (n.valid_from, n.valid_to, n.status) == (FEB15, FEB20, FactStatus.historical)
    assert (tail.valid_from, tail.valid_to, tail.status) == (FEB20, None, FactStatus.current)
    assert plan.update == {"a": {"valid_to": FEB15, "status": "historical"}}
    assert (tail.id, "SPLIT_FROM", "a") in plan.edges
    assert plan.rebuild_chain is True and plan.propagate_from == []


@pytest.mark.case("ENG-R6-GAP-FLOAT-BOUNDARY")
def test_gap_of_exactly_point_three_rejects_despite_float_error():
    e = fact(0.85, last_confirmed_at=MAR2, valid_from=MAR2)
    assert 0.85 - 0.55 < 0.30, "premise: the float difference is just under 0.30"
    plan = run(claim("Python 3.10"), 0.55, episode("intern_slack", MAR2), [e], {"f1": R.different})
    assert plan.decision.type == DecisionType.REJECT and plan.decision.rule_id == "R6"


@pytest.mark.case("ENG-MISSING-REL-DISPUTES")
def test_missing_relation_disputes_instead_of_raising():
    e = fact(0.90, last_confirmed_at=MAR2, valid_from=MAR2)
    plan = run(claim("Python 3.10"), 0.90, episode("ops_chat", MAR10), [e], {})
    assert (plan.decision.type, plan.decision.rule_id) == (DecisionType.DISPUTE, "R7")
