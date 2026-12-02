"""Task 4.1: as-of, status, context and transaction-time filters on small hand-built graphs.

Each test wipes and builds its own graph (seed_base), so these live apart from the golden-graph
questions in test_retrieve.py, whose module-scoped replay must not be wiped mid-module.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from flow import Flow, new_script, rows

from app.main import create_app
from app.models import Fact, FactStatus, SearchQuery, SearchResult
from app.read.search import search
from app.registry import load_registry
from factories import claim, fact, utc
from fakes import HashEmbedder

REGISTRY = load_registry()
NOW = utc(2026, 4, 1)
QUESTION = "What Python does payments-api run?"
Run = Callable[..., Any]
Seed = Callable[..., None]


def _f(fid: str, value: str, context: str = "prod", **kw: Any) -> Fact:
    """A payments-api runs_python fact valid from 2026-03-02, open unless valid_to is given."""
    base: dict[str, Any] = {
        "id": fid,
        "value": f"Python {value}",
        "value_norm": value,
        "context": context,
        "text": f"payments-api runs_python {value} ({context})",
    }
    return fact(**{**base, **kw})


def _search(run_db: Run, question: str = QUESTION, **kw: Any) -> SearchResult:
    q = SearchQuery(query=question, answer=False, **kw)
    return run_db(lambda driver: search(driver, REGISTRY, q, NOW, embed=None, client=None))


def _ids(res: SearchResult) -> list[str]:
    return [s.fact.id for s in res.facts]


# ---------- READ-GLOBAL-FALLBACK ----------


@pytest.mark.integration
@pytest.mark.case("READ-GLOBAL-FALLBACK")
def test_prod_search_returns_only_the_prod_fact_when_a_global_one_shares_its_key(
    seed_base: Seed, run_db: Run
) -> None:
    seed_base(facts=[_f("g", "3.10", "global"), _f("p", "3.12", "prod")])
    res = _search(run_db, context="prod", as_of=utc(2026, 3, 10))
    assert _ids(res) == ["p"], "a context-specific fact must shadow the global one"


@pytest.mark.integration
@pytest.mark.case("READ-GLOBAL-FALLBACK")
def test_prod_search_falls_back_to_the_global_fact_when_there_is_no_prod_fact(
    seed_base: Seed, run_db: Run
) -> None:
    seed_base(facts=[_f("g", "3.10", "global"), _f("s", "3.13", "staging")])
    res = _search(run_db, context="prod", as_of=utc(2026, 3, 10))
    assert _ids(res) == ["g"], "global applies everywhere; staging must not leak into prod"


# ---------- READ-STATUS-FILTER ----------


def _status_graph(seed_base: Seed) -> None:
    seed_base(
        facts=[
            _f("cur", "3.12.4"),
            _f("dis", "3.11", status=FactStatus.disputed),
            _f("rej", "3.10", status=FactStatus.rejected),
            _f("ref", "3.12", status=FactStatus.refined),
            _f("stl", "3.9", status=FactStatus.stale),
        ]
    )


@pytest.mark.integration
@pytest.mark.case("READ-STATUS-FILTER")
def test_rejected_refined_and_stale_facts_are_not_returned_by_default(
    seed_base: Seed, run_db: Run
) -> None:
    _status_graph(seed_base)
    res = _search(run_db, as_of=utc(2026, 3, 10))
    assert sorted(_ids(res)) == ["cur", "dis"], "only current/historical/disputed may come back"


@pytest.mark.integration
@pytest.mark.case("READ-STATUS-FILTER")
def test_stale_facts_come_back_only_with_include_stale(seed_base: Seed, run_db: Run) -> None:
    _status_graph(seed_base)
    res = _search(run_db, as_of=utc(2026, 3, 10), include_stale=True)
    assert sorted(_ids(res)) == ["cur", "dis", "stl"], "include_stale adds stale, never rejected"


@pytest.mark.integration
@pytest.mark.case("READ-STATUS-FILTER")
def test_a_historical_fact_is_returned_for_a_date_inside_its_interval(
    seed_base: Seed, run_db: Run
) -> None:
    seed_base(facts=[_f("old", "3.10", valid_from=utc(2026, 1, 5), valid_to=utc(2026, 2, 15))])
    res = _search(run_db, as_of=utc(2026, 2, 1))
    assert _ids(res) == ["old"], "time does the filtering, not the historical label"


# ---------- READ-ASOF-BOUNDARY-EXCLUSIVE ----------


@pytest.mark.integration
@pytest.mark.case("READ-ASOF-BOUNDARY-EXCLUSIVE")
@pytest.mark.parametrize(
    ("as_of", "want"),
    [
        (utc(2026, 1, 5), ["old"]),  # valid_from is inclusive
        (utc(2026, 2, 14), ["old"]),
        (utc(2026, 2, 15), ["new"]),  # valid_to is exclusive: the old fact is gone at its end
        (utc(2026, 2, 16), ["new"]),
    ],
)
def test_as_of_at_valid_from_includes_and_at_valid_to_excludes(
    seed_base: Seed, run_db: Run, as_of: datetime, want: list[str]
) -> None:
    seed_base(
        facts=[
            _f("old", "3.10", valid_from=utc(2026, 1, 5), valid_to=utc(2026, 2, 15)),
            _f("new", "3.11", valid_from=utc(2026, 2, 15)),
        ]
    )
    assert _ids(_search(run_db, as_of=as_of)) == want


@pytest.mark.integration
@pytest.mark.case("READ-ASOF-BOUNDARY-EXCLUSIVE")
def test_as_of_before_every_valid_from_returns_nothing(seed_base: Seed, run_db: Run) -> None:
    seed_base(facts=[_f("only", "3.10", valid_from=utc(2026, 1, 5))])
    assert _ids(_search(run_db, as_of=utc(2026, 1, 4))) == []


# ---------- READ-KNOWN-AT-FILTER ----------


@pytest.mark.integration
@pytest.mark.case("READ-KNOWN-AT-FILTER")
def test_known_at_before_recorded_at_hides_the_fact(seed_base: Seed, run_db: Run) -> None:
    seed_base(facts=[_f("late", "3.12", recorded_at=utc(2026, 3, 10))])
    res = _search(run_db, as_of=utc(2026, 3, 20), known_at=utc(2026, 3, 5))
    assert _ids(res) == [], "a fact recorded Mar 10 was not known on Mar 5"


@pytest.mark.integration
@pytest.mark.case("READ-KNOWN-AT-FILTER")
def test_known_at_equal_to_recorded_at_shows_the_fact(seed_base: Seed, run_db: Run) -> None:
    seed_base(facts=[_f("late", "3.12", recorded_at=utc(2026, 3, 10))])
    res = _search(run_db, as_of=utc(2026, 3, 20), known_at=utc(2026, 3, 10))
    assert _ids(res) == ["late"]


@pytest.mark.integration
@pytest.mark.case("READ-KNOWN-AT-FILTER")
def test_without_known_at_a_late_recorded_fact_is_visible(seed_base: Seed, run_db: Run) -> None:
    seed_base(facts=[_f("late", "3.12", recorded_at=utc(2026, 3, 10))])
    assert _ids(_search(run_db, as_of=utc(2026, 3, 20))) == ["late"]


@pytest.mark.integration
@pytest.mark.case("READ-KNOWN-AT-FILTER")
@pytest.mark.parametrize(
    ("known_at", "want"),
    [(utc(2026, 3, 15), ["r"]), (utc(2026, 3, 20), []), (utc(2026, 3, 25), [])],
)
def test_known_at_at_or_after_retracted_at_hides_the_fact(
    seed_base: Seed, run_db: Run, known_at: datetime, want: list[str]
) -> None:
    seed_base(facts=[_f("r", "3.12", retracted_at=utc(2026, 3, 20))])
    assert _ids(_search(run_db, as_of=utc(2026, 3, 10), known_at=known_at)) == want


# ---------- READ-EXPLICIT-BEATS-PARSED ----------

_PARSED_QUESTION = "What Python did payments-api run on 17 Feb 2026 in prod?"


def _timeline(seed_base: Seed) -> None:
    seed_base(
        facts=[
            _f("p310", "3.10", "prod", valid_from=utc(2026, 1, 5), valid_to=utc(2026, 3, 2)),
            _f("p312", "3.12", "prod", valid_from=utc(2026, 3, 2)),
            _f("s313", "3.13", "staging", valid_from=utc(2026, 3, 5)),
        ]
    )


@pytest.mark.integration
@pytest.mark.case("READ-EXPLICIT-BEATS-PARSED")
def test_parser_supplies_as_of_and_context_when_the_request_has_none(
    seed_base: Seed, run_db: Run
) -> None:
    _timeline(seed_base)
    res = _search(run_db, _PARSED_QUESTION)
    assert res.as_of == utc(2026, 2, 17) and res.parsed.context == "prod"
    assert _ids(res)[0] == "p310", "control: the date and environment in the question are used"


@pytest.mark.integration
@pytest.mark.case("READ-EXPLICIT-BEATS-PARSED")
def test_request_as_of_and_context_override_what_the_question_says(
    seed_base: Seed, run_db: Run
) -> None:
    _timeline(seed_base)
    res = _search(run_db, _PARSED_QUESTION, as_of=utc(2026, 3, 10), context="staging")
    assert _ids(res)[0] == "s313", "the UI slider's as_of and context must beat the parser"


@pytest.mark.integration
@pytest.mark.case("READ-EXPLICIT-BEATS-PARSED")
def test_result_reports_the_as_of_and_context_actually_used(seed_base: Seed, run_db: Run) -> None:
    _timeline(seed_base)
    res = _search(run_db, _PARSED_QUESTION, as_of=utc(2026, 3, 10), context="staging")
    assert (res.as_of, res.parsed.as_of, res.parsed.context) == (
        utc(2026, 3, 10), utc(2026, 3, 10), "staging",
    )  # fmt: skip


@pytest.mark.integration
@pytest.mark.case("READ-EXPLICIT-BEATS-PARSED")
def test_answer_is_none_in_task_4_1(seed_base: Seed, run_db: Run) -> None:
    _timeline(seed_base)
    assert _search(run_db, _PARSED_QUESTION).answer is None, "answers arrive in task 4.2"


@pytest.mark.integration
@pytest.mark.case("READ-STATUS-FILTER")
def test_top_k_truncates_the_ranked_list(seed_base: Seed, run_db: Run) -> None:
    seed_base(facts=[_f(f"f{i}", f"3.{i}") for i in range(5)])
    assert len(_search(run_db, as_of=utc(2026, 3, 10), top_k=2).facts) == 2


# ---------- READ-EMBED-FAILURE-STILL-FINDS-FACT (graph without embeddings) ----------


@pytest.mark.integration
@pytest.mark.case("READ-EMBED-FAILURE-STILL-FINDS-FACT")
def test_facts_without_embeddings_are_still_found_when_an_embedder_is_given(
    seed_base: Seed, run_db: Run
) -> None:
    seed_base(facts=[_f("p", "3.12")])
    q = SearchQuery(query=QUESTION, as_of=utc(2026, 3, 10), answer=False)
    res = run_db(lambda d: search(d, REGISTRY, q, NOW, embed=HashEmbedder(), client=None))
    assert _ids(res) == ["p"], "missing fact embeddings only empty the vector list"


# ---------- READ-FACT-EMBEDDED-AFTER-WRITE ----------


async def _fact_rows(driver: Any) -> list[dict[str, Any]]:
    got = await rows(driver, "MATCH (f:Fact) RETURN f.text AS t, size(f.embedding) AS n")
    return got


@pytest.mark.integration
@pytest.mark.case("READ-FACT-EMBEDDED-AFTER-WRITE")
def test_created_fact_gets_a_768_dim_embedding_of_its_text(clean_graph: None, run_db: Run) -> None:
    embed = HashEmbedder()
    ext, script = new_script()
    with TestClient(create_app(extractor=ext, embed=embed)) as c:
        Flow(c, script).add("deploy_log", utc(2026, 3, 2), [claim("3.12.4")])
    got = run_db(_fact_rows)
    assert [r["n"] for r in got] == [768], "the created fact must carry a 768-dim embedding"
    assert got[0]["t"] in embed.calls, "the embedded string must be the fact's own text"


@pytest.mark.integration
@pytest.mark.case("READ-FACT-EMBEDDED-AFTER-WRITE")
def test_a_failing_embedder_does_not_fail_the_episode_and_leaves_the_fact_unembedded(
    clean_graph: None, run_db: Run
) -> None:
    # Fails only on fact text (it names the predicate), so entity resolution still works.
    embed = HashEmbedder(fail_on="runs_python")
    ext, script = new_script()
    with TestClient(create_app(extractor=ext, embed=embed)) as c:
        out = Flow(c, script).add("deploy_log", utc(2026, 3, 2), [claim("3.12.4")])
    assert out["status"] == "done", "an embed failure must never fail the episode"
    got = run_db(_fact_rows)
    assert [r["n"] for r in got] == [None], "the fact exists, just without an embedding"


# ---------- READ-DISPUTED-RETURNED-WITH-STATUS ----------


@pytest.mark.integration
@pytest.mark.case("READ-DISPUTED-RETURNED-WITH-STATUS")
def test_a_disputed_fact_comes_back_flagged_and_below_an_equal_current_one(
    seed_base: Seed, run_db: Run
) -> None:
    seed_base(
        facts=[
            _f("cur", "3.12.4", confidence=0.8, valid_to=utc(2026, 5, 1)),
            _f("dis", "3.11", confidence=0.8, valid_to=utc(2026, 5, 1), status=FactStatus.disputed),
        ]
    )
    res = _search(run_db, as_of=utc(2026, 3, 10))
    by_id = {s.fact.id: s for s in res.facts}
    assert by_id["dis"].fact.status is FactStatus.disputed, "the status travels with the fact"
    assert "disputed" in by_id["dis"].flags and "disputed" not in by_id["cur"].flags
    assert by_id["dis"].score == pytest.approx(0.9 * by_id["cur"].score), "x0.9, not hidden"
    assert _ids(res) == ["cur", "dis"]


# ---------- READ-CEFF-AT-AS-OF ----------


@pytest.mark.integration
@pytest.mark.case("READ-CEFF-AT-AS-OF")
@pytest.mark.parametrize(("as_of", "want"), [(utc(2026, 1, 1), 0.8), (utc(2026, 4, 1), 0.4)])
def test_effective_confidence_is_decayed_to_as_of_not_to_now(
    seed_base: Seed, run_db: Run, as_of: datetime, want: float
) -> None:
    # Open fact, runs_python half-life 90 d, confirmed 2026-01-01; "now" (NOW) is 2026-04-01.
    seed_base(facts=[_f("a", "3.12", confidence=0.8, last_confirmed_at=utc(2026, 1, 1))])
    res = _search(run_db, as_of=as_of)
    assert res.facts[0].effective_confidence == pytest.approx(want, abs=0.005)
