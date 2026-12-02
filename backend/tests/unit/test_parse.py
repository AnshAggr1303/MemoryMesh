"""Task 4.1: the query parser and its regex fallback (spec 2F). Fake JSON clients, no network."""

from datetime import datetime
from typing import Any

import pytest

from app.models import SearchQuery
from app.read.parse import fallback_parse, parse_query
from app.registry import load_registry
from factories import utc
from fakes import FakeJsonClient

REG = load_registry()
TODAY = utc(2026, 12, 2)
KNOWN = ["payments-api", "billing-worker"]


def _fb(question: str, known: list[str] | None = None, today: datetime = TODAY) -> Any:
    return fallback_parse(question, KNOWN if known is None else known, REG, today)


async def _parse(question: str, client: Any) -> Any:
    return await parse_query(SearchQuery(query=question), client, KNOWN, REG, TODAY)


def _answer(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "entities": [], "predicate": None, "intent": "value", "as_of": None, "context": None,
    }  # fmt: skip
    return {**base, **kw}


# ---------- fallback: READ-PARSER-FALLBACK ----------


@pytest.mark.case("READ-PARSER-FALLBACK")
def test_fallback_reads_the_date_from_what_was_it_on_17_feb_2026() -> None:
    assert _fb("what was it on 17 Feb 2026?").as_of == utc(2026, 2, 17)


@pytest.mark.case("READ-PARSER-FALLBACK")
async def test_a_client_that_raises_falls_back_to_the_regex_as_of() -> None:
    client = FakeJsonClient(exc=RuntimeError("LLM down"))
    parsed = await _parse("what was it on 17 Feb 2026?", client)
    assert client.calls, "the client must have been asked first"
    assert parsed.as_of == utc(2026, 2, 17), "a parser failure must not fail the search"


@pytest.mark.case("READ-PARSER-FALLBACK")
@pytest.mark.parametrize("answer", ["not json at all", ["a", "list"], None, 42])
async def test_a_non_dict_answer_falls_back_to_the_regex(answer: Any) -> None:
    parsed = await _parse("what was it on 17 Feb 2026?", FakeJsonClient(answer))
    assert parsed.as_of == utc(2026, 2, 17)


@pytest.mark.case("READ-PARSER-FALLBACK")
async def test_no_client_uses_the_fallback() -> None:
    parsed = await _parse("what was it on 17 Feb 2026?", None)
    assert parsed.as_of == utc(2026, 2, 17)


# ---------- fallback fields: READ-PARSER-FALLBACK-FIELDS ----------


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
@pytest.mark.parametrize(
    ("question", "want"),
    [
        ("What does PAYMENTS-API run?", ["payments-api"]),
        ("Compare payments-api and billing-worker", ["payments-api", "billing-worker"]),
        ("What does the checkout service run?", []),
    ],
)
def test_fallback_matches_known_entities_case_insensitively_in_canonical_spelling(
    question: str, want: list[str]
) -> None:
    assert sorted(_fb(question).entities) == sorted(want)


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
@pytest.mark.parametrize(
    ("question", "want"),
    [
        ("What Python does staging run?", "runs_python"),
        ("What Postgres version is in prod?", "runs_postgres"),
        ("Is foo still verified on payments-api?", "verified_compatible"),
        ("Which team is the owner?", "owner_team"),
        ("What is the weather in prod?", None),
        ("Does it use Python or Postgres?", None),  # ambiguous -> None, never a guess
    ],
)
def test_fallback_picks_the_predicate_whose_name_parts_appear_in_the_question(
    question: str, want: str | None
) -> None:
    assert _fb(question).predicate == want


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
@pytest.mark.parametrize(
    ("question", "want"),
    [
        ("What Python does payments-api run in prod?", "prod"),
        ("What Python does payments-api run in production?", "prod"),
        ("What Python does staging run?", "staging"),
        ("What Python does dev run?", "dev"),
        ("What Python does payments-api run?", None),
    ],
)
def test_fallback_maps_environment_words_to_a_context(question: str, want: str | None) -> None:
    assert _fb(question).context == want


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
@pytest.mark.parametrize(
    "question",
    [
        "Python on 2026-02-17?",
        "Python on 17 Feb 2026?",
        "Python on Feb 17, 2026?",
        "Python on February 17 2026?",
    ],
)
def test_fallback_reads_four_date_spellings_as_midnight_utc(question: str) -> None:
    assert _fb(question).as_of == utc(2026, 2, 17)


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
def test_fallback_month_only_means_the_15th_in_the_latest_year_not_after_today() -> None:
    assert _fb("What did it run in February?").as_of == utc(2026, 2, 15)


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
def test_fallback_month_only_in_the_future_this_year_means_last_year() -> None:
    assert _fb("What did it run in February?", today=utc(2026, 1, 10)).as_of == utc(2025, 2, 15)


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
def test_fallback_without_a_date_has_no_as_of() -> None:
    assert _fb("What Python does payments-api run?").as_of is None


@pytest.mark.case("READ-PARSER-FALLBACK-FIELDS")
@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Why does payments-api run 3.12?", "why"),
        ("How do you know the Python version?", "why"),
        ("What is the source of the Python version?", "why"),
        ("Show the history of payments-api Python", "history"),
        ("How did the Python version change?", "history"),
        ("List all versions of Python", "history"),
        ("Python over time", "history"),
        ("What Python does payments-api run?", "value"),
    ],
)
def test_fallback_intent(question: str, intent: str) -> None:
    assert _fb(question).intent == intent


# ---------- LLM path ----------


@pytest.mark.case("READ-PARSER-LLM-SUCCESS")
async def test_a_valid_llm_answer_is_used_as_is() -> None:
    answer = _answer(
        entities=["payments-api"], predicate="runs_python", intent="history",
        as_of="2026-02-17", context="prod",
    )  # fmt: skip
    client = FakeJsonClient(answer)
    parsed = await _parse("tell me stuff", client)  # the fallback would find nothing here
    assert len(client.calls) == 1
    assert (parsed.entities, parsed.predicate, parsed.intent, parsed.context) == (
        ["payments-api"], "runs_python", "history", "prod",
    )  # fmt: skip
    assert parsed.as_of == utc(2026, 2, 17), "YYYY-MM-DD means midnight UTC"


@pytest.mark.case("READ-PARSER-LLM-SUCCESS")
async def test_llm_answer_with_nulls_gives_no_predicate_context_or_date() -> None:
    parsed = await _parse("tell me stuff", FakeJsonClient(_answer(entities=["billing-worker"])))
    assert (parsed.predicate, parsed.context, parsed.as_of) == (None, None, None)
    assert parsed.entities == ["billing-worker"]


@pytest.mark.case("READ-PARSER-LLM-OUTPUT-VALIDATED")
async def test_predicate_outside_the_registry_becomes_none() -> None:
    parsed = await _parse("x", FakeJsonClient(_answer(predicate="runs_ruby")))
    assert parsed.predicate is None, "a hallucinated predicate must never reach retrieval"


@pytest.mark.case("READ-PARSER-LLM-OUTPUT-VALIDATED")
async def test_context_outside_the_registry_becomes_none() -> None:
    parsed = await _parse("x", FakeJsonClient(_answer(context="qa")))
    assert parsed.context is None


@pytest.mark.case("READ-PARSER-LLM-OUTPUT-VALIDATED")
async def test_unknown_entities_are_dropped_and_known_ones_kept() -> None:
    parsed = await _parse("x", FakeJsonClient(_answer(entities=["payments-api", "ghost-svc"])))
    assert parsed.entities == ["payments-api"]


@pytest.mark.case("READ-PARSER-LLM-OUTPUT-VALIDATED")
@pytest.mark.parametrize("bad", ["last week", "17/02/2026", "2026-13-45", "", 20260217])
async def test_unparseable_as_of_falls_back_to_the_regex_for_that_field(bad: Any) -> None:
    parsed = await _parse("what was it on 17 Feb 2026?", FakeJsonClient(_answer(as_of=bad)))
    assert parsed.as_of == utc(2026, 2, 17), "a bad LLM date must fall back, not raise"


@pytest.mark.case("READ-PARSER-LLM-OUTPUT-VALIDATED")
async def test_unparseable_as_of_with_no_date_in_the_question_is_none() -> None:
    parsed = await _parse("what is it now?", FakeJsonClient(_answer(as_of="last week")))
    assert parsed.as_of is None


@pytest.mark.case("READ-PARSER-LLM-OUTPUT-VALIDATED")
@pytest.mark.parametrize("bad", ["banana", None, 3])
async def test_intent_outside_value_history_why_becomes_value(bad: Any) -> None:
    parsed = await _parse("x", FakeJsonClient(_answer(intent=bad)))
    assert parsed.intent == "value"


@pytest.mark.case("READ-PARSER-MONTH-YEAR")
@pytest.mark.parametrize(
    ("question", "want"),
    [
        ("what version in March 2025?", utc(2025, 3, 15)),
        ("what version in march, 2027?", utc(2027, 3, 15)),
        ("what version in March?", utc(2026, 3, 15)),
    ],
)
def test_fallback_month_with_a_stated_year_uses_that_year(question: str, want: datetime) -> None:
    assert _fb(question).as_of == want


@pytest.mark.case("READ-PARSER-CONTEXT-NOT-IN-NAMES")
@pytest.mark.parametrize("name", ["dev-portal", "prod-db", "staging-proxy"])
def test_fallback_does_not_read_an_environment_out_of_an_entity_name(name: str) -> None:
    parsed = _fb(f"What Python does {name} run?", known=[name])
    assert parsed.entities == [name] and parsed.context is None


@pytest.mark.case("READ-PARSER-CONTEXT-NOT-IN-NAMES")
def test_fallback_still_reads_a_real_environment_next_to_such_a_name() -> None:
    assert (
        _fb("What Python does dev-portal run in staging?", known=["dev-portal"]).context
        == "staging"
    )
