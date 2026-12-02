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


@pytest.mark.case("MULTISEED-HELDOUT-SEEDS-PROTECTED")
@pytest.mark.parametrize(
    "argv",
    [
        ["--dev", "2027", "--heldout", "555"],  # a held-out seed run as a dev seed
        ["--dev", "1337,99", "--heldout", "2027"],
        ["--dev", "1337", "--heldout", "7"],  # a dev seed run as held-out
        ["--dev", "1337", "--heldout", "42,2027"],
    ],
)
def test_the_protected_seeds_cannot_change_group(argv: list[str]) -> None:
    from multiseed import parse_args  # type: ignore[import-not-found]

    with pytest.raises(SystemExit) as exc:
        parse_args(argv)
    assert exc.value.code == 2


@pytest.mark.case("MULTISEED-HELDOUT-SEEDS-PROTECTED")
def test_the_constants_name_the_dev_and_held_out_seeds() -> None:
    import multiseed  # type: ignore[import-not-found]

    assert tuple(multiseed.DEV_SEEDS) == (1337, 7, 42)
    assert tuple(multiseed.HELDOUT_SEEDS) == (2027, 99, 555)


@pytest.mark.case("MULTISEED-DEV-ONLY-REPORT")
def test_heldout_is_optional_and_defaults_to_no_seeds() -> None:
    from multiseed import parse_args  # type: ignore[import-not-found]

    args = parse_args(["--dev", "1337,7"])
    assert args.dev == [1337, 7] and args.heldout == []
