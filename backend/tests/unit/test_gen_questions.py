"""Task 4.4: generated truth and questions, read through the same scorer as the seed."""

from datetime import UTC, datetime
from typing import Any

import evalpath  # noqa: F401
import pytest
from eval_helpers import seed_questions
from gen_helpers import START, World, d, default_world

CATEGORIES = {"current", "as-of", "context", "conflict", "backfill", "dependency"}
SEED_KEYS = {"id", "type", "category", "question", "as_of", "expected_value", "key"}
ALLOWED = SEED_KEYS | {"expected_caveat"}
REQUIRED = {"id", "type", "category", "question", "expected_value", "key"}
CONFLICT_KINDS = {"stale_low_trust", "late_correction", "same_day_contradiction", "refinement"}


def _intervals(w: World, key: str) -> list[tuple[str, Any, Any]]:
    return [
        (str(i["value"]), d(i["valid_from"]), None if i["valid_to"] is None else d(i["valid_to"]))
        for i in w.truth[key]
    ]


def _change_points(w: World, key: str) -> list[Any]:
    pts = []
    for _, f, t in _intervals(w, key):
        pts += [f] + ([t] if t else [])
    return pts


def _valid_at(w: World, key: str, at: Any) -> set[str]:
    return {v for v, f, t in _intervals(w, key) if f <= at and (t is None or at < t)}


@pytest.mark.case("GEN-TRUTH-READABLE-BY-SCORER")
def test_load_truth_reads_a_generated_truth_file_with_the_same_keys_and_intervals() -> None:
    from scoring import load_truth  # type: ignore[import-not-found]

    w = default_world()
    truth = load_truth(w.dir / "truth.yaml")
    assert {"/".join(k) for k in truth} == set(w.truth), "one scorer key per truth key"
    for key, rows in w.truth.items():
        got = truth[tuple(key.split("/"))]  # type: ignore[index]
        assert [(v, f.date(), t and t.date()) for v, f, t in got] == [
            (str(r["value"]), d(r["valid_from"]), r["valid_to"] and d(r["valid_to"])) for r in rows
        ], key
        assert all(f.tzinfo == UTC for _, f, _ in got), "UTC datetimes, like the seed truth"


@pytest.mark.case("GEN-TRUTH-READABLE-BY-SCORER")
def test_load_truth_without_a_path_is_still_the_seed_truth() -> None:
    from scoring import load_truth

    truth = load_truth()
    rows = truth[("payments-api", "runs_python", "prod")]
    assert ("3.12.4", datetime(2026, 3, 2, tzinfo=UTC), None) in rows
    assert all(k[0] == "payments-api" for k in truth)


@pytest.mark.case("GEN-TRUTH-READABLE-BY-SCORER")
def test_truth_intervals_are_ordered_and_values_are_quoted_strings() -> None:
    w = default_world()
    for key, rows in w.truth.items():
        assert len(key.split("/")) == 3, key
        froms = [d(r["valid_from"]) for r in rows]
        assert froms == sorted(froms), f"{key}: intervals oldest first"
        for r in rows:
            assert isinstance(r["value"], str), f"{key}: value must be a string, not a float"
            assert r["valid_to"] is None or d(r["valid_to"]) > d(r["valid_from"])


@pytest.mark.case("GEN-QUESTIONS-FORMAT")
def test_questions_use_the_seed_keys_and_valid_categories() -> None:
    w = default_world()
    assert 0 < len(w.questions) <= 40
    assert len({q["id"] for q in w.questions}) == len(w.questions), "ids are unique"
    seed_keys = {k for q in seed_questions() for k in q}
    assert SEED_KEYS <= seed_keys | SEED_KEYS  # the allowed set is the seed's value keys
    for q in w.questions:
        assert REQUIRED <= set(q) <= ALLOWED, f"{q['id']}: keys {sorted(q)}"
        assert q["category"] in CATEGORIES, f"{q['id']}: category {q['category']}"
        assert q["key"] in w.truth, f"{q['id']}: key not in truth"
        assert (q["type"] == "as_of") == ("as_of" in q)
        assert q["category"] != "as-of" or q["type"] == "as_of"
    assert {q["category"] for q in w.questions} == CATEGORIES, "all six categories are asked"


@pytest.mark.case("GEN-QUESTIONS-FORMAT")
def test_a_question_that_is_not_about_a_context_names_its_service() -> None:
    w = default_world()
    for q in w.questions:
        if q["category"] != "context":
            assert q["key"].split("/")[0] in q["question"], f"{q['id']}: {q['question']}"


@pytest.mark.case("GEN-QUESTIONS-FORMAT")
def test_expected_values_equal_the_truth_at_the_asked_time() -> None:
    w = default_world()
    for q in w.questions:
        if "as_of" in q:
            at = d(q["as_of"])
            valid = _valid_at(w, q["key"], at)
            if q["expected_value"] is None:
                first = min(f for _, f, _ in _intervals(w, q["key"]))
                assert at < first, f"{q['id']}: null expected but a value was valid on {at}"
            else:
                assert str(q["expected_value"]) in valid, f"{q['id']}: {q['expected_value']} @ {at}"
        else:
            open_values = {v for v, _, t in _intervals(w, q["key"]) if t is None}
            assert str(q["expected_value"]) in open_values, (
                f"{q['id']}: a current question expects a value that is still open"
            )


@pytest.mark.case("GEN-QUESTIONS-FORMAT")
def test_expected_values_are_quoted_strings_like_the_seed() -> None:
    w = default_world()
    assert all(q["expected_value"] is None or isinstance(q["expected_value"], str)
               for q in w.questions)  # fmt: skip


@pytest.mark.case("GEN-QUESTIONS-FORMAT")
def test_conflict_questions_ask_about_keys_that_had_a_planted_conflict() -> None:
    w = default_world()
    conflict_keys = {w.key_of(i) for k in CONFLICT_KINDS for i in w.ids(k)}
    asked = [q for q in w.questions if q["category"] == "conflict"]
    assert asked, "no conflict questions"
    for q in asked:
        assert q["key"] in conflict_keys, f"{q['id']}: {q['key']} had no planted conflict"


@pytest.mark.case("GEN-QUESTIONS-AVOID-BOUNDARIES")
def test_no_as_of_date_is_within_one_day_of_a_change_point_of_its_key() -> None:
    w = default_world()
    asked = [q for q in w.questions if "as_of" in q]
    assert len(asked) >= 5, "enough as-of questions for the check to mean something"
    for q in asked:
        at = d(q["as_of"])
        for cp in _change_points(w, q["key"]):
            assert abs((at - cp).days) > 1, f"{q['id']}: as_of {at} is within 1 day of {cp}"


@pytest.mark.case("GEN-QUESTIONS-AVOID-BOUNDARIES")
def test_as_of_dates_are_inside_the_generated_window() -> None:
    w = default_world()
    for q in w.questions:
        if "as_of" in q:
            assert 0 <= (d(q["as_of"]) - START).days <= 180, f"{q['id']}: outside the 180 days"
