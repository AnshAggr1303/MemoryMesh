"""Task 7.1 (spec 2F): the entity guard. A question about an entity the memory doesn't know, or
facts that belong to another entity, must give a null answer and never a borrowed value."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import evalpath  # noqa: F401  (side effect: <repo>/eval on sys.path)
import gen_helpers
import pytest

from app.models import Answer
from app.read import guard
from app.read.answer import answer
from app.read.parse import fallback_parse
from app.registry import load_registry
from factories import scored
from fakes import FakeJsonClient

NOW = datetime(2026, 3, 25, tzinfo=UTC)
WRONG = {
    "answer_value": "3.12.4",
    "answer_text": "It runs 3.12.4 [F1]",
    "citations": ["F1"],
    "caveats": [],
}


def _ask(facts: list[Any], client: FakeJsonClient | None, **kw: Any) -> Answer:
    return asyncio.run(answer("a question", NOW, facts, client, **kw))


def _assert_null_no_information(res: Answer, entity: str) -> None:
    assert res.answer_value is None, "guard: a guarded question has no value"
    assert f"no information about {entity}" in res.answer_text.lower()
    assert res.citations == [], "guard: nothing may be cited"
    assert res.caveats == []


# ---------- READ-ENTITY-GUARD-UNKNOWN ----------


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_asked_names_finds_the_slug_like_service_name() -> None:
    assert guard.asked_names("what Python does billing-api run?") == ["billing-api"]


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_asked_names_lowercases_dedupes_and_keeps_order() -> None:
    got = guard.asked_names("Is Billing-API ahead of auth-service? billing-api again, auth-service")
    assert got == ["billing-api", "auth-service"]


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_asked_names_does_not_count_an_iso_date() -> None:
    assert guard.asked_names("What did payments-api run on 2026-03-02?") == ["payments-api"]


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_asked_names_of_a_question_with_no_service_is_empty() -> None:
    assert guard.asked_names("what changed recently?") == []


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
@pytest.mark.parametrize("word", ["read-only", "up-to-date", "long-running", "end-of-life"])
def test_ordinary_hyphenated_words_are_not_service_names(word: str) -> None:
    assert guard.asked_names(f"Is payments-api {word} in prod?") == ["payments-api"]


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_unmatched_returns_only_names_no_known_entity_matches() -> None:
    got = guard.unmatched(["billing-api", "payments-api"], ["payments-api", "auth-service"])
    assert got == ["billing-api"]


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_unmatched_compares_normalised_names() -> None:
    assert guard.unmatched(["payments-api"], ["  Payments-API "]) == []


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_a_known_alias_is_not_unmatched() -> None:
    # search passes names and aliases together as the known set
    assert guard.unmatched(["pay-svc"], ["payments-api", "pay-svc"]) == []


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_no_information_text_names_the_entity() -> None:
    assert "no information about billing-api" in guard.no_information(["billing-api"]).lower()


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_unknown_entity_answers_null_even_when_another_entitys_facts_are_supplied() -> None:
    client = FakeJsonClient(WRONG)
    facts = [scored(fid="f1", value="3.12.4", entity_name="payments-api")]
    res = _ask(facts, client, asked_entities=["billing-api"], unknown_entities=["billing-api"])
    _assert_null_no_information(res, "billing-api")
    assert "3.12.4" not in res.answer_text, "guard: the other entity's value must not leak"


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_unknown_entity_never_calls_the_llm() -> None:
    client = FakeJsonClient(WRONG)
    facts = [scored(fid="f1", entity_name="payments-api")]
    _ask(facts, client, asked_entities=["billing-api"], unknown_entities=["billing-api"])
    assert client.calls == [], "guard: the model must not be asked about an unknown entity"


@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_every_unknown_entity_is_named() -> None:
    res = _ask([], None, unknown_entities=["billing-api", "auth-service"])
    assert "billing-api" in res.answer_text and "auth-service" in res.answer_text
    assert res.answer_value is None


# ---------- READ-ENTITY-GUARD-MISMATCH ----------


@pytest.mark.case("READ-ENTITY-GUARD-MISMATCH")
def test_a_top_fact_of_another_entity_is_not_used_and_the_answer_is_null() -> None:
    client = FakeJsonClient(WRONG)
    facts = [scored(fid="f1", value="3.12.4", entity_name="auth-service")]
    res = _ask(facts, client, asked_entities=["payments-api"])
    _assert_null_no_information(res, "payments-api")


@pytest.mark.case("READ-ENTITY-GUARD-MISMATCH")
def test_a_mismatched_fact_does_not_reach_the_llm() -> None:
    client = FakeJsonClient(WRONG)
    _ask([scored(entity_name="auth-service")], client, asked_entities=["payments-api"])
    assert client.calls == [], "guard: with no fact of the asked entity there is nothing to ask"


@pytest.mark.case("READ-ENTITY-GUARD-MISMATCH")
def test_the_asked_entity_name_is_matched_after_normalising() -> None:
    client = FakeJsonClient(WRONG)
    facts = [scored(fid="f1", entity_name="Payments-API")]
    res = _ask(facts, client, asked_entities=["payments-api"])
    assert res.answer_value == "3.12.4", "guard: a case difference must not hide the entity"


@pytest.mark.case("READ-ENTITY-GUARD-MISMATCH")
def test_with_both_entities_present_the_other_entitys_fact_is_never_cited() -> None:
    other = scored(fid="f-other", value="3.9", entity_name="auth-service", c_eff=0.99)
    mine = scored(fid="f-mine", value="3.12.4", entity_name="payments-api", c_eff=0.60)
    client = FakeJsonClient({**WRONG, "citations": ["F1", "F2"]})  # cites every fact it is shown
    res = _ask([other, mine], client, asked_entities=["payments-api"])
    assert "f-other" not in res.citations, "guard: a fact of another entity must not be cited"


@pytest.mark.case("READ-ENTITY-GUARD-MISMATCH")
def test_with_both_entities_present_the_asked_entitys_fact_answers() -> None:
    other = scored(fid="f-other", value="3.9", entity_name="auth-service")
    mine = scored(fid="f-mine", value="3.12.4", entity_name="payments-api")
    client = FakeJsonClient(WRONG)
    res = _ask([other, mine], client, asked_entities=["payments-api"])
    assert res.citations == ["f-mine"], "guard: only the asked entity's fact remains, as F1"
    assert res.answer_value == "3.12.4"
    assert "F2" not in client.calls[0][1], (
        "guard: the other entity's fact is dropped before the prompt"
    )


@pytest.mark.case("READ-ENTITY-GUARD-MISMATCH")
def test_without_asked_entities_nothing_is_filtered() -> None:
    res = _ask([scored(entity_name="auth-service")], FakeJsonClient(WRONG))
    assert res.answer_value == "3.12.4", "guard: no entity named means no entity guard"


# ---------- READ-ENTITY-GUARD-NULL-QUESTIONS ----------

SEEDS = [1337, 7, 42]  # the dev seeds; worlds are generated, so no untracked files are needed


def _null_questions() -> list[tuple[int, dict[str, Any]]]:
    return [
        (seed, q)
        for seed in SEEDS
        for q in gen_helpers.world(seed).questions
        if q.get("expected_value") is None
    ]


NULLS = _null_questions()


@pytest.mark.case("READ-ENTITY-GUARD-NULL-QUESTIONS")
@pytest.mark.parametrize("seed", SEEDS)
def test_every_dev_seed_has_at_least_one_null_question(seed: int) -> None:
    assert any(s == seed for s, _ in NULLS), f"seed {seed}: no question with a null truth"


@pytest.mark.case("READ-ENTITY-GUARD-NULL-QUESTIONS")
@pytest.mark.parametrize("seed,q", NULLS, ids=[f"{s}-{q['id']}" for s, q in NULLS])
def test_a_null_truth_question_answers_null_when_only_other_services_facts_are_found(
    seed: int, q: dict[str, Any]
) -> None:
    service = q["key"].split("/")[0]
    known = sorted({x["key"].split("/")[0] for x in gen_helpers.world(seed).questions})
    # The real parser reads the generated question text, as the endpoint does.
    parsed = fallback_parse(q["question"], known, load_registry(), NOW)
    assert service in parsed.entities, f"{q['id']}: the parser must find {service}"
    # Retrieval found only other services' facts: the asked one has none at that date.
    others = [
        scored(fid="f1", value="3.12", entity_name=f"not-{service}"),
        scored(fid="f2", value="3.11", entity_name="some-other-service"),
    ]
    client = FakeJsonClient(WRONG)  # would answer a wrong value citing F1
    res = _ask(others, client, asked_entities=parsed.entities)
    assert res.answer_value is None, f"{seed} {q['id']}: a null truth must not get a value"
    assert res.citations == [], f"{seed} {q['id']}: nothing may be cited"
    assert client.calls == []
