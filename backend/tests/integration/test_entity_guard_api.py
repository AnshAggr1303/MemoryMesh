"""Task 7.1: the entity guard through POST /memory/search on the golden graph (only
payments-api exists there, so billing-api is unknown). Fakes only."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_answer_api import AnswerOnlyClient
from test_retrieve import NOW, _replay

from app.clock import FixedClock
from app.main import create_app
from app.models import SearchResult
from fakes import HashEmbedder

WRONG = {
    "answer_value": "3.12.4",
    "answer_text": "billing-api runs Python 3.12.4 [F1]",
    "citations": ["F1"],
    "caveats": [],
}


@pytest.fixture(scope="module")
def api(neo4j_conn: dict[str, str]) -> Iterator[TestClient]:
    _replay(neo4j_conn)
    app = create_app(clock=FixedClock(NOW), embed=HashEmbedder(), llm=AnswerOnlyClient(WRONG))
    with TestClient(app) as c:
        yield c


def _search(api: TestClient, query: str, **body: Any) -> SearchResult:
    r = api.post("/memory/search", json={"query": query, **body})
    assert r.status_code == 200, r.text
    return SearchResult.model_validate(r.json())


@pytest.mark.integration
@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_a_question_about_an_unknown_service_gets_a_null_answer_with_no_citations(
    api: TestClient,
) -> None:
    llm = AnswerOnlyClient(WRONG)
    api.app.state.llm = llm  # type: ignore[attr-defined]
    res = _search(api, "what Python does billing-api run?")
    assert res.answer is not None
    assert res.answer.answer_value is None, "guard: billing-api is not in the graph"
    assert res.answer.citations == []
    assert "no information about billing-api" in res.answer.answer_text.lower()
    assert llm.answer_calls == [], "guard: the model must not be asked"


@pytest.mark.integration
@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_search_result_unknown_entities_is_billing_api(api: TestClient) -> None:
    api.app.state.llm = AnswerOnlyClient(WRONG)  # type: ignore[attr-defined]
    res = _search(api, "what Python does billing-api run?")
    assert res.unknown_entities == ["billing-api"]


@pytest.mark.integration
@pytest.mark.case("READ-ENTITY-GUARD-UNKNOWN")
def test_a_known_service_has_no_unknown_entities_and_still_answers(api: TestClient) -> None:
    api.app.state.llm = AnswerOnlyClient(WRONG)  # type: ignore[attr-defined]
    res = _search(api, "What Python does payments-api run in prod?")
    assert res.unknown_entities == []
    assert res.answer is not None and res.answer.answer_value == "3.12.4"
