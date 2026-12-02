"""Task 4.4: the pure part of eval/multiseed.py: per-seed rates, aggregation and the report.

Shape assumed for the aggregate (see the PR notes): `Aggregate.qa[system][category]` and
`Aggregate.planted[kind]` are Stat objects with `.mean .sd .min .max .n` (rates in 0..1).
"""

import re

import evalpath  # noqa: F401
import pytest
from multiseed_helpers import meta, seed_result, tot

CELL = r"{mean}(\.\d+)?% ± {sd}(\.\d+)?%? \({lo}(\.\d+)?%?[-–]{hi}(\.\d+)?%?\)"


def _agg(results: list) -> object:  # type: ignore[type-arg]
    from multiseed import aggregate  # type: ignore[import-not-found]

    return aggregate(results)


def _three() -> list:  # type: ignore[type-arg]
    return [
        seed_result(
            1, mm={"current": tot(3, 4), "as-of": tot(2, 2, errored=2)}, bl={"current": tot(2, 4)}
        ),  # fmt: skip
        seed_result(2, mm={"current": tot(1, 2)}, bl={"current": tot(0, 0, errored=3)}),
        seed_result(
            3, mm={"current": tot(4, 4), "dependency": tot(1, 3)}, bl={"current": tot(1, 2)}
        ),
    ]


@pytest.mark.case("MULTISEED-AGGREGATE")
def test_rates_are_passed_over_answered_and_skip_a_seed_with_nothing_answered() -> None:
    from multiseed import rates  # type: ignore[import-not-found]

    assert rates([(3, 4), (0, 0), (1, 2)]) == pytest.approx([0.75, 0.5])


@pytest.mark.case("MULTISEED-AGGREGATE")
def test_mean_sample_sd_min_max_of_known_rates() -> None:
    cur = _agg(_three()).qa["memorymesh"]["current"]  # type: ignore[attr-defined]
    assert cur.n == 3
    assert cur.mean == pytest.approx(0.75, abs=1e-9), "mean of 0.75, 0.5, 1.0"
    assert cur.sd == pytest.approx(0.25, abs=1e-9), "sample sd (n-1): sqrt(0.125 / 2)"
    assert (cur.min, cur.max) == (pytest.approx(0.5), pytest.approx(1.0))


@pytest.mark.case("MULTISEED-AGGREGATE")
def test_a_seed_with_zero_answered_is_skipped_never_counted_as_zero_percent() -> None:
    cur = _agg(_three()).qa["baseline"]["current"]  # type: ignore[attr-defined]
    assert cur.n == 2, "seed 2 answered nothing for baseline: skipped"
    assert cur.mean == pytest.approx(0.5) and cur.min == pytest.approx(0.5), "not pulled to 0.33"
    assert cur.sd == pytest.approx(0.0)


@pytest.mark.case("MULTISEED-AGGREGATE")
def test_one_value_has_sd_zero_not_a_division_error() -> None:
    dep = _agg(_three()).qa["memorymesh"]["dependency"]  # type: ignore[attr-defined]
    assert dep.n == 1 and dep.sd == 0.0
    assert dep.mean == pytest.approx(1 / 3) and dep.min == dep.max == dep.mean


@pytest.mark.case("MULTISEED-AGGREGATE")
def test_errored_questions_are_excluded_from_the_rate_not_counted_wrong() -> None:
    asof = _agg(_three()).qa["memorymesh"]["as-of"]  # type: ignore[attr-defined]
    assert asof.mean == pytest.approx(1.0), "2 passed of 2 answered; the 2 errored are not wrong"


@pytest.mark.case("MULTISEED-AGGREGATE")
def test_overall_is_the_per_seed_rate_over_all_categories_of_that_seed() -> None:
    ov = _agg(_three()).qa["memorymesh"]["overall"]  # type: ignore[attr-defined]
    # seed 1: (3+2)/(4+2); seed 2: 1/2; seed 3: (4+1)/(4+3)
    rs = [5 / 6, 1 / 2, 5 / 7]
    mean = sum(rs) / 3
    sd = (sum((r - mean) ** 2 for r in rs) / 2) ** 0.5
    assert ov.mean == pytest.approx(mean) and ov.sd == pytest.approx(sd)
    assert ov.min == pytest.approx(min(rs)) and ov.max == pytest.approx(max(rs))


@pytest.mark.case("MULTISEED-AGGREGATE")
def test_planted_decision_match_rate_per_kind_is_aggregated_like_a_category() -> None:
    results = [
        seed_result(1, planted={"base": (8, 10), "refinement": (1, 1), "overall": (9, 11)}),
        seed_result(2, planted={"base": (10, 10), "refinement": (0, 0), "overall": (10, 10)}),
    ]
    agg = _agg(results)
    base, ref = agg.planted["base"], agg.planted["refinement"]  # type: ignore[attr-defined]
    assert base.mean == pytest.approx(0.9) and base.sd == pytest.approx(0.1414213, abs=1e-6)
    assert (base.min, base.max) == (pytest.approx(0.8), pytest.approx(1.0))
    assert ref.n == 1 and ref.mean == pytest.approx(1.0), "a kind with total 0 is skipped"
    assert agg.planted["overall"].n == 2  # type: ignore[attr-defined]


# ---- the report --------------------------------------------------------------------------------


def _render(dev: list | None = None, held: list | None = None, **kw: object) -> str:  # type: ignore[type-arg]
    from multiseed import render_multiseed  # type: ignore[import-not-found]

    dev = dev or _three()
    held = held or [seed_result(2027, "heldout"), seed_result(99, "heldout")]
    return render_multiseed(dev, held, meta(**kw))  # type: ignore[no-any-return]


def _section(text: str, label: str) -> str:
    m = re.search(rf"^## [^\n]*{label}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S | re.I)
    assert m, f"no '## ... {label}' section"
    return m[1]


@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
def test_the_report_has_a_title_and_the_named_sections() -> None:
    text = _render()
    assert re.match(r"# \S", text), "starts with a title"
    for heading in ("Method", "Reading this"):
        assert re.search(rf"^## {heading}\s*$", text, re.M), f"no '## {heading}' section"
    assert text.endswith("\n")


@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
@pytest.mark.parametrize("label", ["dev seeds", "held-out seeds"])
def test_each_group_has_the_question_answering_and_decision_tables(label: str) -> None:
    sec = _section(_render(), label)
    assert re.search(r"Question answering", sec)
    assert re.search(r"^\| *Category *\| *MemoryMesh *\| *baseline *\|", sec, re.M | re.I)
    for row in ("current", "as-of", "context", "conflict", "backfill", "dependency", "overall"):
        assert re.search(rf"^\| *{row} *\|", sec, re.M), f"{label}: no '{row}' row"
    assert "Decision match (planted vs actual)" in sec
    assert re.search(r"^\| *base *\|", sec, re.M), "a planted-kind row"


@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
def test_a_cell_shows_mean_sd_min_max_and_the_per_seed_passed_over_answered() -> None:
    sec = _section(_render(), "dev seeds")
    row = next(ln for ln in sec.splitlines() if re.match(r"\| *current *\|", ln))
    mm = row.split("|")[2]
    assert re.search(CELL.format(mean=75, sd=25, lo=50, hi=100), mm), f"cell: {mm}"
    for per_seed in ("3/4", "1/2", "4/4"):
        assert per_seed in mm, f"per-seed {per_seed} missing from {mm}"
    bl = row.split("|")[3]
    assert re.search(CELL.format(mean=50, sd=0, lo=50, hi=50), bl), f"baseline cell: {bl}"


@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
def test_each_group_has_one_errored_line_with_the_counts_per_system() -> None:
    dev = [
        seed_result(1, mm={"current": tot(1, 2, errored=7)}, bl={"current": tot(1, 2, errored=5)}),
        seed_result(2, mm={"current": tot(1, 2)}, bl={"current": tot(1, 2)}),
    ]
    sec = _section(_render(dev=dev), "dev seeds")
    lines = [ln for ln in sec.splitlines() if re.match(r"\W*errored", ln, re.I)]
    assert len(lines) == 1, f"one errored line per group, got {lines}"
    assert "MemoryMesh" in lines[0] and "baseline" in lines[0]
    assert re.search(r"\b7\b", lines[0]) and re.search(r"\b5\b", lines[0]), lines[0]
    held = _section(_render(dev=dev), "held-out seeds")
    held_lines = [ln for ln in held.splitlines() if re.match(r"\W*errored", ln, re.I)]
    assert len(held_lines) == 1 and not re.search(r"\b7\b", held_lines[0])


@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
def test_caveat_recall_and_stale_rate_lines_per_system_per_group() -> None:
    dev = [
        seed_result(1, caveat={"memorymesh": (3, 4), "baseline": (0, 4)},
                    stale={"memorymesh": (0, 9), "baseline": (6, 9)}),
        seed_result(2, caveat={"memorymesh": (2, 2), "baseline": (1, 2)},
                    stale={"memorymesh": (1, 8), "baseline": (4, 8)}),
    ]  # fmt: skip
    sec = _section(_render(dev=dev), "dev seeds")
    for title, mm_counts, bl_counts in (
        ("Caveat recall", ("3/4", "2/2"), ("0/4", "1/2")),
        ("Stale-answer rate", ("0/9", "1/8"), ("6/9", "4/8")),
    ):
        lines = [ln for ln in sec.splitlines() if title.lower() in ln.lower()]
        assert lines, f"no '{title}' line"
        text = "\n".join(lines)
        assert all(c in text for c in (*mm_counts, *bl_counts)), f"{title}: per-seed counts"
        mm_line = next(ln for ln in lines if "MemoryMesh" in ln)
        assert all(c in mm_line for c in mm_counts)


@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
def test_reading_this_lists_the_notes_and_the_reproduce_command_is_exact() -> None:
    text = _render()
    sec = _section(text, "Reading this")
    assert "Note one is honest." in sec and "Note two caveats the small n." in sec
    assert "python eval/multiseed.py --dev 1337,7,42 --heldout 2027,99,555" in text


@pytest.mark.case("MULTISEED-REPORT-LAYOUT")
def test_the_report_is_deterministic_and_has_no_timestamp() -> None:
    a, b = _render(), _render()
    assert a == b
    assert not re.search(r"\b\d{4}-\d{2}-\d{2}\b|\d{2}:\d{2}:\d{2}|generated at", a), "timestamp"


@pytest.mark.case("MULTISEED-LABELS-DEV-HELDOUT")
def test_the_method_section_names_the_dev_and_held_out_seeds_and_the_freeze_commit() -> None:
    text = _render(
        dev=[seed_result(1337), seed_result(7), seed_result(42)],
        held=[
            seed_result(2027, "heldout"),
            seed_result(99, "heldout"),
            seed_result(555, "heldout"),
        ],
    )
    method = _section(text, "Method")
    assert "dev seeds" in method.lower() and "held-out seeds" in method.lower()
    assert re.search(r"1337,\s*7,\s*42", method), "the dev seeds are listed"
    assert re.search(r"2027,\s*99,\s*555", method), "the held-out seeds are listed"
    assert "developed against" in method, "dev seeds = what the generator and rules were built on"
    assert "never run before" in method, "held-out seeds = never run before the generator froze"
    assert "abc1234def5678" in method, "the freeze commit"


@pytest.mark.case("MULTISEED-LABELS-DEV-HELDOUT")
def test_the_method_states_world_size_models_and_the_sample_sd_definition() -> None:
    method = _section(_render(), "Method")
    for token in ("17", "123", "31", "model-x", "embed-y"):
        assert token in method, f"Method does not state {token}"
    assert re.search(r"sample standard deviation", method, re.I)
    assert re.search(r"n\s*-\s*1", method)


@pytest.mark.case("MULTISEED-LABELS-DEV-HELDOUT")
def test_the_two_groups_are_reported_separately_with_their_own_numbers() -> None:
    dev = [seed_result(1, mm={"current": tot(1, 4)}), seed_result(2, mm={"current": tot(1, 4)})]
    held = [seed_result(9, "heldout", mm={"current": tot(4, 4)})]
    text = _render(dev=dev, held=held)
    dev_row = next(ln for ln in _section(text, "dev seeds").splitlines() if "| current |" in ln)
    held_row = next(
        ln for ln in _section(text, "held-out seeds").splitlines() if "| current |" in ln
    )
    assert re.search(r"\b25(\.0)?%", dev_row.split("|")[2]) and "100" in held_row.split("|")[2]


@pytest.mark.case("MULTISEED-FREEZE-STATUS")
def test_an_unfrozen_run_says_so_and_drops_the_never_run_before_claim() -> None:
    method = _section(_render(frozen=False), "Method")
    assert "UNFROZEN" in method
    assert "never run before" not in method, "an unfrozen run cannot claim held-out status"
    assert "abc1234def5678" in method, "the commit is still recorded"


@pytest.mark.case("MULTISEED-FREEZE-STATUS")
def test_a_frozen_run_keeps_the_claim_and_does_not_say_unfrozen() -> None:
    method = _section(_render(frozen=True), "Method")
    assert "never run before" in method and "UNFROZEN" not in method


@pytest.mark.case("MULTISEED-FREEZE-STATUS")
def test_is_frozen_is_false_for_uncommitted_changes_under_the_watched_paths(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import subprocess

    from multiseed import is_frozen  # type: ignore[import-not-found]

    def git(*a: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "eval").mkdir()
    (tmp_path / "backend" / "app").mkdir(parents=True)
    (tmp_path / "eval" / "a.py").write_text("x = 1\n")
    (tmp_path / "backend" / "app" / "b.py").write_text("y = 1\n")
    (tmp_path / "other.txt").write_text("o\n")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    assert is_frozen(tmp_path) is True
    (tmp_path / "other.txt").write_text("changed\n")
    assert is_frozen(tmp_path) is True, "changes outside eval/ and backend/app do not matter"
    (tmp_path / "eval" / "a.py").write_text("x = 2\n")
    assert is_frozen(tmp_path) is False
    git("checkout", "--", "eval/a.py")
    (tmp_path / "backend" / "app" / "new.py").write_text("z = 1\n")  # untracked counts too
    assert is_frozen(tmp_path) is False


@pytest.mark.case("MULTISEED-SINGLE-SEED-NO-SD")
def test_a_category_with_one_seed_shows_n_equals_1_and_no_sd() -> None:
    dev = [seed_result(1, mm={"current": tot(1, 2)}), seed_result(2, mm={"current": tot(1, 2)})]
    held = [seed_result(9, "heldout", mm={"current": tot(4, 4), "dependency": tot(1, 2)})]
    text = _render(dev=dev, held=held)
    row = next(ln for ln in _section(text, "held-out seeds").splitlines() if "| dependency |" in ln)
    cell = row.split("|")[2]
    assert "n=1" in cell and "±" not in cell, cell


@pytest.mark.case("MULTISEED-DEV-ONLY-REPORT")
def test_a_report_with_no_held_out_seeds_says_so_and_has_no_held_out_group() -> None:
    from multiseed import render_multiseed  # type: ignore[import-not-found]

    text = render_multiseed([seed_result(1337), seed_result(7)], [], meta())
    method = _section(text, "Method")
    assert "not been run yet" in method, "say plainly that the held-out run is still to come"
    assert "never run before" not in method, "no freeze claim without a held-out run"
    assert not re.search(r"^## [^\n]*held-out seeds \(", text, re.M | re.I), "no held-out group"
    assert re.search(r"^## [^\n]*dev seeds", text, re.M | re.I)
    assert "Reading this" in text and "abc1234def5678" in text
