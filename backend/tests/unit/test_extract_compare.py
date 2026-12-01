"""Comparing extracted claims with hand-checked ones (spec 3.2 done-when). Pure."""

from typing import Any

import pytest

from app.models import DependencyRef, Precision, TimeBasis
from app.registry import load_registry
from app.write.extract_compare import diff, signature
from factories import claim, utc

REG = load_registry()


def c(**kw: Any) -> Any:
    base = {
        "valid_from": utc(2026, 1, 5),
        "time_basis": TimeBasis.stated,
        "precision": Precision.day,
    }
    return claim(**{**base, **kw})


@pytest.mark.case("EXT-COMPARE-IGNORES-CONFIDENCE-AND-ORDER")
def test_confidence_and_evidence_are_not_part_of_the_signature() -> None:
    a = c(extraction_confidence=0.4, evidence="pretty sure")
    b = c(extraction_confidence=1.0, evidence="something else")
    assert signature(a) == signature(b), "seed records 1.0 for the hedged E6 on purpose"


@pytest.mark.case("EXT-COMPARE-IGNORES-CONFIDENCE-AND-ORDER")
def test_signature_normalises_subject_and_value() -> None:
    assert signature(c(subject="Payments-API", object="Python 3.12")) == signature(
        c(subject="payments-api", object="3.12")
    )


@pytest.mark.case("EXT-COMPARE-IGNORES-CONFIDENCE-AND-ORDER")
def test_diff_is_empty_regardless_of_order_and_confidence() -> None:
    x, y = c(object="3.10"), c(object="3.12", context="staging")
    got = [y.model_copy(update={"extraction_confidence": 0.5}), x]
    assert diff(got, [x, y], REG) == []


@pytest.mark.case("EXT-COMPARE-IGNORES-CONFIDENCE-AND-ORDER")
def test_diff_ignores_dependency_order() -> None:
    d1 = DependencyRef(entity="payments-api", predicate="runs_python", value="3.10")
    d2 = DependencyRef(entity="payments-api", predicate="runs_postgres", value=None)
    assert diff([c(depends_on=[d1, d2])], [c(depends_on=[d2, d1])], REG) == []


@pytest.mark.case("EXT-COMPARE-FLAGS-DIFFERENCES")
def test_diff_reports_a_missing_claim() -> None:
    lines = diff([], [c()], REG)
    assert len(lines) == 1 and lines[0].startswith("missing:")


@pytest.mark.case("EXT-COMPARE-FLAGS-DIFFERENCES")
def test_diff_reports_an_unexpected_claim() -> None:
    lines = diff([c()], [], REG)
    assert len(lines) == 1 and lines[0].startswith("unexpected:")


@pytest.mark.case("EXT-COMPARE-FLAGS-DIFFERENCES")
@pytest.mark.parametrize(
    "change",
    [
        {"object": "3.11"},
        {"context": "staging"},
        {"predicate": "runs_postgres"},
        {"valid_from": utc(2026, 1, 6)},
        {"valid_to": utc(2026, 2, 1)},
        {"time_basis": TimeBasis.relative},
        {"precision": Precision.month},
        {
            "depends_on": [
                DependencyRef(entity="payments-api", predicate="runs_python", value="3.10")
            ]
        },
    ],
)
def test_a_changed_field_makes_the_claims_differ(change: dict[str, Any]) -> None:
    lines = diff([c(**change)], [c()], REG)
    assert any(x.startswith("missing:") for x in lines) and any(
        x.startswith("unexpected:") for x in lines
    ), f"field {list(change)} must be part of the comparison"


@pytest.mark.case("EXT-COMPARE-FLAGS-DIFFERENCES")
def test_diff_counts_duplicates() -> None:
    assert diff([c(), c()], [c()], REG) != [], "an extra identical claim is a difference"
