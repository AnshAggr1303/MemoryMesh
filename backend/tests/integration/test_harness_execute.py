"""Task 4.4: harness.execute returns the EvalResult; main writes exactly render_results of it."""

from pathlib import Path

import evalpath  # noqa: F401
import pytest
from eval_helpers import CountingTransport
from gen_helpers import tiny_world


def _gen_args(tmp: Path, out: Path) -> list[str]:
    return ["--set", "generated", "--gen-dir", str(tiny_world().dir),
            "--cache", str(tmp / "cache.jsonl"), "--out", str(out)]  # fmt: skip


@pytest.mark.integration
@pytest.mark.case("HARNESS-EXECUTE-RETURNS-RESULT")
def test_execute_returns_an_eval_result_with_planted_decisions_for_a_generated_set(
    neo4j_conn: dict[str, str], tmp_path: Path
) -> None:
    from harness import execute, parse_args  # type: ignore[import-not-found]
    from scoring import EvalResult  # type: ignore[import-not-found]

    result = execute(parse_args(_gen_args(tmp_path, tmp_path / "unused.md")), CountingTransport())
    assert isinstance(result, EvalResult)
    assert len(result.results) == len(tiny_world().questions)
    assert result.planted is not None, "a generated set carries planted-vs-actual decisions"
    assert result.planted["overall"][1] == len(tiny_world().labels)
    assert not (tmp_path / "unused.md").exists(), "execute must not write the report"


@pytest.mark.integration
@pytest.mark.case("HARNESS-EXECUTE-RETURNS-RESULT")
def test_execute_on_the_seed_set_has_no_planted_decisions(
    neo4j_conn: dict[str, str], tmp_path: Path
) -> None:
    from harness import execute, parse_args  # type: ignore[import-not-found]

    args = parse_args(["--set", "seed", "--cache", str(tmp_path / "c.jsonl"),
                       "--out", str(tmp_path / "x.md")])  # fmt: skip
    result = execute(args, CountingTransport())
    assert result is not None and result.planted is None and len(result.results) == 16


@pytest.mark.integration
@pytest.mark.case("HARNESS-EXECUTE-RETURNS-RESULT")
def test_mains_file_is_byte_identical_to_render_results_of_execute(
    neo4j_conn: dict[str, str], tmp_path: Path
) -> None:
    from harness import execute, main, parse_args  # type: ignore[import-not-found]
    from results import render_results  # type: ignore[import-not-found]

    out = tmp_path / "main.md"
    result = execute(parse_args(_gen_args(tmp_path, out)), CountingTransport())
    assert result is not None
    assert main(_gen_args(tmp_path, out), transport=CountingTransport()) == 0  # same cache
    assert out.read_bytes() == render_results(result).encode(), (
        "main must write exactly render_results(execute(...))"
    )
