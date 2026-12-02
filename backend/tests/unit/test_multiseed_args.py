"""Task 4.4: the multi-seed CLI refuses a seed that is both dev and held-out."""

import evalpath  # noqa: F401
import pytest


@pytest.mark.case("MULTISEED-SEEDS-DISJOINT")
def test_a_seed_in_both_groups_is_refused_with_exit_status_2() -> None:
    from multiseed import parse_args  # type: ignore[import-not-found]

    with pytest.raises(SystemExit) as exc:
        parse_args(["--dev", "1337,7,42", "--heldout", "2027,7"])
    assert exc.value.code == 2


@pytest.mark.case("MULTISEED-SEEDS-DISJOINT")
def test_disjoint_seed_lists_parse_into_integers() -> None:
    from multiseed import parse_args  # type: ignore[import-not-found]

    args = parse_args(["--dev", "1337,7,42", "--heldout", "2027,99,555"])
    assert args.dev == [1337, 7, 42] and args.heldout == [2027, 99, 555]
