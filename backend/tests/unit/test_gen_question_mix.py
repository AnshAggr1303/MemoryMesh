"""Task 4.4: the weighted question mix and the backfill questions."""

from collections import Counter
from datetime import timedelta

import evalpath  # noqa: F401
import pytest
from gen_helpers import World, d, default_world, world

TARGETS = {"current": 8, "as-of": 10, "context": 4, "conflict": 8, "backfill": 4, "dependency": 6}


@pytest.mark.case("GEN-QUESTION-MIX")
def test_the_default_world_asks_the_weighted_mix_of_forty_questions() -> None:
    # 20% current, 25% as-of, 10% context, 20% conflict, 10% backfill, 15% dependency.
    got = Counter(q["category"] for q in default_world().questions)
    assert dict(got) == TARGETS, f"mix {dict(got)} is not the weighted mix {TARGETS}"


@pytest.mark.case("GEN-QUESTION-MIX")
def test_current_questions_are_at_most_a_quarter_of_the_default_world() -> None:
    qs = default_world().questions
    n_current = sum(q["category"] == "current" for q in qs)
    assert n_current * 4 <= len(qs), f"{n_current} current of {len(qs)} is over 25%"


@pytest.mark.case("GEN-QUESTION-MIX")
def test_current_questions_are_at_most_a_quarter_of_a_three_service_world() -> None:
    # Ambiguity: "where the pools allow it" is read as: current is capped, never padded.
    w = world(1337, 3, 180, 40)
    n_current = sum(q["category"] == "current" for q in w.questions)
    assert w.questions, "the 3-service world has questions"
    assert n_current * 4 <= len(w.questions), (
        f"{n_current} current of {len(w.questions)} is over 25%"
    )


@pytest.mark.case("GEN-QUESTION-MIX")
@pytest.mark.parametrize("seed", [7, 42])
def test_no_category_is_asked_more_than_its_weight_allows(seed: int) -> None:
    got = Counter(q["category"] for q in world(seed).questions)
    for cat, n in got.items():
        assert n <= TARGETS[cat], f"{cat}: {n} questions, weight allows {TARGETS[cat]}"
    assert len(world(seed).questions) <= 40


def _late_claims(w: World, key: str) -> list[dict]:  # type: ignore[type-arg]
    return [w.claim_of(i) for i in w.ids("late_correction") if w.key_of(i) == key]


@pytest.mark.case("GEN-BACKFILL-QUESTIONS")
def test_a_backfill_question_asks_as_of_two_days_into_a_late_corrections_interval() -> None:
    w = default_world()
    asked = [q for q in w.questions if q["category"] == "backfill"]
    assert asked, "no backfill questions"
    for q in asked:
        assert q["type"] == "as_of" and "as_of" in q
        claims = _late_claims(w, q["key"])
        assert claims, f"{q['id']}: {q['key']} has no late correction"
        at = d(q["as_of"])
        match = [c for c in claims if d(c["valid_from"]) + timedelta(days=2) == at]
        assert match, f"{q['id']}: as_of {at} is not a+2 of any late correction on the key"
        c = match[0]
        assert (d(c["valid_to"]) - at).days == 2, "not boundary-adjacent: 2 days from b as well"
        assert q["expected_value"] == c["object"], (
            f"{q['id']}: expects the corrected value, not the surrounding one"
        )


@pytest.mark.case("GEN-BACKFILL-QUESTIONS")
def test_a_backfill_expected_value_differs_from_the_value_around_it_and_matches_truth() -> None:
    w = default_world()
    assert [q for q in w.questions if q["category"] == "backfill"], "no backfill questions"
    for q in (q for q in w.questions if q["category"] == "backfill"):
        at = d(q["as_of"])
        rows = w.truth[q["key"]]
        inside = [r for r in rows if d(r["valid_from"]) <= at
                  and (r["valid_to"] is None or at < d(r["valid_to"]))]  # fmt: skip
        assert [str(r["value"]) for r in inside] == [q["expected_value"]]
        i = rows.index(inside[0])
        assert str(rows[i - 1]["value"]) != q["expected_value"], "the correction changes the value"
        assert q["question"].count(q["key"].split("/")[0]) >= 1


@pytest.mark.case("GEN-DEPENDENCY-QUESTIONS-DISTINCT-SERVICES")
@pytest.mark.parametrize("seed", [1337, 7, 42])
def test_current_dependency_questions_never_repeat_a_service(seed: int) -> None:
    for services in (4, 6):
        w = world(seed, services, 180, 40)
        keys = [
            q["key"]
            for q in w.questions
            if q["category"] == "dependency" and q["type"] == "current"
        ]
        assert len(keys) == len(set(keys)), f"{seed}/{services}: repeated service in {keys}"
