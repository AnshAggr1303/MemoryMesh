"""Task 7.7 (spec 3.2): an unqualified claim defaults to DEFAULT_CONTEXT ('prod'). Pure."""

from typing import Any

import pytest

from app import config
from app.llm.prompts import build_extract_user
from app.models import Claim
from app.registry import load_registry
from app.write.extract import validate_claims
from factories import episode, utc

REG = load_registry()
TEXT = "payments-api runs Python 3.10 in prod."


def raw(**kw: Any) -> dict[str, Any]:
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


@pytest.mark.case("CTX-UNQUALIFIED-DEFAULTS-PROD")
def test_default_context_constant_is_prod() -> None:
    assert getattr(config, "DEFAULT_CONTEXT", None) == "prod", (
        "config.DEFAULT_CONTEXT must exist and be 'prod' (no magic string)"
    )


@pytest.mark.case("CTX-UNQUALIFIED-DEFAULTS-PROD")
def test_claim_without_a_context_defaults_to_default_context_not_global() -> None:
    c = Claim(
        subject="payments-api",
        predicate="runs_python",
        object="3.13",
        extraction_confidence=0.9,
        evidence="moved to Python 3.13",
    )
    assert c.context != "global", "an unqualified claim must not land in 'global'"
    assert c.context == getattr(config, "DEFAULT_CONTEXT", "prod")


@pytest.mark.case("CTX-UNQUALIFIED-DEFAULTS-PROD")
def test_extraction_prompt_tells_the_model_to_default_to_default_context() -> None:
    e = episode(text=TEXT, occurred_at=utc(2026, 1, 5))
    u = build_extract_user(e, ["payments-api"], REG)
    assert f'Use "{getattr(config, "DEFAULT_CONTEXT", "prod")}" unless the message names' in u
    assert 'Use "global"' not in u, "the prompt must no longer default to 'global'"


@pytest.mark.case("CTX-UNQUALIFIED-DEFAULTS-PROD")
def test_named_staging_context_is_kept_as_written_by_validation() -> None:
    out = validate_claims(
        [raw(context="staging")], episode(text=TEXT, occurred_at=utc(2026, 1, 5)), REG
    )
    assert [c.context for c in out] == ["staging"], "an explicit environment must not be rewritten"


@pytest.mark.case("CTX-UNQUALIFIED-DEFAULTS-PROD")
def test_global_stays_a_registry_context() -> None:
    assert "global" in REG.contexts
