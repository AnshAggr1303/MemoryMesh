"""Task 4.3: the eval CLI end to end on the seed graph (`--ingest seed`). Neo4j, no network.

The graph is built from the hand-checked claims; every LLM call goes to a counting fake
transport behind the real LLMClient and its disk cache, so reruns are free and identical.
"""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401
import pytest
from eval_helpers import CATEGORIES, OK, WARN, CountingTransport
from harness import main  # type: ignore[import-not-found]

COLUMNS = "| # | Category | Question | Expected | MemoryMesh | Baseline | MemoryMesh pass | Baseline pass |"  # noqa: E501
SIZES = {"current": 2, "as-of": 5, "context": 3, "conflict": 3, "dependency": 3}


def _run(tmp: Path, transport: CountingTransport, name: str = "run") -> tuple[int, str]:
    out = tmp / f"{name}.md"
    code = main(
        [
            "--set",
            "seed",
            "--ingest",
            "seed",
            "--cache",
            str(tmp / "cache.jsonl"),
            "--out",
            str(out),
        ],  # fmt: skip
        transport=transport,
    )
    return code, out.read_text() if out.exists() else ""


@pytest.fixture(scope="module")
def twice(
    neo4j_conn: dict[str, str], tmp_path_factory: pytest.TempPathFactory
) -> Iterator[dict[str, Any]]:
    """Two runs on one cache file; the second uses a brand-new transport and client."""
    tmp = tmp_path_factory.mktemp("eval")
    t1, t2 = CountingTransport(), CountingTransport()
    code1, text1 = _run(tmp, t1, "first")
    code2, text2 = _run(tmp, t2, "second")
    yield {"codes": (code1, code2), "texts": (text1, text2), "transports": (t1, t2)}


def _rows(text: str) -> dict[str, list[str]]:
    out = {}
    for line in text.splitlines():
        if re.match(r"\| q\d+ \|", line):
            cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
            out[cells[0]] = cells
    return out


@pytest.mark.integration
@pytest.mark.case("EVAL-REPORT-WRITTEN")
def test_the_seed_run_writes_a_file_with_both_system_columns(twice: dict[str, Any]) -> None:
    text = twice["texts"][0]
    assert twice["codes"][0] == 0
    assert COLUMNS in text.splitlines(), "MemoryMesh and Baseline columns in the table header"
    assert len(_rows(text)) == 16, "one row per seed question"


@pytest.mark.integration
@pytest.mark.case("EVAL-REPORT-WRITTEN")
def test_the_seed_run_has_a_totals_line_for_every_category(twice: dict[str, Any]) -> None:
    text = twice["texts"][0]
    for cat in CATEGORIES:
        n = SIZES[cat]
        pattern = rf"\*\*{cat}\*\*: MemoryMesh \d+/{n} · baseline \d+/{n} · errored 0/0"
        assert re.search(pattern, text), f"no totals line for {cat} with {n} answered questions"


@pytest.mark.integration
@pytest.mark.case("EVAL-RESULTS-FILE")
def test_the_results_file_has_the_overall_line_and_the_reproduce_command(
    twice: dict[str, Any],
) -> None:
    text = twice["texts"][0]
    assert re.search(r"\*\*overall\*\*: MemoryMesh \d+/16 · baseline \d+/16 · errored 0/0", text)
    assert "python eval/harness.py --set seed" in text
    assert re.search(r"\*\*stale-answer rate\*\*: MemoryMesh \d+/16 · baseline \d+/16", text)
    assert re.search(r"\*\*caveat recall\*\*: MemoryMesh \d+/1 · baseline \d+/1", text)


@pytest.mark.integration
@pytest.mark.case("EVAL-RESULTS-FILE")
def test_memorymesh_answers_come_from_the_ingested_graph(twice: dict[str, Any]) -> None:
    mm_value = _rows(twice["texts"][0])["q1"][4]
    assert mm_value != "null", (
        "the fake model answers with the first fact it is shown: none means an empty graph"
    )


@pytest.mark.integration
@pytest.mark.case("EVAL-REPRODUCIBLE-FROM-CACHE")
def test_a_second_run_with_a_new_client_makes_no_transport_calls(twice: dict[str, Any]) -> None:
    t1, t2 = twice["transports"]
    assert t1.calls > 0, "test setup: the first run must have used the transport"
    assert t2.calls == 0, (
        "ingestion, retrieval, answers and baseline must all replay from the cache"
    )
    assert twice["codes"] == (0, 0)


@pytest.mark.integration
@pytest.mark.case("EVAL-REPRODUCIBLE-FROM-CACHE")
def test_a_second_run_gives_identical_scores_and_a_byte_identical_results_file(
    twice: dict[str, Any],
) -> None:
    first, second = twice["texts"]
    assert first == second, "no timestamps, no ordering noise: the same cache gives the same file"


@pytest.mark.integration
@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_a_question_whose_llm_calls_fail_is_errored_in_the_file_and_the_run_still_succeeds(
    neo4j_conn: dict[str, str], tmp_path: Path
) -> None:
    transport = CountingTransport(fail_on="17 Feb 2026")  # q3 only
    code, text = _run(tmp_path, transport)
    row = _rows(text)["q3"]
    assert code == 0, "a failing question must never fail the run"
    assert row[4] == row[5] == "ERRORED", (
        "both systems are errored: neither answer is a measurement"
    )
    assert row[6] == row[7] == WARN
    assert re.search(r"\*\*as-of\*\*: MemoryMesh \d+/4 · baseline \d+/4 · errored 1/1", text), (
        "errored is reported and the as-of denominator is 5 - 1"
    )
    assert re.search(r"\*\*overall\*\*: MemoryMesh \d+/15 · baseline \d+/15 · errored 1/1", text)
    others = [c for qid, cells in _rows(text).items() if qid != "q3" for c in cells[6:]]
    assert WARN not in others and OK in others, "only the failing question is marked errored"
