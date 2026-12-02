"""Task 4.4: the generator is a pure function of its seed, and the CLI writes the five files."""

from pathlib import Path

import evalpath  # noqa: F401
import pytest
from gen_helpers import FILES, load, write


def _bytes(directory: Path, name: str) -> bytes:
    return (directory / name).read_bytes()


@pytest.mark.case("GEN-DETERMINISTIC")
def test_generating_seed_1337_twice_gives_byte_identical_files() -> None:
    a, b = write(1337, services=5, days=60), write(1337, services=5, days=60)
    for name in FILES:
        assert _bytes(a, name) == _bytes(b, name), f"{name} differs between two runs of one seed"


@pytest.mark.case("GEN-DETERMINISTIC")
def test_the_output_has_exactly_the_five_files_with_lf_newlines_and_no_timestamp() -> None:
    out = write(1337, services=3, days=40)
    assert sorted(p.name for p in out.iterdir()) == sorted(FILES)
    for name in FILES:
        raw = _bytes(out, name)
        assert b"\r" not in raw, f"{name} must use LF newlines"
        assert b"generated_at" not in raw and b"timestamp" not in raw.lower()


@pytest.mark.case("GEN-SEEDS-DIFFER")
def test_a_different_seed_gives_different_episodes() -> None:
    a, b = write(1337, services=5, days=60), write(7, services=5, days=60)
    assert _bytes(a, "episodes.yaml") != _bytes(b, "episodes.yaml"), "the seed must drive the world"
    assert _bytes(a, "truth.yaml") != _bytes(b, "truth.yaml")


@pytest.mark.case("GEN-EPISODES-INDEPENDENT-OF-QUESTIONS")
def test_the_question_count_never_changes_episodes_claims_labels_or_truth() -> None:
    a = write(1337, services=8, days=90, questions=40)
    b = write(1337, services=8, days=90, questions=12)
    for name in ("episodes.yaml", "claims.yaml", "labels.yaml", "truth.yaml"):
        assert _bytes(a, name) == _bytes(b, name), (
            f"{name} depends on the question count: questions must use their own RNG stream"
        )
    assert len(load(b, "questions.yaml")["questions"]) <= 12


@pytest.mark.case("GEN-CLI-WRITES-FILES")
def test_the_cli_writes_the_five_files_to_the_out_dir(tmp_path: Path) -> None:
    from generate import main  # type: ignore[import-not-found]

    out = tmp_path / "w"
    code = main(
        ["--seed", "1337", "--services", "3", "--days", "40", "--questions", "8", "--out", str(out)]
    )
    assert not code, "main returns 0 (or None) on success"
    assert sorted(p.name for p in out.iterdir()) == sorted(FILES)
    n = len(load(out, "questions.yaml")["questions"])
    assert 0 < n <= 8, "--questions is a limit on the question count"
