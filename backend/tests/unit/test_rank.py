"""Task 4.1: fusion and ranking are pure (spec 2F). No DB, no LLM."""

import pytest

from app.models import FactStatus, TimeBasis
from app.read.rank import drop_shadowed_globals, fuse, rank
from factories import candidate, predicate, utc

AT = utc(2026, 3, 2)  # equals fact()'s last_confirmed_at, so no decay unless a test wants it
PREDS = {"runs_python": predicate()}


def _scores(cands: list, r: dict[str, float], at=AT) -> dict[str, float]:
    return {s.fact.id: s.score for s in rank(cands, r, at, PREDS)}


# ---------- fuse ----------


@pytest.mark.case("READ-RRF-NORMALISED")
def test_fused_top_score_is_exactly_one() -> None:
    lists = {"vec": ["a", "b", "c"], "text": ["b", "a"], "entity": ["c", "b"]}
    assert max(fuse(lists).values()) == 1.0, "RRF is normalised by the max: the top r is 1.0"


@pytest.mark.case("READ-RRF-NORMALISED")
def test_fused_scores_are_all_in_zero_exclusive_one_inclusive() -> None:
    lists = {"vec": ["a", "b", "c"], "text": ["b", "a"], "entity": ["c", "b"]}
    r = fuse(lists)
    assert set(r) == {"a", "b", "c"}
    assert all(0.0 < v <= 1.0 for v in r.values()), "every fused r must be in (0, 1]"


@pytest.mark.case("READ-RRF-NORMALISED")
def test_fact_ranked_high_in_every_list_beats_one_found_by_a_single_list() -> None:
    r = fuse({"vec": ["both", "solo"], "text": ["both"], "entity": ["both"]})
    assert r["both"] == 1.0 and r["solo"] < r["both"], "agreement between lists must add up"


@pytest.mark.case("READ-RRF-SINGLE-LIST-AND-EMPTY")
@pytest.mark.parametrize("lists", [{}, {"vec": []}, {"vec": [], "text": [], "entity": []}])
def test_no_lists_or_only_empty_lists_fuse_to_nothing(lists: dict[str, list[str]]) -> None:
    assert fuse(lists) == {}, "nothing retrieved must give an empty r, not a division by zero"


@pytest.mark.case("READ-RRF-SINGLE-LIST-AND-EMPTY")
def test_single_list_keeps_its_order_and_tops_out_at_one() -> None:
    r = fuse({"text": ["a", "b", "c"]})
    assert r["a"] == 1.0
    assert 0.0 < r["c"] < r["b"] < r["a"], "a lone list must keep its best-first order"


@pytest.mark.case("READ-RRF-SINGLE-LIST-AND-EMPTY")
def test_single_item_single_list_is_one() -> None:
    assert fuse({"vec": ["only"]}) == {"only": 1.0}


# ---------- rank ----------


@pytest.mark.case("READ-DISPUTED-PENALTY")
def test_disputed_fact_scores_ninety_percent_of_an_equal_current_fact() -> None:
    cands = [
        candidate("ok", confidence=0.8),
        candidate("dis", confidence=0.8, status=FactStatus.disputed),
    ]
    s = _scores(cands, {"ok": 1.0, "dis": 1.0})
    assert s["dis"] == pytest.approx(0.9 * s["ok"], abs=1e-9), "disputed facts are x0.9"


@pytest.mark.case("READ-DISPUTED-PENALTY")
def test_disputed_fact_is_flagged_disputed() -> None:
    out = rank([candidate("dis", status=FactStatus.disputed)], {"dis": 1.0}, AT, PREDS)
    assert "disputed" in out[0].flags


@pytest.mark.case("READ-EXPANSION-RANKS-BELOW")
def test_fact_missing_from_r_gets_r_of_0_3() -> None:
    # closed interval: no decay, so c_eff = 0.8 and score = 0.3 * (0.5 + 0.5 * 0.8)
    s = _scores([candidate("exp", confidence=0.8, valid_to=utc(2026, 4, 1))], {})
    assert s["exp"] == pytest.approx(0.3 * 0.9, abs=1e-9), "expansion-only facts use r = 0.3"


@pytest.mark.case("READ-EXPANSION-RANKS-BELOW")
def test_expansion_fact_ranks_below_every_direct_hit_even_when_more_confident() -> None:
    cands = [
        candidate("d1", confidence=0.3),
        candidate("d2", confidence=0.3),
        candidate("exp", confidence=0.99),
    ]
    out = rank(cands, {"d1": 1.0, "d2": 0.6}, AT, PREDS)
    assert [s.fact.id for s in out][-1] == "exp", "an expansion hit must rank below direct hits"


@pytest.mark.case("READ-EXPANSION-ONLY-NEEDS-NO-DIRECT-ID")
def test_expansion_only_facts_are_kept_even_when_r_is_empty() -> None:
    cands = [candidate("x", confidence=0.8), candidate("y", confidence=0.8)]
    out = rank(cands, {}, AT, PREDS)
    assert sorted(s.fact.id for s in out) == ["x", "y"], "absence from r must not drop a fact"
    assert all(s.score > 0 for s in out)


@pytest.mark.case("READ-RANK-SCORE-FORMULA")
def test_score_is_r_times_half_plus_half_confidence() -> None:
    out = rank([candidate("a", confidence=0.8, valid_to=utc(2026, 4, 1))], {"a": 0.5}, AT, PREDS)
    assert out[0].score == pytest.approx(0.5 * (0.5 + 0.5 * 0.8), abs=1e-9)  # 0.45
    assert out[0].effective_confidence == pytest.approx(0.8, abs=1e-9)


@pytest.mark.case("READ-RANK-SCORE-FORMULA")
def test_score_uses_confidence_decayed_to_the_as_of_date() -> None:
    # open fact, 90-day half-life, confirmed 90 days before `at`: c_eff = 0.8 / 2 = 0.4
    f_conf = utc(2025, 12, 2)  # 90 days before 2026-03-02
    out = rank([candidate("a", confidence=0.8, last_confirmed_at=f_conf)], {"a": 1.0}, AT, PREDS)
    assert out[0].effective_confidence == pytest.approx(0.4, abs=0.005)
    assert out[0].score == pytest.approx(0.5 + 0.5 * 0.4, abs=0.005)


@pytest.mark.case("READ-RANK-SCORE-FORMULA")
def test_results_sort_by_score_descending() -> None:
    cands = [candidate("lo", confidence=0.9), candidate("hi", confidence=0.9)]
    out = rank(cands, {"lo": 0.4, "hi": 0.9}, AT, PREDS)
    assert [s.fact.id for s in out] == ["hi", "lo"]


@pytest.mark.case("READ-RANK-SCORE-FORMULA")
def test_equal_scores_break_ties_by_later_valid_from_then_id() -> None:
    cands = [
        candidate("b", valid_from=utc(2026, 3, 1)),
        candidate("a", valid_from=utc(2026, 3, 1)),
        candidate("z", valid_from=utc(2026, 3, 2)),
    ]
    out = rank(cands, {"a": 1.0, "b": 1.0, "z": 1.0}, AT, PREDS)
    assert [s.fact.id for s in out] == ["z", "a", "b"], "ties: later valid_from, then id"


@pytest.mark.case("READ-RANK-SCORE-FORMULA")
def test_needs_review_and_implicit_time_facts_carry_their_flags() -> None:
    cands = [
        candidate("nr", needs_review=True),
        candidate("imp", time_basis=TimeBasis.implicit),
        candidate("plain"),
    ]
    flags = {
        s.fact.id: s.flags for s in rank(cands, {"nr": 1.0, "imp": 1.0, "plain": 1.0}, AT, PREDS)
    }
    assert flags == {"nr": ["needs_review"], "imp": ["implicit_time"], "plain": []}


@pytest.mark.case("READ-RANK-SCORE-FORMULA")
def test_scored_fact_carries_entity_name_and_sources() -> None:
    from factories import episode

    ep = episode()
    ref = {
        "id": ep.id, "source_name": ep.source_name, "source_type": ep.source_type,
        "trust": ep.trust, "occurred_at": ep.occurred_at, "text": ep.text,
    }  # fmt: skip
    from app.models import EpisodeRef

    out = rank(
        [candidate("a", entity_name="billing", sources=[EpisodeRef(**ref)])], {"a": 1.0}, AT, PREDS
    )
    assert out[0].entity_name == "billing"
    assert [s.id for s in out[0].sources] == [ep.id]


# ---------- drop_shadowed_globals ----------


@pytest.mark.case("READ-GLOBAL-FALLBACK")
def test_global_fact_is_dropped_when_a_prod_fact_has_the_same_key() -> None:
    cands = [candidate("g", context="global"), candidate("p", context="prod")]
    kept = drop_shadowed_globals(cands, "prod")
    assert [c.fact.id for c in kept] == ["p"], "a context-specific fact shadows the global one"


@pytest.mark.case("READ-GLOBAL-FALLBACK")
def test_global_fact_stays_when_no_prod_fact_has_its_key() -> None:
    cands = [
        candidate("g", context="global"),
        candidate("p", context="prod", predicate="runs_postgres"),
        candidate("g2", context="global", entity_id="e2"),
        candidate("p2", context="prod", entity_id="e3"),
    ]
    kept = {c.fact.id for c in drop_shadowed_globals(cands, "prod")}
    assert kept == {"g", "p", "g2", "p2"}, "shadowing needs the same entity_id and predicate"


@pytest.mark.case("READ-GLOBAL-FALLBACK")
def test_without_a_context_nothing_is_dropped() -> None:
    cands = [candidate("g", context="global"), candidate("p", context="prod")]
    assert len(drop_shadowed_globals(cands, None)) == 2


@pytest.mark.case("READ-GLOBAL-FALLBACK")
def test_a_staging_fact_does_not_shadow_a_global_when_asking_for_prod() -> None:
    cands = [candidate("g", context="global"), candidate("s", context="staging")]
    kept = {c.fact.id for c in drop_shadowed_globals(cands, "prod")}
    assert "g" in kept, "only a fact in the requested context shadows the global fact"


@pytest.mark.case("READ-EXPANSION-BELOW-WEAK-DIRECT-HIT")
def test_expansion_r_is_capped_at_the_weakest_direct_hit() -> None:
    cands = [
        candidate("weak", confidence=0.8, valid_to=utc(2026, 4, 1)),
        candidate("exp", confidence=0.8, valid_to=utc(2026, 4, 1)),
    ]
    out = rank(cands, {"top": 1.0, "weak": 0.2}, AT, PREDS)
    assert [s.fact.id for s in out] == ["weak", "exp"], "r(weak)=0.2 < 0.3: expansion stays below"
    assert out[1].score <= out[0].score


@pytest.mark.case("READ-RETRIEVE-K-FILTERED-AFTER")
def test_retrieve_k_leaves_room_for_the_time_filter() -> None:
    from app.config import THRESHOLDS

    assert THRESHOLDS.RETRIEVE_K == 50
