"""Task 4.4: eval/multiseed.py end to end on tiny worlds. Neo4j, fakes, no network."""

import subprocess
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401
import pytest
from eval_helpers import CountingTransport
from evalpath import EVAL_DIR, REPO_ROOT

ARGS = ["--dev", "1337,7", "--heldout", "2027", "--services", "3", "--days", "40",
        "--questions", "10"]  # fmt: skip


def _tree() -> set[tuple[str, int]]:
    return {(str(p), p.stat().st_mtime_ns) for p in EVAL_DIR.rglob("*.yaml")}


def _git_status() -> str:
    return subprocess.run(
        ["git", "status", "--porcelain"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout


def _head() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


def _run(tmp: Path, name: str, transport: CountingTransport) -> tuple[int, Path]:
    from multiseed import main  # type: ignore[import-not-found]

    out = tmp / name / "report.md"
    out.parent.mkdir(exist_ok=True)
    argv = [*ARGS, "--cache-dir", str(tmp / "cache"), "--out", str(out)]
    return main(argv, transport=transport), out


@pytest.fixture(scope="module")
def runs(neo4j_conn: dict[str, str], tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    tmp = tmp_path_factory.mktemp("multiseed")
    before = (_tree(), _git_status())
    t1, t2 = CountingTransport(), CountingTransport()
    c1, o1 = _run(tmp, "first", t1)
    c2, o2 = _run(tmp, "second", t2)
    after = (_tree(), _git_status())
    return {"tmp": tmp, "codes": (c1, c2), "outs": (o1, o2), "t": (t1, t2),
            "before": before, "after": after}  # fmt: skip


@pytest.mark.integration
@pytest.mark.case("MULTISEED-LABELS-DEV-HELDOUT")
def test_the_report_exists_with_both_group_labels_and_the_freeze_commit(
    runs: dict[str, Any],
) -> None:
    assert runs["codes"] == (0, 0)
    text = runs["outs"][0].read_text()
    low = text.lower()
    assert "dev seeds" in low and "held-out seeds" in low
    assert _head() in text, "the freeze commit defaults to git rev-parse HEAD"
    assert "1337" in text and "2027" in text


@pytest.mark.integration
@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
def test_the_report_has_a_row_for_every_category_asked_in_the_tiny_worlds(
    runs: dict[str, Any],
) -> None:
    from generate import generate  # type: ignore[import-not-found]

    text = runs["outs"][0].read_text()
    asked = {q["category"] for s in (1337, 7, 2027) for q in generate(s, 3, 40, 10).questions}
    assert len(asked) >= 4, "test setup: the tiny worlds should ask several categories"
    for cat in asked:
        assert f"| {cat} |" in text, f"no '{cat}' row in the report"
    assert "| overall |" in text


@pytest.mark.integration
@pytest.mark.case("MULTISEED-REPORT-ONLY")
def test_no_generated_data_is_written_to_the_repo_and_only_the_report_and_caches_exist(
    runs: dict[str, Any],
) -> None:
    assert runs["before"][0] == runs["after"][0], "a yaml file under eval/ was written or changed"
    assert runs["before"][1] == runs["after"][1], "git status changed: generated data in the repo"
    out_dirs = {p.parent.name for p in runs["tmp"].rglob("*") if p.is_file()}
    assert out_dirs <= {"first", "second", "cache"}
    assert not list(runs["tmp"].rglob("*.yaml")), "world files must live in a temp dir, deleted"
    # report.json sits beside report.md since 8.7: the Evaluation page reads it.
    assert sorted(p.name for p in (runs["tmp"] / "first").iterdir()) == ["report.json", "report.md"]


@pytest.mark.integration
@pytest.mark.case("MULTISEED-REPORT-ONLY")
def test_each_seed_has_its_own_cache_file_under_the_cache_dir(runs: dict[str, Any]) -> None:
    files = [p for p in (runs["tmp"] / "cache").iterdir() if p.is_file()]
    assert len(files) == 3, f"one cache file per seed, got {[p.name for p in files]}"


@pytest.mark.integration
@pytest.mark.case("MULTISEED-REPRODUCIBLE")
def test_a_second_run_on_the_same_cache_dir_makes_no_transport_calls(runs: dict[str, Any]) -> None:
    t1, t2 = runs["t"]
    assert t1.calls > 0, "test setup: the first run must use the transport"
    assert t2.calls == 0, "every seed must replay from its cache file"


@pytest.mark.integration
@pytest.mark.case("MULTISEED-REPRODUCIBLE")
def test_a_second_run_writes_a_byte_identical_report(runs: dict[str, Any]) -> None:
    a, b = runs["outs"]
    assert a.read_bytes() == b.read_bytes()
