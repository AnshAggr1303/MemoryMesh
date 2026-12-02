"""Task 4.2: cited answers (spec 2F). The model words the answer, answer.py guards it. No LLM."""

from typing import Any

import pytest

from app.llm.prompts import ANSWER_SYSTEM, answer_schema, build_answer_user
from app.models import Answer, ScoredFact
from app.read.answer import CONTEXT_LEAD, answer, order_for_answer
from factories import scored, source_ref, utc
from fakes import FakeJsonClient

ASOF = utc(2026, 4, 1)
Q = "What Python does payments-api run?"


def _llm(
    value: str | None = "3.12.4",
    text: str = "payments-api runs 3.12.4 [F1]",
    citations: list[str] | None = None,
    caveats: list[str] | None = None,
) -> FakeJsonClient:
    return FakeJsonClient(
        answer={
            "answer_value": value,
            "answer_text": text,
            "citations": ["F1"] if citations is None else citations,
            "caveats": caveats or [],
        }
    )


def _s(fid: str, value: str = "3.12.4", context: str = "prod", **kw: Any) -> ScoredFact:
    s = scored(fid, value, context, **kw)
    assert isinstance(s, ScoredFact)
    return s


# ---------- ANS-CITATIONS-VALIDATED ----------


@pytest.mark.case("ANS-CITATIONS-VALIDATED")
async def test_a_nonexistent_f9_is_dropped_and_f1_maps_to_its_fact_id() -> None:
    res = await answer(Q, ASOF, [_s("fact-a")], _llm(citations=["F1", "F9"]))
    assert res.citations == ["fact-a"], "unknown F-numbers must be dropped, known ones mapped"


@pytest.mark.case("ANS-CITATIONS-VALIDATED")
async def test_citation_numbers_map_to_the_fact_ids_in_prompt_order() -> None:
    facts = [_s("fact-a"), _s("fact-b", "3.11"), _s("fact-c", "3.10")]
    res = await answer(Q, ASOF, facts, _llm(citations=["F3", "F1"]))
    assert res.citations == ["fact-c", "fact-a"], "F-numbers follow the facts' order; order kept"


@pytest.mark.case("ANS-CITATIONS-VALIDATED")
@pytest.mark.parametrize("junk", ["banana", "F", "f1", "F0", "F-1", "", "F1.5"])
async def test_malformed_citations_are_dropped(junk: str) -> None:
    res = await answer(Q, ASOF, [_s("fact-a")], _llm(citations=[junk, "F1"]))
    assert res.citations == ["fact-a"], f"{junk!r} is not a valid F-number and must be dropped"


@pytest.mark.case("ANS-CITATIONS-VALIDATED")
async def test_duplicate_citations_are_removed() -> None:
    facts = [_s("fact-a"), _s("fact-b", "3.11")]
    res = await answer(Q, ASOF, facts, _llm(citations=["F2", "F1", "F2", "F1"]))
    assert res.citations == ["fact-b", "fact-a"], "duplicates go, first occurrence keeps its place"


# ---------- ANS-NULL-WHEN-UNKNOWN / ANS-NO-LLM-CALL-WITHOUT-FACTS ----------


@pytest.mark.case("ANS-NULL-WHEN-UNKNOWN")
async def test_no_facts_gives_a_null_answer_that_says_nothing_is_recorded() -> None:
    res = await answer(Q, ASOF, [], _llm())
    assert res == Answer(
        answer_value=None,
        answer_text="No recorded fact answers this question.",
        citations=[],
        caveats=[],
    )


@pytest.mark.case("ANS-NO-LLM-CALL-WITHOUT-FACTS")
async def test_no_facts_never_calls_the_client() -> None:
    client = _llm()
    await answer(Q, ASOF, [], client)
    assert client.calls == [], "with nothing to cite the model must not be asked"


@pytest.mark.case("ANS-NO-LLM-CALL-WITHOUT-FACTS")
async def test_no_facts_with_a_failing_or_missing_client_is_still_the_null_answer() -> None:
    boom = FakeJsonClient(exc=RuntimeError("down"))
    for client in (boom, None):
        res = await answer(Q, ASOF, [], client)
        assert res.answer_value is None and res.citations == []
    assert boom.calls == []


# ---------- ANS-CAVEAT-ADDED-WHEN-MISSING / ANS-NEEDS-REVIEW-REASON ----------


@pytest.mark.case("ANS-CAVEAT-ADDED-WHEN-MISSING")
async def test_a_cited_needs_review_fact_gets_a_may_be_outdated_caveat() -> None:
    facts = [_s("foo", "foo", flags=["needs_review"])]
    res = await answer(Q, ASOF, facts, _llm("foo", "foo is verified [F1]"))
    assert any("may be outdated" in c for c in res.caveats), "the flag must not be lost"


@pytest.mark.case("ANS-NEEDS-REVIEW-REASON")
async def test_the_needs_review_caveat_carries_the_reason_for_that_fact() -> None:
    facts = [_s("foo", "foo", flags=["needs_review"])]
    reasons = {"foo": "payments-api runs_python 3.10 (historical)"}
    res = await answer(Q, ASOF, facts, _llm("foo", "foo [F1]"), reasons=reasons)
    assert res.caveats == ["may be outdated: payments-api runs_python 3.10 (historical)"]


@pytest.mark.case("ANS-NEEDS-REVIEW-REASON")
async def test_without_a_known_reason_the_caveat_uses_the_generic_one() -> None:
    facts = [_s("foo", "foo", flags=["needs_review"])]
    res = await answer(Q, ASOF, facts, _llm("foo", "foo [F1]"), reasons={})
    assert res.caveats == ["may be outdated: a fact it depends on changed"]


@pytest.mark.case("ANS-NEEDS-REVIEW-REASON")
async def test_an_llm_caveat_already_saying_may_be_outdated_is_not_duplicated() -> None:
    facts = [_s("foo", "foo", flags=["needs_review"])]
    own = "May be outdated: the Python version changed"
    res = await answer(Q, ASOF, facts, _llm("foo", "foo [F1]", caveats=[own]))
    assert res.caveats == [own], "the match is case-insensitive and one caveat is enough"


@pytest.mark.case("ANS-NEEDS-REVIEW-REASON")
async def test_an_uncited_needs_review_fact_adds_no_caveat() -> None:
    facts = [_s("ok"), _s("foo", "foo", flags=["needs_review"])]
    res = await answer(Q, ASOF, facts, _llm("3.12.4", "3.12.4 [F1]", citations=["F1"]))
    assert res.caveats == [], "only facts the answer actually uses carry caveats"


@pytest.mark.case("ANS-NEEDS-REVIEW-REASON")
async def test_llm_caveats_are_kept_as_given() -> None:
    res = await answer(Q, ASOF, [_s("a")], _llm(caveats=["only one source"]))
    assert res.caveats == ["only one source"]


# ---------- ANS-DISPUTED-CAVEAT-ADDED ----------

DISPUTED = "Disputed: 3.12.4 and its rival values are both recorded; this one is not settled"


@pytest.mark.case("ANS-DISPUTED-CAVEAT-ADDED")
async def test_a_cited_disputed_fact_gets_a_disputed_caveat() -> None:
    res = await answer(Q, ASOF, [_s("d", flags=["disputed"])], _llm())
    assert res.caveats == [DISPUTED], "a disputed fact must never reach the user unflagged"


@pytest.mark.case("ANS-DISPUTED-CAVEAT-ADDED")
async def test_an_llm_caveat_mentioning_disputed_in_any_case_suppresses_the_added_one() -> None:
    own = "This value is DISPUTED by the intern's note"
    res = await answer(Q, ASOF, [_s("d", flags=["disputed"])], _llm(caveats=[own]))
    assert res.caveats == [own]


@pytest.mark.case("ANS-DISPUTED-CAVEAT-ADDED")
async def test_an_uncited_disputed_fact_adds_no_caveat() -> None:
    facts = [_s("ok"), _s("d", "3.13", flags=["disputed"])]
    res = await answer(Q, ASOF, facts, _llm(citations=["F1"]))
    assert res.caveats == []


@pytest.mark.case("ANS-DISPUTED-CAVEAT-ADDED")
async def test_a_fact_both_disputed_and_needs_review_gets_both_caveats() -> None:
    facts = [_s("d", flags=["disputed", "needs_review"])]
    res = await answer(Q, ASOF, facts, _llm())
    assert len(res.caveats) == 2
    assert res.caveats[0] == DISPUTED
    assert res.caveats[1].startswith("may be outdated: ")


# ---------- ANS-LLM-FAILURE-FALLBACK / ANS-UNGROUNDED-FALLBACK ----------

FALLBACK = Answer(
    answer_value="3.12.4",
    answer_text="payments-api runs_python = 3.12.4 (prod) [F1]",
    citations=["fact-a"],
    caveats=[],
)


@pytest.mark.case("ANS-LLM-FAILURE-FALLBACK")
@pytest.mark.parametrize(
    "client",
    [
        None,
        FakeJsonClient(exc=RuntimeError("quota")),
        FakeJsonClient(answer=["not", "a", "dict"]),
        FakeJsonClient(answer=None),
        FakeJsonClient(
            answer={"answer_value": 3, "answer_text": "x", "citations": ["F1"], "caveats": []}
        ),
    ],
    ids=["no-client", "raises", "list", "none", "non-string-value"],
)
async def test_a_failing_or_malformed_model_gives_the_deterministic_fallback(
    client: FakeJsonClient | None,
) -> None:
    res = await answer(Q, ASOF, [_s("fact-a"), _s("fact-b", "3.11")], client)
    assert res == FALLBACK, "the demo must still answer when the model fails"


@pytest.mark.case("ANS-LLM-FAILURE-FALLBACK")
async def test_the_fallback_uses_the_first_fact_in_answer_order_not_rank_order() -> None:
    facts = [_s("stg", "3.13", "staging"), _s("prod", "3.12.4", "prod")]
    res = await answer(Q, ASOF, facts, None)
    assert (res.answer_value, res.citations) == ("3.12.4", ["prod"]), (
        "with no context named the fallback leads with prod"
    )


@pytest.mark.case("ANS-UNGROUNDED-FALLBACK")
@pytest.mark.parametrize("citations", [[], ["F9"], ["banana", "F7"]])
async def test_an_answer_with_no_valid_citation_is_replaced_by_the_fallback(
    citations: list[str],
) -> None:
    res = await answer(Q, ASOF, [_s("fact-a")], _llm("9.9", "made up", citations=citations))
    assert res == FALLBACK, "an answer that cites nothing real is ungrounded"


# ---------- ANS-PROMPT-FACTS-BLOCK ----------


def _prompt_facts() -> list[ScoredFact]:
    return [
        _s(
            "a",
            "3.12.4",
            "prod",
            c_eff=0.99,
            sources=[
                source_ref("deploy_log", utc(2026, 3, 2)),
                source_ref("ops_chat", utc(2026, 3, 3)),
            ],
        ),
        _s("b", "3.10", "prod", c_eff=0.6, flags=["disputed"], valid_to=utc(2026, 3, 2)),
        _s("c", "foo", "staging", c_eff=0.4, flags=["needs_review"], entity_name="billing"),
    ]


@pytest.mark.case("ANS-PROMPT-FACTS-BLOCK")
def test_the_user_prompt_states_the_question_and_the_as_of_date() -> None:
    text = build_answer_user(Q, utc(2026, 2, 17), _prompt_facts())
    assert f'Question: "{Q}"   (asked as of 2026-02-17)' in text


@pytest.mark.case("ANS-PROMPT-FACTS-BLOCK")
def test_an_open_fact_renders_value_context_validity_confidence_status_and_sources() -> None:
    lines = build_answer_user(Q, ASOF, _prompt_facts()).splitlines()
    assert "[F1] payments-api · runs_python = 3.12.4 · prod · valid 2026-03-02 → now" in lines
    assert (
        "     confidence 0.99 · status current"
        " · sources: deploy_log 2026-03-02, ops_chat 2026-03-03" in lines
    )


@pytest.mark.case("ANS-PROMPT-FACTS-BLOCK")
def test_a_closed_disputed_fact_shows_its_end_date_and_the_disputed_marker() -> None:
    lines = build_answer_user(Q, ASOF, _prompt_facts()).splitlines()
    assert "[F2] payments-api · runs_python = 3.10 · prod · valid 2026-03-02 → 2026-03-02" in lines
    assert any(
        ln.startswith("     confidence 0.60 · status disputed · DISPUTED") for ln in lines
    ), "the DISPUTED marker follows the status"


@pytest.mark.case("ANS-PROMPT-FACTS-BLOCK")
def test_a_needs_review_fact_carries_its_marker_and_its_own_entity() -> None:
    lines = build_answer_user(Q, ASOF, _prompt_facts()).splitlines()
    assert any(ln.startswith("[F3] billing · runs_python = foo · staging · valid") for ln in lines)
    assert any(
        ln.startswith("     confidence 0.40 · status current · NEEDS_REVIEW") for ln in lines
    )


@pytest.mark.case("ANS-PROMPT-FACTS-BLOCK")
def test_the_prompt_asks_for_the_prod_or_global_value_first() -> None:
    text = build_answer_user(Q, ASOF, _prompt_facts())
    rule = (
        "If no context is named in the question, answer with the prod/global value first "
        "and label every other context separately."
    )
    assert rule in text


@pytest.mark.case("ANS-PROMPT-FACTS-BLOCK")
async def test_answer_asks_the_client_with_the_system_prompt_user_block_and_schema() -> None:
    client = _llm()
    facts = [_s("a"), _s("b", "3.11")]
    await answer(Q, ASOF, facts, client)
    assert client.calls == [(ANSWER_SYSTEM, build_answer_user(Q, ASOF, facts), answer_schema())]


@pytest.mark.case("ANS-PROMPT-FACTS-BLOCK")
def test_the_answer_schema_is_the_one_in_the_spec() -> None:
    assert answer_schema() == {
        "type": "object",
        "properties": {
            "answer_value": {"type": ["string", "null"]},
            "answer_text": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "string", "pattern": "^F[0-9]+$"}},
            "caveats": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["answer_value", "answer_text", "citations", "caveats"],
    }


# ---------- ANS-CONTEXT-LEAD-ORDER ----------


@pytest.mark.case("ANS-CONTEXT-LEAD-ORDER")
def test_prod_and_global_lead_with_rank_order_kept_inside_each_group() -> None:
    facts = [
        _s("stg", context="staging"),
        _s("p1", context="prod"),
        _s("dev", context="dev"),
        _s("g", context="global"),
        _s("p2", context="prod"),
    ]
    got = [s.fact.id for s in order_for_answer(facts, context_named=False)]
    assert got == ["p1", "g", "p2", "stg", "dev"], "stable partition: lead contexts first"


@pytest.mark.case("ANS-CONTEXT-LEAD-ORDER")
def test_the_lead_contexts_are_prod_and_global() -> None:
    assert set(CONTEXT_LEAD) == {"prod", "global"}


@pytest.mark.case("ANS-CONTEXT-LEAD-ORDER")
async def test_the_prompt_numbers_the_prod_fact_f1_even_when_staging_ranked_first() -> None:
    client = _llm()
    await answer(Q, ASOF, [_s("stg", "3.13", "staging"), _s("prod", "3.12.4", "prod")], client)
    user = client.calls[0][1]
    assert "[F1] payments-api · runs_python = 3.12.4 · prod" in user
    assert "[F2] payments-api · runs_python = 3.13 · staging" in user


@pytest.mark.case("ANS-CONTEXT-LEAD-ORDER")
def test_ordering_does_not_mutate_its_input() -> None:
    facts = [_s("stg", context="staging"), _s("p", context="prod")]
    order_for_answer(facts, context_named=False)
    assert [s.fact.id for s in facts] == ["stg", "p"]


# ---------- ANS-CONTEXT-NAMED-NO-REORDER ----------


@pytest.mark.case("ANS-CONTEXT-NAMED-NO-REORDER")
def test_with_a_context_named_the_order_is_unchanged() -> None:
    facts = [_s("stg", context="staging"), _s("p", context="prod")]
    got = [s.fact.id for s in order_for_answer(facts, context_named=True)]
    assert got == ["stg", "p"]


@pytest.mark.case("ANS-CONTEXT-NAMED-NO-REORDER")
async def test_with_a_context_named_the_llm_value_and_text_are_left_alone() -> None:
    facts = [_s("stg", "3.13", "staging"), _s("p", "3.12.4", "prod")]
    client = _llm("3.13", "staging runs 3.13 [F1]", citations=["F1", "F2"])
    res = await answer(Q, ASOF, facts, client, context_named=True)
    assert (res.answer_value, res.answer_text) == ("3.13", "staging runs 3.13 [F1]")
    assert "[F1] payments-api · runs_python = 3.13 · staging" in client.calls[0][1]


# ---------- ANS-CONTEXT-OTHERS-LABELLED ----------


@pytest.mark.case("ANS-CONTEXT-OTHERS-LABELLED")
async def test_an_unnamed_staging_fact_is_labelled_in_an_appended_sentence() -> None:
    facts = [_s("stg", "3.13", "staging"), _s("p", "3.12.4", "prod")]  # prod becomes F1
    client = _llm("3.12.4", "It runs 3.12.4 [F1] and 3.13 [F2]", citations=["F1", "F2"])
    res = await answer(Q, ASOF, facts, client)
    assert (
        res.answer_text == "It runs 3.12.4 [F1] and 3.13 [F2] Other contexts: staging: 3.13 [F2]."
    )


@pytest.mark.case("ANS-CONTEXT-OTHERS-LABELLED")
async def test_a_context_the_text_already_names_is_not_labelled_again_in_any_case() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("stg", "3.13", "staging")]
    text = "prod: 3.12.4 [F1]; Staging: 3.13 [F2]"
    res = await answer(Q, ASOF, facts, _llm("3.12.4", text, citations=["F1", "F2"]))
    assert res.answer_text == text, "no duplicate label when the text names the context"


@pytest.mark.case("ANS-CONTEXT-OTHERS-LABELLED")
async def test_one_sentence_is_appended_per_unnamed_context_in_citation_order() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("stg", "3.13", "staging"), _s("dv", "3.14", "dev")]
    res = await answer(Q, ASOF, facts, _llm("3.12.4", "T", citations=["F1", "F3", "F2"]))
    assert (
        res.answer_text == "T Other contexts: dev: 3.14 [F3]. Other contexts: staging: 3.13 [F2]."
    )


@pytest.mark.case("ANS-CONTEXT-OTHERS-LABELLED")
async def test_an_uncited_other_context_is_not_labelled() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("stg", "3.13", "staging")]
    res = await answer(Q, ASOF, facts, _llm("3.12.4", "T [F1]", citations=["F1"]))
    assert res.answer_text == "T [F1]", "only cited facts are labelled"


@pytest.mark.case("ANS-CONTEXT-OTHERS-LABELLED")
async def test_a_global_fact_is_a_lead_context_and_is_never_labelled_as_other() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("g", "3.10", "global")]
    res = await answer(Q, ASOF, facts, _llm("3.12.4", "T", citations=["F1", "F2"]))
    assert res.answer_text == "T"


# ---------- ANS-CONTEXT-VALUE-FROM-LEAD ----------


@pytest.mark.case("ANS-CONTEXT-VALUE-FROM-LEAD")
async def test_a_staging_answer_value_is_replaced_by_the_cited_prod_value() -> None:
    facts = [_s("stg", "3.13", "staging"), _s("p", "3.12.4", "prod")]
    res = await answer(
        Q, ASOF, facts, _llm("3.13", "3.13 [F2] / 3.12.4 [F1]", citations=["F2", "F1"])
    )
    assert res.answer_value == "3.12.4", "with no context named the answer is the prod value"


@pytest.mark.case("ANS-CONTEXT-VALUE-FROM-LEAD")
@pytest.mark.parametrize("llm_value", ["3.12.4", "  3.12.4 ", "PYTHON 3.12.4"])
async def test_an_answer_value_matching_a_lead_fact_is_left_as_written(llm_value: str) -> None:
    lead = _s("p", "Python 3.12.4", "prod", value_norm="3.12.4")
    facts = [lead, _s("stg", "3.13", "staging")]
    res = await answer(Q, ASOF, facts, _llm(llm_value, "T", citations=["F1", "F2"]))
    assert res.answer_value == llm_value, "stripped, case-insensitive match on value or value_norm"


@pytest.mark.case("ANS-CONTEXT-VALUE-FROM-LEAD")
async def test_an_uncited_lead_fact_is_cited_when_the_cited_facts_span_other_contexts() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("stg", "3.13", "staging"), _s("dv", "3.14", "dev")]
    res = await answer(Q, ASOF, facts, _llm("3.13", "T", citations=["F2", "F3"]))
    assert res.answer_value == "3.12.4"
    assert "p" in res.citations, "the prod fact the value now comes from must be cited"


@pytest.mark.case("ANS-CONTEXT-VALUE-FROM-LEAD")
async def test_when_only_one_context_is_cited_the_answer_value_is_not_touched() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("stg", "3.13", "staging")]
    res = await answer(Q, ASOF, facts, _llm("3.13", "3.13 [F2]", citations=["F2"]))
    assert (res.answer_value, res.citations, res.answer_text) == ("3.13", ["stg"], "3.13 [F2]")


@pytest.mark.case("ANS-CONTEXT-VALUE-FROM-LEAD")
async def test_the_value_comes_from_the_first_cited_lead_fact() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("g", "3.10", "global"), _s("stg", "3.13", "staging")]
    res = await answer(Q, ASOF, facts, _llm("3.13", "T", citations=["F3", "F2", "F1"]))
    assert res.answer_value == "3.10", "first cited lead-context fact, in citation order"


@pytest.mark.case("ANS-CONTEXT-NAMED-NO-REORDER")
async def test_with_a_context_named_no_other_contexts_sentence_is_appended() -> None:
    facts = [_s("stg", "3.13", "staging"), _s("p", "3.12.4", "prod")]
    res = await answer(
        Q, ASOF, facts, _llm("3.13", "T", citations=["F1", "F2"]), context_named=True
    )
    assert res.answer_text == "T"


# ---------- review fixes ----------


@pytest.mark.case("ANS-CONTEXT-RULE-SAME-KEY-ONLY")
async def test_a_prod_fact_of_another_entity_is_never_pulled_in() -> None:
    facts = [
        _s("other", "3.9", "prod", entity_id="e2", entity_name="foo-svc"),
        _s("stg", "3.13", "staging"),
        _s("dev", "3.14", "dev"),
    ]
    llm = _llm("3.13", "staging runs 3.13, dev 3.14 [F2] [F3]", ["F2", "F3"])
    res = await answer(Q, ASOF, facts, llm)
    assert "other" not in res.citations, "an unrelated prod fact must not be cited"
    assert res.answer_value == "3.13", "and must not overwrite the model's value"


@pytest.mark.case("ANS-CONTEXT-RULE-SAME-KEY-ONLY")
async def test_a_null_answer_value_is_never_replaced() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("s", "3.13", "staging")]
    res = await answer(
        Q, ASOF, facts, _llm(None, "prod and staging differ [F1] [F2]", ["F1", "F2"])
    )
    assert res.answer_value is None


@pytest.mark.case("ANS-CONTEXT-RULE-SAME-KEY-ONLY")
async def test_values_of_different_keys_are_not_rewritten() -> None:
    facts = [
        _s("p", "3.12.4", "prod"),
        _s("x", "9", "staging", entity_id="e2", predicate="runs_postgres", entity_name="billing"),
    ]
    res = await answer(
        Q, ASOF, facts, _llm("9", "billing runs 9 [F2], payments 3.12.4 [F1]", ["F1", "F2"])
    )
    assert res.answer_value == "9", "two different keys: the rule has no single value to enforce"
    assert "Other contexts" not in res.answer_text


@pytest.mark.case("ANS-CONTEXT-LABEL-WORD-BOUNDARY")
async def test_dev_is_not_found_inside_the_word_development() -> None:
    facts = [_s("p", "3.12.4", "prod"), _s("d", "3.14", "dev")]
    llm = _llm("3.12.4", "payments-api runs 3.12.4 in development builds [F1] [F2]", ["F1", "F2"])
    res = await answer(Q, ASOF, facts, llm)
    assert "Other contexts: dev: 3.14 [F2]." in res.answer_text


@pytest.mark.case("ANS-CAVEAT-SPURIOUS-DROPPED")
async def test_a_may_be_outdated_caveat_is_dropped_when_no_cited_fact_needs_review() -> None:
    caveats = ["may be outdated: health-check 2026-03-12", "confidence is moderate"]
    res = await answer(Q, ASOF, [_s("a")], _llm(caveats=caveats))
    assert res.caveats == ["confidence is moderate"]


@pytest.mark.case("ANS-NEEDS-REVIEW-REASON-PREFERRED")
async def test_the_servers_dependency_reason_replaces_a_caveat_naming_a_source() -> None:
    reason = "payments-api runs_python 3.10 (historical)"
    facts = [_s("foo", "foo", flags=["needs_review"])]
    llm = _llm("foo", "foo is verified [F1]", caveats=["may be outdated: qa-note-0120 2026-01-20"])
    res = await answer(Q, ASOF, facts, llm, reasons={"foo": reason})
    assert res.caveats == [f"may be outdated: {reason}"]


@pytest.mark.case("ANS-DISPUTED-CAVEAT-PER-FACT")
async def test_each_disputed_fact_gets_a_caveat_that_names_its_value() -> None:
    facts = [_s("a", "3.11", flags=["disputed"]), _s("b", "3.10", flags=["disputed"])]
    llm = _llm("3.11", "3.11 or 3.10 [F1] [F2]", ["F1", "F2"], ["Disputed: 3.11 has more support"])
    res = await answer(Q, ASOF, facts, llm)
    assert len(res.caveats) == 2 and "3.10" in res.caveats[1], "the second fact needs its own"
