"""Task 4.4: the eval harness end to end on a tiny generated world. Neo4j, no network, no LLM."""

import re
from collections import Counter
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401
import pytest
from eval_helpers import CountingTransport
from gen_helpers import tiny_world
from harness import main  # type: ignore[import-not-found]


def _run(tmp: Path, transport: CountingTransport, name: str) -> tuple[int, str]:
    out = tmp / f"{name}" / "results_generated.md"
    code = main(
        ["--set", "generated", "--gen-dir", str(tiny_world().dir),
         "--cache", str(tmp / "cache.jsonl"), "--out", str(out)],
        transport=transport,
    )  # fmt: skip
    return code, out.read_text() if out.exists() else ""


@pytest.fixture(scope="module")
def twice(
    neo4j_conn: dict[str, str], tmp_path_factory: pytest.TempPathFactory
) -> dict[str, object]:
    tmp = tmp_path_factory.mktemp("gen-eval")
    t1, t2 = CountingTransport(), CountingTransport()
    c1, x1 = _run(tmp, t1, "first")
    c2, x2 = _run(tmp, t2, "second")
    return {"codes": (c1, c2), "texts": (x1, x2), "transports": (t1, t2)}


@pytest.mark.integration
@pytest.mark.case("GEN-HARNESS-RUNS")
def test_the_generated_run_succeeds_and_writes_results_generated_md(twice: dict[str, Any]) -> None:
    assert twice["codes"] == (0, 0)
    assert twice["texts"][0].startswith("# Eval results"), "the results file was written"


@pytest.mark.integration
@pytest.mark.case("GEN-HARNESS-RUNS")
def test_the_results_have_a_planted_decisions_line_per_planted_kind(twice: dict[str, Any]) -> None:
    text = twice["texts"][0]
    assert re.search(r"^#+ .*Planted decisions", text, re.M), "a Planted decisions section"
    kinds = Counter(lab["planted"] for lab in tiny_world().labels.values())
    for kind, n in kinds.items():
        m = re.search(rf"\*\*{kind}\*\*: matched (\d+)/(\d+)", text)
        assert m, f"no 'matched a/b' line for planted kind {kind}"
        assert int(m[2]) == n and int(m[1]) <= n, f"{kind}: denominator is the planted episodes"


@pytest.mark.integration
@pytest.mark.case("GEN-HARNESS-RUNS")
def test_the_planted_decisions_section_has_an_overall_line_over_every_episode(
    twice: dict[str, Any],
) -> None:
    m = re.search(r"\*\*overall\*\*: matched (\d+)/(\d+)", twice["texts"][0])
    assert m, "no overall 'matched a/b' line in the Planted decisions section"
    assert int(m[2]) == len(tiny_world().labels) and int(m[1]) <= int(m[2])


@pytest.mark.integration
@pytest.mark.case("GEN-HARNESS-RUNS")
def test_the_results_have_a_totals_line_for_each_category_present(twice: dict[str, Any]) -> None:
    text = twice["texts"][0]
    per = Counter(q["category"] for q in tiny_world().questions)
    assert per, "the tiny world has questions"
    for cat, n in per.items():
        pattern = rf"\*\*{cat}\*\*: MemoryMesh \d+/{n} · baseline \d+/{n} · errored 0/0"
        assert re.search(pattern, text), f"no totals line for {cat} with {n} questions"
    n_all = sum(per.values())
    assert re.search(rf"\*\*overall\*\*: MemoryMesh \d+/{n_all} · baseline \d+/{n_all}", text)


@pytest.mark.integration
@pytest.mark.case("GEN-HARNESS-RUNS")
def test_a_second_run_on_the_same_cache_makes_no_transport_calls(twice: dict[str, Any]) -> None:
    t1, t2 = twice["transports"]
    assert t1.calls > 0, "test setup: the first run must use the transport"
    assert t2.calls == 0, "ingestion, retrieval, answers and baseline must all replay from cache"
    assert twice["texts"][0] == twice["texts"][1], "same cache, byte-identical results"
