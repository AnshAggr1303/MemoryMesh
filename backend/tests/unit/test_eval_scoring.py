"""Task 4.3: the pure scorer and the per-category totals (spec 3.3)."""

import evalpath  # noqa: F401
import pytest
from eval_helpers import NOW, question
from scoring import (  # type: ignore[import-not-found]
    Outcome,
    QuestionResult,
    SystemRun,
    load_truth,
    score,
    totals,
)

TRUTH = load_truth()  # built from seed/expected.yaml, rejected facts ignored


def _score(q: dict, value: str | None, caveats: list[str] | None = None):  # type: ignore[no-untyped-def]
    return score(q, Outcome(value=value, caveats=caveats or []), TRUTH, now=NOW)


# ---------- EVAL-STALE-RATE-METRIC ----------


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_3_10_for_a_current_question_is_wrong_and_counted_stale() -> None:
    s = _score(question(expected_value="3.12.4"), "3.10")
    assert not s.passed
    assert s.stale, "3.10 was valid in January for this key, so the answer is stale, not just wrong"


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_a_correct_answer_is_not_stale() -> None:
    s = _score(question(expected_value="3.12.4"), "3.12.4")
    assert s.passed and not s.stale


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_a_value_that_was_never_valid_is_wrong_but_not_stale() -> None:
    s = _score(question(expected_value="3.12.4"), "2.7")
    assert not s.passed and not s.stale, "stale means valid at another time, not merely wrong"


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_a_rejected_value_was_never_valid_so_it_is_not_stale() -> None:
    q = question("q9", "conflict", "16", "payments-api/runs_postgres/prod", as_of="2026-03-25")
    s = _score(q, "15")
    assert not s.passed and not s.stale, "the rejected Postgres 15 must be ignored by the truth"


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_an_old_value_for_an_as_of_question_is_stale_at_the_asked_time() -> None:
    q = question("q3", "as-of", "3.11", as_of="2026-02-17")
    s = _score(q, "3.10")
    assert not s.passed and s.stale, "3.10 was valid in January and in late February, not on 17 Feb"


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_a_value_valid_in_another_context_is_not_stale_for_this_key() -> None:
    # 3.13 is staging's value; the key here is prod, so it was never valid for payments-api/prod.
    s = _score(question(expected_value="3.12.4"), "3.13")
    assert not s.passed and not s.stale, "staleness is per key and context"


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_validity_windows_are_half_open_at_the_end() -> None:
    # 3.11 ended on 2026-02-20 (exclusive): asked on that day, answering 3.11 is stale.
    q = question("q13", "as-of", "3.10", as_of="2026-02-20")
    s = _score(q, "3.11")
    assert not s.passed and s.stale


# ---------- EVAL-SCORING-NULL-EXPECTED ----------


@pytest.mark.case("EVAL-SCORING-NULL-EXPECTED")
def test_null_expected_passes_only_when_the_system_answered_null() -> None:
    q = question(
        "q16", "dependency", None, "payments-api/verified_compatible/prod", as_of="2026-01-10"
    )
    assert _score(q, None).passed, "'nothing recorded' must be rewarded"
    assert not _score(q, "foo").passed, "an invented answer to a null question is wrong"


@pytest.mark.case("EVAL-SCORING-NULL-EXPECTED")
def test_null_answer_to_a_question_with_a_value_is_wrong() -> None:
    assert not _score(question(expected_value="3.12.4"), None).passed


@pytest.mark.case("EVAL-SCORING-NULL-EXPECTED")
def test_a_value_that_exists_only_later_is_stale_for_a_null_expected_question() -> None:
    q = question(
        "q16", "dependency", None, "payments-api/verified_compatible/prod", as_of="2026-01-10"
    )
    s = _score(q, "foo")
    assert not s.passed and s.stale, (
        "foo was recorded on 20 Jan: valid at another time, not on 10 Jan"
    )


# ---------- EVAL-TOTALS-EXCLUDE-ERRORED ----------


def _qr(qid: str, category: str, status: str, passed: bool | None) -> QuestionResult:
    """One question whose MemoryMesh run has the given status/pass; baseline is always ok+pass."""
    from scoring import Score

    mm = (
        SystemRun(status="errored", outcome=None, score=None)
        if status == "errored"
        else SystemRun(status="ok", outcome=Outcome("v"), score=Score(bool(passed), False, None))
    )
    bl = SystemRun(status="ok", outcome=Outcome("v"), score=Score(True, False, None))
    return QuestionResult(question=question(qid, category), runs={"memorymesh": mm, "baseline": bl})


@pytest.mark.case("EVAL-TOTALS-EXCLUDE-ERRORED")
def test_errored_questions_leave_the_accuracy_denominator() -> None:
    results = [
        _qr("q1", "current", "ok", True),
        _qr("q11", "current", "ok", False),
        _qr("q12", "current", "errored", None),
    ]
    t = totals(results, "memorymesh")["current"]
    assert (t.passed, t.answered, t.errored, t.total) == (1, 2, 1, 3), (
        "answered = total - errored; an errored question is never a wrong one"
    )


@pytest.mark.case("EVAL-TOTALS-EXCLUDE-ERRORED")
def test_errored_is_counted_per_system() -> None:
    results = [_qr("q1", "current", "errored", None), _qr("q11", "current", "ok", True)]
    assert totals(results, "memorymesh")["current"].errored == 1
    assert totals(results, "baseline")["current"].errored == 0


@pytest.mark.case("EVAL-TOTALS-EXCLUDE-ERRORED")
def test_a_category_with_only_errored_questions_has_zero_answered_not_zero_percent() -> None:
    t = totals([_qr("q1", "context", "errored", None)], "memorymesh")["context"]
    assert (t.passed, t.answered, t.errored, t.total) == (0, 0, 1, 1)


@pytest.mark.case("EVAL-TOTALS-EXCLUDE-ERRORED")
def test_totals_are_grouped_by_category() -> None:
    results = [_qr("q1", "current", "ok", True), _qr("q3", "as-of", "ok", False)]
    got = totals(results, "memorymesh")
    assert (got["current"].passed, got["as-of"].passed) == (1, 0)
