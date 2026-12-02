"""Task 4.2: search, history and explain endpoints on the golden graph. Fakes only.

The seed is replayed once per module (as in test_retrieve.py). The query-side LLM is a fake that
answers only the answer prompt; the parser call raises, so the regex fallback parses the question.
"""

import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_retrieve import NOW, QUESTIONS, _replay

from app.clock import FixedClock
from app.main import create_app
from app.models import ExplainResult, SearchResult
from fakes import FakeJsonClient, HashEmbedder

PRED = {"entity": "payments-api", "predicate": "runs_python"}
FOO_QUESTION = QUESTIONS["q6"]["question"]  # the spec's q9: "Is foo still verified ... prod?"


class AnswerOnlyClient(FakeJsonClient):
    """Answers the answer prompt (its schema has answer_value); every other call fails."""

    def __init__(self, answer: Any = None, exc: Exception | None = None) -> None:
        super().__init__(answer, exc)
        self.answer_calls: list[tuple[str, str, dict[str, Any]]] = []

    async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        if "answer_value" not in schema.get("properties", {}):
            raise RuntimeError("parser call refused: the regex fallback parses the question")
        self.answer_calls.append((system, user, schema))
        return await super().generate_json(system, user, schema)


def _reply(
    value: str | None, text: str, citations: list[str], caveats: list[str] | None = None
) -> dict[str, Any]:
    return {
        "answer_value": value,
        "answer_text": text,
        "citations": citations,
        "caveats": caveats or [],
    }


@pytest.fixture(scope="module")
def api(neo4j_conn: dict[str, str]) -> Iterator[TestClient]:
    _replay(neo4j_conn)
    app = create_app(clock=FixedClock(NOW), embed=HashEmbedder(), llm=AnswerOnlyClient())
    with TestClient(app) as c:
        yield c


def _use(api: TestClient, llm: AnswerOnlyClient | None) -> None:
    api.app.state.llm = llm  # type: ignore[attr-defined]


def _search(api: TestClient, query: str, **body: Any) -> SearchResult:
    r = api.post("/memory/search", json={"query": query, **body})
    assert r.status_code == 200, r.text
    return SearchResult.model_validate(r.json())


def _history(api: TestClient, **params: str) -> list[ExplainResult]:
    r = api.get("/memory/history", params={**PRED, **params})
    assert r.status_code == 200, r.text
    return [ExplainResult.model_validate(x) for x in r.json()]


def _prod_ids(api: TestClient) -> dict[str, str]:
    """value_norm -> fact id for the prod Python facts that are current or refined."""
    return {
        h.fact.value_norm: h.fact.id
        for h in _history(api, context="prod")
        if h.fact.status in ("current", "refined")
    }


def _explain(api: TestClient, fact_id: str) -> ExplainResult:
    r = api.get("/memory/explain", params={"fact_id": fact_id})
    assert r.status_code == 200, r.text
    return ExplainResult.model_validate(r.json())


# ---------- API-SEARCH-ENDPOINT / ANS-Q1-CITED-ANSWER ----------

Q1 = QUESTIONS["q1"]["question"]
Q1_REPLY = _reply("3.12.4", "payments-api runs Python 3.12.4 in prod [F1]", ["F1"])


@pytest.mark.integration
@pytest.mark.case("ANS-Q1-CITED-ANSWER")
def test_q1_answer_value_is_3_12_4_cited_by_the_id_of_the_3_12_4_fact(api: TestClient) -> None:
    _use(api, AnswerOnlyClient(Q1_REPLY))
    res = _search(api, Q1)
    want = _prod_ids(api)["3.12.4"]
    assert res.answer is not None
    assert res.answer.answer_value == "3.12.4"
    assert res.answer.citations == [want], "the citation must be the id of the 3.12.4 fact"


@pytest.mark.integration
@pytest.mark.case("API-SEARCH-ENDPOINT")
def test_search_returns_ranked_facts_at_the_app_clock_and_one_answer_prompt(
    api: TestClient,
) -> None:
    llm = AnswerOnlyClient(Q1_REPLY)
    _use(api, llm)
    res = _search(api, Q1)
    assert res.facts[0].fact.value_norm == "3.12.4", "ranked facts come back with the answer"
    assert res.as_of == NOW, "as_of defaults to the app's clock"
    assert len(llm.answer_calls) == 1, "one answer call per search"
    assert "[F1] payments-api · runs_python = 3.12.4 · prod" in llm.answer_calls[0][1]


@pytest.mark.integration
@pytest.mark.case("API-SEARCH-ENDPOINT")
def test_search_honours_an_explicit_as_of_and_answers_from_that_date(api: TestClient) -> None:
    llm = AnswerOnlyClient(_reply("3.11", "Python 3.11 [F1]", ["F1"]))
    _use(api, llm)
    res = _search(api, "What Python did payments-api prod run?", as_of="2026-02-17T00:00:00Z")
    ids = {h.fact.id: h.fact.value_norm for h in _history(api, context="prod")}
    assert res.answer is not None
    assert [ids[c] for c in res.answer.citations] == ["3.11"], "valid time picks the 17 Feb fact"


@pytest.mark.integration
@pytest.mark.case("ANS-LLM-FAILURE-FALLBACK")
def test_search_without_a_query_llm_still_answers_from_the_top_fact(api: TestClient) -> None:
    _use(api, None)
    res = _search(api, Q1)
    assert res.answer is not None
    assert res.answer.answer_value == "3.12.4"
    assert res.answer.citations == [_prod_ids(api)["3.12.4"]]


@pytest.mark.integration
@pytest.mark.case("ANS-LLM-FAILURE-FALLBACK")
def test_search_with_a_raising_llm_still_answers_from_the_top_fact(api: TestClient) -> None:
    _use(api, AnswerOnlyClient(exc=RuntimeError("quota")))
    res = _search(api, Q1)
    assert res.answer is not None and res.answer.answer_value == "3.12.4"


# ---------- API-SEARCH-NO-ANSWER-WHEN-DISABLED ----------


@pytest.mark.integration
@pytest.mark.case("API-SEARCH-NO-ANSWER-WHEN-DISABLED")
def test_answer_false_returns_facts_but_no_answer_and_no_answer_call(api: TestClient) -> None:
    llm = AnswerOnlyClient(Q1_REPLY)
    _use(api, llm)
    res = _search(api, Q1, answer=False)
    assert res.answer is None
    assert res.facts, "the facts are still returned"
    assert llm.answer_calls == [], "no answer is computed unless asked for"


@pytest.mark.integration
@pytest.mark.case("API-SEARCH-NO-ANSWER-WHEN-DISABLED")
def test_the_answer_is_on_by_default(api: TestClient) -> None:
    _use(api, AnswerOnlyClient(Q1_REPLY))
    assert _search(api, Q1).answer is not None


# ---------- ANS-Q9-NEEDS-REVIEW-CAVEAT / ANS-NEEDS-REVIEW-REASON ----------

FOO_REPLY = _reply("foo", "foo was verified [F1]", ["F1"])  # the model forgot the caveat


@pytest.mark.integration
@pytest.mark.case("ANS-Q9-NEEDS-REVIEW-CAVEAT")
def test_q9_foo_is_needs_review_and_the_answer_carries_a_may_be_outdated_caveat(
    api: TestClient,
) -> None:
    _use(api, AnswerOnlyClient(FOO_REPLY))
    res = _search(api, FOO_QUESTION)
    assert res.facts[0].fact.value_norm == "foo" and "needs_review" in res.facts[0].flags
    assert res.answer is not None
    assert any("may be outdated" in c for c in res.answer.caveats), (
        "a needs_review fact must never be answered without its caveat"
    )


@pytest.mark.integration
@pytest.mark.case("ANS-NEEDS-REVIEW-REASON")
def test_q9_caveat_names_the_dependency_that_is_no_longer_current(api: TestClient) -> None:
    _use(api, AnswerOnlyClient(FOO_REPLY))
    res = _search(api, FOO_QUESTION)
    assert res.answer is not None
    assert res.answer.caveats == ["may be outdated: payments-api runs_python 3.10 (historical)"]


# ---------- ANS-GOLDEN-MULTI-CONTEXT ----------


class StagingFirstClient(AnswerOnlyClient):
    """A model that leads with the staging value: it finds the staging line in the prompt."""

    async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        if "answer_value" in schema.get("properties", {}):
            m = re.search(r"^\[(F\d+)\] .* · staging · ", user, re.MULTILINE)
            p = re.search(r"^\[(F\d+)\] .* · prod · ", user, re.MULTILINE)
            assert m and p, "premise: the prompt holds a staging and a prod fact"
            self.answer = _reply("3.13", f"It runs 3.13 [{m[1]}] and 3.12.4 [{p[1]}]", [m[1], p[1]])
        return await super().generate_json(system, user, schema)


@pytest.mark.integration
@pytest.mark.case("ANS-GOLDEN-MULTI-CONTEXT")
def test_with_no_context_named_the_answer_is_the_prod_value_even_if_the_model_led_with_staging(
    api: TestClient,
) -> None:
    llm = StagingFirstClient()
    _use(api, llm)
    res = _search(api, "What Python version does payments-api run?")
    assert res.parsed.context is None, "premise: no context in the question"
    assert res.answer is not None
    assert res.answer.answer_value == "3.12.4", "prod/global leads when no context is named"
    assert _prod_ids(api)["3.12.4"] in res.answer.citations


@pytest.mark.integration
@pytest.mark.case("ANS-GOLDEN-MULTI-CONTEXT")
def test_the_prompt_numbers_the_prod_fact_f1(api: TestClient) -> None:
    llm = StagingFirstClient()
    _use(api, llm)
    _search(api, "What Python version does payments-api run?")
    user = llm.answer_calls[0][1]
    assert "[F1] payments-api · runs_python = 3.12.4 · prod" in user
    assert re.search(r"^\[F\d+\] .* = 3\.13 · staging", user, re.MULTILINE), "staging is listed"


@pytest.mark.integration
@pytest.mark.case("ANS-GOLDEN-MULTI-CONTEXT")
def test_the_text_labels_the_staging_value_separately(api: TestClient) -> None:
    _use(api, StagingFirstClient())
    res = _search(api, "What Python version does payments-api run?")
    assert res.answer is not None
    assert "staging: 3.13" in res.answer.answer_text, "the staging value must be labelled"


# ---------- API-HISTORY-ORDER / API-HISTORY-CONTEXT-FILTER ----------


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-ORDER")
def test_history_lists_every_prod_version_in_valid_from_then_recorded_at_order(
    api: TestClient,
) -> None:
    got = [(h.fact.value_norm, h.fact.status) for h in _history(api, context="prod")]
    assert got == [
        ("3.10", "historical"),  # 2026-01-05
        ("3.11", "historical"),  # 2026-02-15
        ("3.10", "historical"),  # 2026-02-20, the split copy
        ("3.12", "refined"),  # 2026-03-02, recorded 03-02
        ("3.12.4", "current"),  # 2026-03-02, recorded 03-12
        ("3.10", "rejected"),  # 2026-03-10, the intern
    ]


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-ORDER")
def test_every_version_carries_its_decisions_in_creation_order(api: TestClient) -> None:
    for h in _history(api, context="prod"):
        label = f"{h.fact.value_norm}@{h.fact.valid_from:%Y-%m-%d}"
        assert h.decisions, f"{label}: a fact exists because a decision made it"
        keys = [(d.created_at, d.seq) for d in h.decisions]
        assert keys == sorted(keys), f"{label}: decisions sorted by (created_at, seq)"


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-ORDER")
def test_history_items_are_full_explain_results_with_sources(api: TestClient) -> None:
    first = _history(api, context="prod")[0]
    assert [s.source_name for s in first.sources] == ["payments-runbook"]
    assert 0 < first.effective_confidence <= first.fact.confidence


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-CONTEXT-FILTER")
def test_history_without_a_context_includes_staging_and_with_one_only_that_context(
    api: TestClient,
) -> None:
    assert {h.fact.context for h in _history(api)} == {"prod", "staging"}
    assert [h.fact.value_norm for h in _history(api, context="staging")] == ["3.13"]
    assert {h.fact.context for h in _history(api, context="prod")} == {"prod"}


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-CONTEXT-FILTER")
def test_history_matches_the_entity_by_its_normalised_name(api: TestClient) -> None:
    got = _history(api, entity="  Payments-API ", context="staging")
    assert [h.fact.value_norm for h in got] == ["3.13"]


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-UNKNOWN-ENTITY-404")
def test_history_of_an_unknown_entity_is_404_not_an_empty_list(api: TestClient) -> None:
    r = api.get("/memory/history", params={**PRED, "entity": "no-such-service"})
    assert r.status_code == 404, "a typo in the entity must not look like 'no history'"
    assert "no-such-service" in r.text


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-UNKNOWN-ENTITY-404")
def test_history_of_a_known_entity_with_no_such_fact_is_still_an_empty_list(
    api: TestClient,
) -> None:
    r = api.get("/memory/history", params={"entity": "payments-api", "predicate": "owner_team"})
    assert r.status_code == 200 and r.json() == [], "the entity exists; it just has no such fact"


@pytest.mark.integration
@pytest.mark.case("API-HISTORY-UNKNOWN-ENTITY-404")
def test_history_finds_an_entity_by_alias_after_normalising_the_name(api: TestClient) -> None:
    assert _history(api, entity="  PAYMENTS-API  ", context="prod"), "same normalising as before"


# ---------- API-EXPLAIN-COMPLETE / API-EXPLAIN-UNKNOWN-404 ----------
# The seed gives 3.12.4 only the health-check source; ops-chat and deploy-bot (deploy_log) back
# the 3.12 it refines. "Sources from deploy_log, ops_chat, health_check" is read as the union
# over the fact and the facts it replaced.


@pytest.mark.integration
@pytest.mark.case("API-EXPLAIN-COMPLETE")
def test_explain_3_12_4_lists_its_source_and_replaced_3_12_with_the_deploy_and_ops_sources(
    api: TestClient,
) -> None:
    ex = _explain(api, _prod_ids(api)["3.12.4"])
    assert ex.fact.value_norm == "3.12.4"
    assert {s.source_type for s in ex.sources} == {"health_check"}
    refined = next(f for f in ex.replaced if f.value_norm == "3.12")
    behind = _explain(api, refined.id).sources
    assert {s.source_type for s in ex.sources + behind} == {
        "deploy_log",
        "ops_chat",
        "health_check",
    }


@pytest.mark.integration
@pytest.mark.case("API-EXPLAIN-COMPLETE")
def test_explain_3_12_4_replaced_includes_3_12_and_rivals_are_empty(api: TestClient) -> None:
    ex = _explain(api, _prod_ids(api)["3.12.4"])
    assert "3.12" in {f.value_norm for f in ex.replaced}, "3.12.4 REFINES 3.12"
    assert ex.rivals == [], "3.12.4 was never disputed"
    assert ex.depends_on == [] and ex.dependents == []


@pytest.mark.integration
@pytest.mark.case("API-EXPLAIN-COMPLETE")
def test_explain_includes_the_decisions_that_touched_the_fact_in_order(api: TestClient) -> None:
    ex = _explain(api, _prod_ids(api)["3.12.4"])
    assert ex.decisions, "the decision that created 3.12.4 must be listed"
    assert ex.fact.id in {d.new_fact_id for d in ex.decisions}
    keys = [(d.created_at, d.seq) for d in ex.decisions]
    assert keys == sorted(keys)


@pytest.mark.integration
@pytest.mark.case("API-EXPLAIN-COMPLETE")
def test_explain_of_the_postgres_16_lists_the_rejected_15_as_its_rival(api: TestClient) -> None:
    r = api.get("/memory/history", params={"entity": "payments-api", "predicate": "runs_postgres"})
    by_value = {x["fact"]["value_norm"]: x["fact"]["id"] for x in r.json()}
    ex = _explain(api, by_value["16"])
    assert [f.value_norm for f in ex.rivals] == ["15"], "CONFLICTS_WITH is read both ways"


@pytest.mark.integration
@pytest.mark.case("API-EXPLAIN-COMPLETE")
def test_explain_of_foo_lists_the_3_10_it_depends_on_and_3_10_lists_foo_as_dependent(
    api: TestClient,
) -> None:
    r = api.get(
        "/memory/history", params={"entity": "payments-api", "predicate": "verified_compatible"}
    )
    foo = _explain(api, r.json()[0]["fact"]["id"])
    assert foo.fact.needs_review is True
    assert [f.value_norm for f in foo.depends_on] == ["3.10"]
    base = _explain(api, foo.depends_on[0].id)
    assert [f.value_norm for f in base.dependents] == ["foo"]


@pytest.mark.integration
@pytest.mark.case("API-EXPLAIN-UNKNOWN-404")
def test_explain_of_an_unknown_fact_id_is_404(api: TestClient) -> None:
    r = api.get("/memory/explain", params={"fact_id": "f-does-not-exist"})
    assert r.status_code == 404
