"""Extraction post-validation and LLMExtractor wiring (spec 2E). Offline: no LLM, no network."""

import logging
from datetime import UTC, datetime
from typing import Any

import pytest

from app.config import THRESHOLDS
from app.llm.client import LLMResponseError
from app.llm.prompts import EXTRACT_SYSTEM, extract_schema
from app.models import Claim, Precision, TimeBasis
from app.registry import load_registry
from app.write.extract import LLMExtractor, validate_claims
from factories import episode, utc

REG = load_registry()
TEXT = "payments-api runs Python 3.10 in prod."
LOGGER = "app.write.extract"


def raw(**kw: Any) -> dict[str, Any]:
    """One model-output claim as the JSON dict the LLM returns (string dates or null)."""
    base: dict[str, Any] = {
        "subject": "payments-api",
        "predicate": "runs_python",
        "object": "3.10",
        "context": "prod",
        "valid_from": "2026-01-05",
        "valid_to": None,
        "time_basis": "stated",
        "precision": "day",
        "extraction_confidence": 0.9,
        "depends_on": [],
        "evidence": "runs Python 3.10 in prod",
    }
    return {**base, **kw}


def ep(text: str = TEXT, at: datetime | None = None) -> Any:
    return episode(text=text, occurred_at=at or utc(2026, 1, 5))


@pytest.mark.case("EXT-DROP-UNKNOWN-PREDICATE")
def test_unknown_predicate_is_dropped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    items = [raw(predicate="uses_language", object="python"), raw()]
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        out = validate_claims(items, ep(), REG)
    assert [c.predicate for c in out] == ["runs_python"], "2E step 1: unknown predicate not dropped"
    warned = [r for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING]
    assert any("uses_language" in r.getMessage() for r in warned), "drop must be logged (WARNING)"


@pytest.mark.case("EXT-DROP-HALLUCINATED-EVIDENCE")
def test_evidence_not_in_text_is_dropped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    items = [raw(evidence="runs Python 3.9 in staging")]
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        out = validate_claims(items, ep(), REG)
    assert out == [], "2E step 1: evidence that is not a substring of the text must drop the claim"
    assert any(r.name == LOGGER and r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.case("EXT-DROP-HALLUCINATED-EVIDENCE")
def test_evidence_match_is_exact_so_different_case_is_dropped() -> None:
    out = validate_claims([raw(evidence="RUNS PYTHON 3.10 IN PROD")], ep(), REG)
    assert out == [], "evidence match must be an exact (case-sensitive) substring"


@pytest.mark.case("EXT-DROP-HALLUCINATED-EVIDENCE")
def test_evidence_that_is_a_real_substring_is_kept() -> None:
    assert len(validate_claims([raw()], ep(), REG)) == 1, "a genuine substring must survive"


LAST_MONTH_TEXT = "Last month we moved payments-api prod to Python 3.12."


def last_month(**kw: Any) -> dict[str, Any]:
    base = {
        "object": "3.12",
        "time_basis": "relative",
        "valid_from": "2026-03-15",
        "precision": "day",
        "evidence": "Last month",
    }
    return raw(**{**base, **kw})


@pytest.mark.case("EXT-PYTHON-DATE-WINS")
def test_python_resolution_of_relative_time_beats_the_models_date() -> None:
    e = ep(LAST_MONTH_TEXT, utc(2026, 4, 2))
    (c,) = validate_claims([last_month()], e, REG)
    assert c.valid_from == datetime(2026, 3, 1, tzinfo=UTC), "2E step 2: Python's date must win"
    assert c.precision == Precision.month, "2E step 2: Python's precision must win"
    assert c.time_basis == TimeBasis.relative


@pytest.mark.case("EXT-PYTHON-DATE-WINS")
def test_models_date_is_kept_when_python_cannot_parse_the_relative_evidence() -> None:
    text = "We recently moved payments-api prod to Python 3.12."
    e = ep(text, utc(2026, 4, 2))
    (c,) = validate_claims([last_month(evidence="recently")], e, REG)
    assert c.valid_from == datetime(2026, 3, 15, tzinfo=UTC), (
        "unparseable evidence: keep model date"
    )
    assert c.precision == Precision.day


@pytest.mark.case("EXT-PYTHON-DATE-WINS")
def test_stated_time_basis_is_not_overridden_by_python() -> None:
    # Only relative claims are re-resolved (2E step 2).
    e = ep(LAST_MONTH_TEXT, utc(2026, 4, 2))
    (c,) = validate_claims([last_month(time_basis="stated")], e, REG)
    assert c.valid_from == datetime(2026, 3, 15, tzinfo=UTC)


@pytest.mark.case("EXT-IMPLICIT-FALLBACK")
def test_null_valid_from_falls_back_to_occurred_at_implicit_day() -> None:
    items = [raw(valid_from=None, time_basis="stated", precision="month")]
    (c,) = validate_claims(items, ep(at=utc(2026, 1, 5, 13)), REG)
    assert c.valid_from == datetime(2026, 1, 5, tzinfo=UTC), "2E step 3: occurred_at, midnight UTC"
    assert c.time_basis == TimeBasis.implicit
    assert c.precision == Precision.day


@pytest.mark.case("EXT-IMPLICIT-FALLBACK")
def test_valid_to_is_parsed_to_utc_midnight() -> None:
    (c,) = validate_claims([raw(valid_to="2026-02-01")], ep(), REG)
    assert c.valid_to == datetime(2026, 2, 1, tzinfo=UTC)


@pytest.mark.case("EXT-CONF-CLAMP")
@pytest.mark.parametrize(
    ("given", "expected"), [(0.2, 0.5), (1.0, 1.0), (0.8, 0.8), (0.5, 0.5), (0.0, 0.5)]
)
def test_extraction_confidence_is_clamped_to_the_configured_range(
    given: float, expected: float
) -> None:
    (c,) = validate_claims([raw(extraction_confidence=given)], ep(), REG)
    assert c.extraction_confidence == pytest.approx(expected, abs=0.005), "2E step 4: clamp"
    assert THRESHOLDS.EXTRACT_CONF_MIN == 0.50
    assert THRESHOLDS.EXTRACT_CONF_MAX == 1.00


@pytest.mark.case("EXT-DEDUPE-IN-EPISODE")
def test_identical_claim_twice_in_one_episode_becomes_one() -> None:
    assert len(validate_claims([raw(), raw()], ep(), REG)) == 1, "2E step 5: duplicate kept"


@pytest.mark.case("EXT-DEDUPE-IN-EPISODE")
def test_dedupe_ignores_subject_case_and_value_spelling() -> None:
    text = "payments-api runs Python 3.12 in prod, Payments-API runs 3.12 in prod."
    a = raw(object="Python 3.12", evidence="payments-api runs Python 3.12 in prod")
    b = raw(subject="Payments-API", object="3.12", evidence="Payments-API runs 3.12 in prod")
    out = validate_claims([a, b], ep(text), REG)
    assert len(out) == 1, "dedupe key is normalised subject + normalised value"
    assert out[0].object == "Python 3.12", "the first claim is the one kept"


@pytest.mark.case("EXT-DEDUPE-IN-EPISODE")
def test_claims_that_differ_in_context_or_value_are_not_deduped() -> None:
    text = "payments-api runs Python 3.10 in prod and 3.12 in staging."
    items = [
        raw(evidence="runs Python 3.10 in prod"),
        raw(object="3.12", context="staging", evidence="3.12 in staging"),
        raw(object="3.12", context="prod", evidence="3.12 in staging"),
    ]
    assert len(validate_claims(items, ep(text), REG)) == 3


@pytest.mark.case("EXT-DROP-UNPARSEABLE-CLAIM")
def test_bad_date_string_drops_the_claim_without_raising() -> None:
    out = validate_claims([raw(valid_from="last tuesday"), raw()], ep(), REG)
    assert len(out) == 1, "an unparseable date must drop that claim only, never raise"


@pytest.mark.case("EXT-DROP-UNPARSEABLE-CLAIM")
@pytest.mark.parametrize("missing", ["subject", "object", "extraction_confidence", "evidence"])
def test_missing_required_field_drops_the_claim_without_raising(missing: str) -> None:
    item = raw()
    del item[missing]
    assert validate_claims([item], ep(), REG) == []


@pytest.mark.case("EXT-DROP-UNPARSEABLE-CLAIM")
@pytest.mark.parametrize(("field", "bad"), [("precision", "decade"), ("time_basis", "someday")])
def test_unknown_enum_value_drops_the_claim_without_raising(field: str, bad: str) -> None:
    assert validate_claims([raw(**{field: bad})], ep(), REG) == []


@pytest.mark.case("EXT-DROP-UNPARSEABLE-CLAIM")
def test_unparseable_drop_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        validate_claims([raw(valid_from="last tuesday")], ep(), REG)
    assert any(r.name == LOGGER and r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.case("EXT-DROP-UNPARSEABLE-CLAIM")
def test_depends_on_dicts_become_dependency_refs() -> None:
    dep = {"entity": "payments-api", "predicate": "runs_python", "value": "3.10"}
    (c,) = validate_claims(
        [raw(depends_on=[dep, {"entity": "x", "predicate": "owner_team"}])], ep(), REG
    )
    assert [(d.entity, d.predicate, d.value) for d in c.depends_on] == [
        ("payments-api", "runs_python", "3.10"),
        ("x", "owner_team", None),
    ]


@pytest.mark.case("EXT-ORDER-OF-RULES")
def test_unknown_predicate_is_dropped_even_with_valid_evidence_and_time() -> None:
    out = validate_claims([raw(predicate="uses_language")], ep(), REG)
    assert out == [], "step 1 comes first: valid evidence must not rescue an unknown predicate"


@pytest.mark.case("EXT-ORDER-OF-RULES")
def test_dropped_claim_does_not_suppress_a_later_duplicate() -> None:
    bad_first = raw(evidence="not in the text")  # same key as the good one, but dropped in step 1
    out = validate_claims([bad_first, raw()], ep(), REG)
    assert len(out) == 1, "dedupe (step 5) must only see claims that survived step 1"
    assert out[0].evidence == "runs Python 3.10 in prod"


@pytest.mark.case("EXT-ORDER-OF-RULES")
def test_dedupe_sees_python_resolved_dates_not_a_second_pass() -> None:
    # Two relative claims with different model dates collapse to one after step 2 + step 5.
    e = ep(LAST_MONTH_TEXT, utc(2026, 4, 2))
    out = validate_claims(
        [last_month(valid_from="2026-03-15"), last_month(valid_from="2026-03-20")], e, REG
    )
    assert len(out) == 1
    assert all(isinstance(c, Claim) for c in out)


class FakeClient:
    """Duck-typed LLMClient: records generate_json arguments and returns a scripted answer."""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((system, user, schema))
        return self.answer


@pytest.mark.case("EXT-LLM-EXTRACTOR-USES-CLIENT")
async def test_extractor_passes_system_user_and_schema_to_the_client() -> None:
    client = FakeClient({"claims": [raw()]})
    e = episode(text=TEXT, source_name="payments-runbook", occurred_at=utc(2026, 1, 5))
    out = await LLMExtractor(client, REG).extract_claims(e, ["payments-api", "billing-core"])
    assert len(out) == 1 and out[0].predicate == "runs_python"
    ((system, user, schema),) = client.calls
    assert system == EXTRACT_SYSTEM
    assert TEXT in user and "payments-runbook" in user, "user prompt must carry text and source"
    assert "payments-api" in user and "billing-core" in user, "known entities must be in the prompt"
    for p in REG.predicates.values():
        assert f"- {p.name} ({p.cardinality}, {p.value_type}): {p.description}" in user
    assert schema == extract_schema(REG)
    enum = schema["properties"]["claims"]["items"]["properties"]["predicate"]["enum"]
    assert enum == list(REG.predicates)


@pytest.mark.case("EXT-LLM-EXTRACTOR-USES-CLIENT")
async def test_extractor_validates_what_the_client_returns() -> None:
    client = FakeClient(
        {"claims": [raw(predicate="uses_language"), raw(extraction_confidence=0.1)]}
    )
    out = await LLMExtractor(client, REG).extract_claims(ep(), [])
    assert [c.extraction_confidence for c in out] == [0.5], (
        "client output must go through 2E checks"
    )


@pytest.mark.case("EXT-LLM-EXTRACTOR-USES-CLIENT")
@pytest.mark.parametrize("answer", [{}, {"other": []}, {"claims": "none"}, {"claims": None}])
async def test_missing_or_non_list_claims_raises_llm_response_error(answer: dict[str, Any]) -> None:
    with pytest.raises(LLMResponseError):
        await LLMExtractor(FakeClient(answer), REG).extract_claims(ep(), [])


@pytest.mark.case("EXT-LLM-EXTRACTOR-USES-CLIENT")
async def test_empty_claims_list_is_a_valid_answer() -> None:
    assert await LLMExtractor(FakeClient({"claims": []}), REG).extract_claims(ep(), []) == []


@pytest.mark.case("EXT-DROP-EMPTY-EVIDENCE")
@pytest.mark.parametrize("evidence", ["", "   "])
def test_empty_or_blank_evidence_is_dropped(
    evidence: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        out = validate_claims([raw(evidence=evidence), raw()], ep(), REG)
    assert len(out) == 1 and out[0].evidence == "runs Python 3.10 in prod"
    assert any(r.name == LOGGER for r in caplog.records), "the drop is logged"


@pytest.mark.case("EXT-DROP-UNKNOWN-CONTEXT")
def test_context_outside_the_registry_is_dropped(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        out = validate_claims([raw(context="bogus"), raw(context="staging")], ep(), REG)
    assert [c.context for c in out] == ["staging"], "only registry contexts reach the graph"
    assert any("bogus" in r.getMessage() or "context" in r.getMessage() for r in caplog.records)


@pytest.mark.case("EXT-DROP-INVALID-VALUES")
@pytest.mark.parametrize("obj", ["", "   "])
def test_blank_object_is_dropped(obj: str) -> None:
    assert validate_claims([raw(object=obj)], ep(), REG) == []


@pytest.mark.case("EXT-DROP-INVALID-VALUES")
@pytest.mark.parametrize(
    ("valid_from", "valid_to", "kept"),
    [
        ("2026-03-05", "2026-03-01", False),  # inverted
        ("2026-03-05", "2026-03-05", False),  # empty: valid_to is exclusive
        ("2026-03-05", "2026-03-06", True),
        ("2026-03-05", None, True),
    ],
)
def test_interval_must_not_be_empty_or_inverted(valid_from, valid_to, kept) -> None:
    out = validate_claims([raw(valid_from=valid_from, valid_to=valid_to)], ep(), REG)
    assert (len(out) == 1) is kept


@pytest.mark.case("EXT-DROP-INVALID-VALUES")
def test_python_relative_date_can_make_the_models_valid_to_invalid() -> None:
    text = "Last month payments-api prod ran Python 3.11."
    item = raw(
        evidence="Last month", time_basis="relative", valid_from="2026-03-15", valid_to="2026-02-20"
    )
    # Python replaces valid_from with 2026-03-01; the model's valid_to (Feb 20) now precedes it.
    assert validate_claims([item], ep(text, utc(2026, 4, 2)), REG) == []


@pytest.mark.case("EXT-DEDUPE-MERGES-DEPENDENCIES")
def test_duplicate_claim_keeps_the_dependency_the_other_copy_named() -> None:
    dep = {"entity": "payments-api", "predicate": "runs_python", "value": "3.10"}
    for items in ([raw(), raw(depends_on=[dep])], [raw(depends_on=[dep]), raw(depends_on=[dep])]):
        out = validate_claims(items, ep(), REG)
        assert len(out) == 1
        assert [(d.entity, d.predicate, d.value) for d in out[0].depends_on] == [
            ("payments-api", "runs_python", "3.10")
        ], "kept once, whichever copy named it"
