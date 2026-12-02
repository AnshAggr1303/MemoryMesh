"""Task 4.4: the harness CLI accepts a generated set (no DB: arguments only)."""

import evalpath  # noqa: F401
import pytest
from evalpath import REPO_ROOT


@pytest.mark.case("GEN-HARNESS-RUNS")
def test_a_generated_run_defaults_to_results_generated_md() -> None:
    from harness import parse_args  # type: ignore[import-not-found]

    args = parse_args(["--set", "generated", "--gen-dir", "some/dir"])
    assert args.out == REPO_ROOT / "eval" / "results_generated.md"
    assert str(args.gen_dir) == "some/dir"


@pytest.mark.case("GEN-HARNESS-RUNS")
def test_a_seed_run_still_defaults_to_results_md() -> None:
    from harness import parse_args  # type: ignore[import-not-found]

    assert parse_args(["--set", "seed"]).out == REPO_ROOT / "eval" / "results.md"
