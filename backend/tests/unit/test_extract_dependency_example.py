"""The prompt's one worked dependency example (follow-up to 3.2).

The real model once read 'foo verified on payments-api prod; relies on Python 3.10' as a claim
about Python and lost the actual fact. The example shows a dependency clause is NOT the claim.
The example uses names that are not in the seed, so the seed score is not just a memorised answer.
"""

import pytest

from app.llm.prompts import build_extract_user, extract_schema
from app.registry import load_registry
from app.write.extract import validate_claims
from factories import episode, utc
from seed_files import load_claims, load_timeline

REG = load_registry()
EXAMPLE_TEXT = "bar-lib passes on billing-worker staging; it needs Postgres 15"


def user_prompt() -> str:
    ep = episode(text="anything", occurred_at=utc(2026, 1, 5))
    return build_extract_user(ep, [], REG)


def dependencies_section() -> str:
    u = user_prompt()
    return u[u.index("Dependencies:") : u.index("Report extraction_confidence")]


@pytest.mark.case("EXT-DEPENDENCY-CLAUSE-NOT-PRIMARY")
def test_prompt_has_exactly_one_worked_dependency_example_in_the_dependencies_section() -> None:
    section = dependencies_section()
    assert section.count("Example") == 1, "one example, not a pile of them"
    assert EXAMPLE_TEXT in section, "the sentence is quoted verbatim"
    for piece in ("billing-worker", "verified_compatible", "bar-lib", "staging", "runs_postgres"):
        assert piece in section, f"the example must show {piece}"
    assert "(entity billing-worker, predicate runs_postgres, value 15)" in section, (
        "the depends_on is spelled out with entity, predicate and value"
    )


@pytest.mark.case("EXT-DEPENDENCY-CLAUSE-NOT-PRIMARY")
def test_example_says_the_dependency_is_not_a_claim_of_its_own() -> None:
    section = dependencies_section().lower()
    assert "do not also return a claim that billing-worker runs_postgres" in section, (
        "must say not to return 'billing-worker runs_postgres 15' as a claim of its own"
    )


@pytest.mark.case("EXT-DEPENDENCY-CLAUSE-NOT-PRIMARY")
def test_example_only_uses_predicates_and_contexts_the_registry_has() -> None:
    assert {"verified_compatible", "runs_postgres"} <= set(REG.predicates)
    assert "staging" in REG.contexts
    item = extract_schema(REG)["properties"]["claims"]["items"]["properties"]
    assert set(item["depends_on"]["items"]["properties"]) == {"entity", "predicate", "value"}


@pytest.mark.case("EXT-DEPENDENCY-CLAUSE-NOT-PRIMARY")
def test_example_names_are_not_in_the_seed() -> None:
    seed_text = " ".join(e.text.lower() for e in load_timeline())
    seed_names = " ".join(
        f"{c.subject} {c.object} " + " ".join(d.entity for d in c.depends_on)
        for cs in load_claims().values()
        for c in cs
    ).lower()
    for name in ("billing-worker", "bar-lib"):
        assert name not in seed_text and name not in seed_names, f"{name} must not be a seed name"


@pytest.mark.case("EXT-DEPENDENCY-CLAUSE-NOT-PRIMARY")
def test_ideal_answer_for_the_example_validates_to_one_claim_with_the_dependency() -> None:
    ep = episode(text=EXAMPLE_TEXT, occurred_at=utc(2026, 3, 1))
    ideal = {
        "subject": "billing-worker",
        "predicate": "verified_compatible",
        "object": "bar-lib",
        "context": "staging",
        "valid_from": None,
        "valid_to": None,
        "time_basis": "implicit",
        "precision": "day",
        "extraction_confidence": 0.9,
        "depends_on": [{"entity": "billing-worker", "predicate": "runs_postgres", "value": "15"}],
        "evidence": "bar-lib passes on billing-worker staging",
    }
    (claim,) = validate_claims([ideal], ep, REG)
    assert (claim.predicate, claim.object, claim.context) == (
        "verified_compatible",
        "bar-lib",
        "staging",
    )
    assert [(d.entity, d.predicate, d.value) for d in claim.depends_on] == [
        ("billing-worker", "runs_postgres", "15")
    ]
