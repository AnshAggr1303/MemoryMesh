"""Task 4.3: the question file is well-formed and agrees with the golden facts."""

import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import evalpath  # noqa: F401
import pytest
import yaml
from eval_helpers import CATEGORIES, NOW, seed_questions
from evalpath import REPO_ROOT

QUESTIONS = seed_questions()
KEY = re.compile(r"^[a-z0-9-]+/[a-z_]+/[a-z]+$")  # entity/predicate/context


def _day(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def _valid_values(key: str, at: datetime) -> set[str]:
    """Values of non-rejected, non-refined golden facts valid at `at` (windows are [from, to))."""
    entity_predicate, context = key.rsplit("/", 1)
    facts = yaml.safe_load((REPO_ROOT / "seed" / "expected.yaml").read_text())["final_facts"]
    out = set()
    for f in facts:
        if f["key"] != entity_predicate or f["context"] != context:
            continue
        if f["status"] in ("rejected", "refined"):
            continue
        start = _day(f["valid_from"])
        end = _day(f["valid_to"]) if f["valid_to"] else None
        if start <= at and (end is None or at < end):
            out.add(str(f["value"]))
    return out


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_ids_are_unique_and_run_q1_to_q16_in_order() -> None:
    assert [q["id"] for q in QUESTIONS] == [f"q{i}" for i in range(1, 17)]


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_every_question_has_the_required_fields() -> None:
    for q in QUESTIONS:
        for field in ("id", "type", "category", "question", "expected_value", "key"):
            assert field in q, f"{q['id']} lacks {field}"
        assert q["type"] in ("current", "as_of"), q["id"]
        assert q["type"] == ("as_of" if "as_of" in q else "current"), f"{q['id']}: type vs as_of"


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_categories_are_valid_and_all_five_are_present_with_the_planned_counts() -> None:
    counts = Counter(q["category"] for q in QUESTIONS)
    assert set(counts) == set(CATEGORIES), "a category is missing or misspelled"
    assert dict(counts) == {"current": 2, "as-of": 5, "context": 3, "conflict": 3, "dependency": 3}


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_keys_are_entity_predicate_context() -> None:
    for q in QUESTIONS:
        assert KEY.match(q["key"]), f"{q['id']}: key {q['key']!r} is not entity/predicate/context"


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_expected_values_are_strings_or_null_and_dates_are_iso_days() -> None:
    for q in QUESTIONS:
        assert q["expected_value"] is None or isinstance(q["expected_value"], str), (
            f"{q['id']}: unquoted YAML turns 3.10 into the float 3.1"
        )
        if "as_of" in q:
            assert isinstance(q["as_of"], str) and _day(q["as_of"]), q["id"]


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_only_the_dependency_question_q6_requires_a_caveat() -> None:
    assert {q["id"]: q["expected_caveat"] for q in QUESTIONS if "expected_caveat" in q} == {
        "q6": "needs_review"
    }


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_first_six_questions_keep_their_original_text_and_values() -> None:
    first = {q["id"]: q for q in QUESTIONS[:6]}
    assert first["q1"]["question"] == "What Python version does payments-api run in prod?"
    assert first["q3"]["question"] == "What Python did payments-api prod run on 17 Feb 2026?"
    assert first["q6"]["question"] == "Is foo still verified on payments-api prod?"
    assert [first[f"q{i}"]["expected_value"] for i in range(1, 7)] == [
        "3.12.4", "3.13", "3.11", "3.10", "16", "foo",
    ]  # fmt: skip


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_expected_values_match_the_golden_facts_valid_at_the_asked_time() -> None:
    for q in QUESTIONS:
        at = _day(q["as_of"]) if "as_of" in q else NOW
        valid = _valid_values(q["key"], at)
        want = {q["expected_value"]} if q["expected_value"] is not None else set()
        assert valid == want, (
            f"{q['id']} ({q['question']}): golden facts valid at {at:%Y-%m-%d} are {valid}"
        )


@pytest.mark.case("EVAL-QUESTIONS-VALID")
def test_the_planned_new_questions_are_present() -> None:
    by_id: dict[str, Any] = {q["id"]: q for q in QUESTIONS}
    assert by_id["q8"]["question"] == "What Python did payments-api prod run on 10 Mar 2026?"
    assert by_id["q13"]["as_of"] == "2026-02-20", "the split copy's first day"
    assert by_id["q16"]["expected_value"] is None, "nothing was recorded yet on 10 Jan"
    assert by_id["q14"]["category"] == "context" and "as_of" not in by_id["q14"]
