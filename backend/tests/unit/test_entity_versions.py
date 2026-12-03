"""Task 7.3: version/number tokens must match for a vector merge (entity resolution, not engine)."""

import pytest

from app.write.resolve import is_same_entity, normalise_name, version_tokens

HIGH = 0.95  # a cosine well above ENTITY_MATCH: only the tokens can stop the merge


@pytest.mark.case("ENT-VERSION-TOKENS-NO-MERGE")
@pytest.mark.parametrize(
    ("a", "b"),
    [("billing-api", "billing-api-v2"), ("service-2", "service-3"), ("api-v1", "api-v2")],
)
def test_different_version_tokens_do_not_merge_even_at_high_cosine(a: str, b: str) -> None:
    assert not is_same_entity(a, b, HIGH)


@pytest.mark.case("ENT-VERSION-TOKENS-NO-MERGE")
@pytest.mark.parametrize(
    ("a", "b"),
    [("payments-api", "payment-api"), ("Payments_API", "payments api"), ("service-2", "Service 2")],
)
def test_same_version_tokens_merge_at_or_above_the_threshold(a: str, b: str) -> None:
    assert is_same_entity(a, b, HIGH)


@pytest.mark.case("ENT-VERSION-TOKENS-NO-MERGE")
def test_same_tokens_still_need_the_cosine() -> None:
    assert not is_same_entity("payments-api", "payments-worker", 0.76)


@pytest.mark.case("ENT-VERSION-TOKENS-NO-MERGE")
def test_names_are_normalised_and_tokens_extracted() -> None:
    assert normalise_name("  Payments_API  v2 ") == "payments-api-v2"
    assert version_tokens("Billing API v2") == ("v2",)
    assert version_tokens("python 3.12.4") == ("3", "12", "4")
    assert version_tokens("payments-api") == ()
