"""Task 4.3: eval/results.md rendered from a small hand-made result (pure, no run)."""

import re

import evalpath  # noqa: F401
import pytest
from eval_helpers import BAD, CATEGORIES, OK, WARN, eval_config, question
from results import render_results  # type: ignore[import-not-found]
from scoring import EvalResult, Outcome, QuestionResult, Score, SystemRun  # type: ignore[import-not-found]

HEADER = "| # | Category | Question | Expected | MemoryMesh | Baseline | MemoryMesh pass | Baseline pass |"  # noqa: E501


def _ok(
    value: str | None, passed: bool, stale: bool = False, caveat_ok: bool | None = None
) -> SystemRun:
    return SystemRun(status="ok", outcome=Outcome(value), score=Score(passed, stale, caveat_ok))


ERRORED = SystemRun(status="errored", outcome=None, score=None)


def _result() -> EvalResult:
    """One question per category. MemoryMesh: 4 right, 1 errored. Baseline: 3 right, 2 wrong
    (one of them stale). Caveat question: MemoryMesh has the caveat, the baseline does not."""
    rows = [
        ("q1", "current", "3.12.4", "What Python does prod run?", _ok("3.12.4", True), _ok("3.10", False, stale=True)),  # noqa: E501
        ("q3", "as-of", "3.11", "What Python on 17 Feb?", _ok("3.11", True), _ok("3.11", True)),
        ("q2", "context", "3.13", "What Python in staging?", ERRORED, _ok("3.13", True)),
        ("q5", "conflict", "16", "What Postgres in prod?", _ok("16", True), _ok("15", False)),
        ("q16", "dependency", None, "What is verified on 10 Jan?", _ok(None, True, caveat_ok=True), _ok(None, True, caveat_ok=False)),  # noqa: E501
    ]  # fmt: skip
    results = [
        QuestionResult(
            question=question(qid, cat, exp, text=text),
            runs={"memorymesh": mm, "baseline": bl},
        )
        for qid, cat, exp, text, mm, bl in rows
    ]
    return EvalResult(config=eval_config(), ingest="seed", results=results)


def _lines() -> list[str]:
    return render_results(_result()).splitlines()


def _row(qid: str) -> str:
    return next(line for line in _lines() if line.startswith(f"| {qid} |"))


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_table_has_the_exact_columns() -> None:
    assert HEADER in _lines()
    sep = _lines()[_lines().index(HEADER) + 1]
    assert re.fullmatch(r"\|(\s*:?-+:?\s*\|){8}", sep), (
        "a Markdown separator row follows the header"
    )


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_each_question_is_a_row_with_values_and_pass_marks() -> None:
    assert _row("q1") == (
        f"| q1 | current | What Python does prod run? | 3.12.4 | 3.12.4 | 3.10 | {OK} | {BAD} |"
    )


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_a_null_value_is_shown_as_null() -> None:
    assert _row("q16") == (
        f"| q16 | dependency | What is verified on 10 Jan? | null | null | null | {OK} | {OK} |"
    )


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_an_errored_question_shows_errored_and_a_warning_never_a_cross() -> None:
    row = _row("q2")
    assert (
        row == f"| q2 | context | What Python in staging? | 3.13 | ERRORED | 3.13 | {WARN} | {OK} |"
    )
    assert BAD not in row, "an errored question must not look wrong"


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_there_is_a_totals_line_per_category_with_passed_over_answered_and_errored() -> None:
    lines = _lines()
    want = {
        "current": "**current**: MemoryMesh 1/1 · baseline 0/1 · errored 0/0",
        "as-of": "**as-of**: MemoryMesh 1/1 · baseline 1/1 · errored 0/0",
        "context": "**context**: MemoryMesh 0/0 · baseline 1/1 · errored 1/0",
        "conflict": "**conflict**: MemoryMesh 1/1 · baseline 0/1 · errored 0/0",
        "dependency": "**dependency**: MemoryMesh 1/1 · baseline 1/1 · errored 0/0",
    }
    assert set(want) == set(CATEGORIES)
    for cat, line in want.items():
        assert line in lines, f"missing or wrong totals line for {cat}"


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_the_totals_line_shows_the_errored_count_and_leaves_it_out_of_the_denominator() -> None:
    assert "**context**: MemoryMesh 0/0 · baseline 1/1 · errored 1/0" in _lines()
    assert "**overall**: MemoryMesh 4/4 · baseline 3/5 · errored 1/0" in _lines()


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_there_is_an_overall_line() -> None:
    assert "**overall**: MemoryMesh 4/4 · baseline 3/5 · errored 1/0" in _lines()


@pytest.mark.case("EVAL-STALE-RATE-METRIC")
def test_the_stale_answer_rate_is_reported_per_system() -> None:
    # Share of the answered (non-errored) questions: baseline gave 1 stale answer of its 5.
    assert "**stale-answer rate**: MemoryMesh 0/4 · baseline 1/5" in _lines()


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_caveat_recall_is_reported_per_system() -> None:
    assert "**caveat recall**: MemoryMesh 1/1 · baseline 0/1" in _lines()


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_header_names_models_top_k_ingest_mode_and_question_count() -> None:
    text = render_results(_result())
    head = text.split(HEADER)[0]
    cfg = eval_config()
    assert cfg.llm_model in head and cfg.embed_model in head, "which models produced the numbers"
    assert re.search(r"top_k\D{0,5}8\b", head), "the retrieval depth both systems shared"
    assert re.search(r"ingest\D{0,5}seed", head), "how the MemoryMesh graph was built"
    assert re.search(r"\b5 questions\b", head)


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_the_exact_reproduce_command_closes_the_file() -> None:
    text = render_results(_result())
    assert "python eval/harness.py --set seed --ingest seed" in text
    assert text.rstrip().splitlines()[-1].lstrip("`$ ").startswith("python eval/harness.py")


@pytest.mark.case("EVAL-RESULTS-FILE")
def test_render_is_deterministic_and_has_no_timestamp() -> None:
    a, b = render_results(_result()), render_results(_result())
    assert a == b
    assert not re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", a), (
        "a timestamp would break byte-identical reruns"
    )
