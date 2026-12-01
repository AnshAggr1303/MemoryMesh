import pytest

from app.models import Precision, TimeBasis
from app.write.timeparse import comparable, finalize_time, parse_stated, resolve_relative
from factories import utc


@pytest.mark.case("TIME-STATED-MONTH")
def test_stated_month_resolves_to_first_of_month_with_month_precision():
    assert parse_stated("in March 2026") == (utc(2026, 3, 1), Precision.month)
    assert parse_stated("March 2026") == (utc(2026, 3, 1), Precision.month)
    assert parse_stated("on 2026-03-20") == (utc(2026, 3, 20), Precision.day)
    assert parse_stated("since 2026") == (utc(2026, 1, 1), Precision.year)
    assert parse_stated("nothing here") is None


@pytest.mark.case("TIME-STATED-MONTH")
def test_finalize_marks_stated_month_basis_stated():
    got = finalize_time("upgraded in March 2026", utc(2026, 4, 2))
    assert got == (utc(2026, 3, 1), TimeBasis.stated, Precision.month)


@pytest.mark.case("TIME-RELATIVE-TODAY")
def test_today_resolves_to_anchor_day():
    assert resolve_relative("we upgraded today", utc(2026, 3, 2)) == (
        utc(2026, 3, 2),
        Precision.day,
    )
    assert resolve_relative("yesterday", utc(2026, 3, 2)) == (utc(2026, 3, 1), Precision.day)
    assert resolve_relative("3 days ago", utc(2026, 3, 10)) == (utc(2026, 3, 7), Precision.day)
    assert resolve_relative("no time words", utc(2026, 3, 2)) is None


@pytest.mark.case("TIME-RELATIVE-LAST-MONTH")
def test_last_month_resolves_to_first_of_previous_month():
    assert resolve_relative("last month", utc(2026, 4, 2)) == (utc(2026, 3, 1), Precision.month)
    assert resolve_relative("2 months ago", utc(2026, 4, 2)) == (
        utc(2026, 2, 1),
        Precision.month,
    )
    # 2026-03-11 is a Wednesday; last week starts Monday 2026-03-02.
    assert resolve_relative("last week", utc(2026, 3, 11)) == (utc(2026, 3, 2), Precision.week)


@pytest.mark.case("TIME-IMPLICIT-FALLBACK")
def test_no_time_in_text_falls_back_to_occurred_at_implicit_day():
    got = finalize_time("payments-api runs Python 3.12", utc(2026, 3, 10))
    assert got == (utc(2026, 3, 10), TimeBasis.implicit, Precision.day)


@pytest.mark.case("TIME-IMPLICIT-FALLBACK")
def test_relative_text_gets_basis_relative():
    got = finalize_time("upgraded last month", utc(2026, 4, 2))
    assert got == (utc(2026, 3, 1), TimeBasis.relative, Precision.month)


@pytest.mark.case("TIME-COMPARABLE-OVERLAP")
def test_day_inside_month_window_is_not_comparable():
    a, b = utc(2026, 3, 20), utc(2026, 3, 1)
    assert comparable(a, Precision.day, b, Precision.month) is False, "March window holds the 20th"
    assert comparable(b, Precision.month, a, Precision.day) is False, "must be symmetric"


@pytest.mark.case("TIME-COMPARABLE-DISJOINT")
def test_distinct_days_are_comparable():
    assert comparable(utc(2026, 3, 2), Precision.day, utc(2026, 3, 10), Precision.day) is True
    assert comparable(utc(2026, 3, 2), Precision.day, utc(2026, 3, 2), Precision.day) is False, (
        "same day overlaps"
    )
    assert comparable(utc(2026, 2, 5), Precision.day, utc(2026, 3, 1), Precision.month) is True


@pytest.mark.case("TIME-COMPARABLE-ADJACENT-WINDOWS")
def test_touching_windows_are_comparable():
    assert comparable(utc(2026, 3, 31), Precision.day, utc(2026, 4, 1), Precision.month)


@pytest.mark.case("TIME-RELATIVE-LAST-MONTH-JANUARY")
def test_last_month_in_january_rolls_back_a_year():
    assert resolve_relative("last month", utc(2026, 1, 15)) == (utc(2025, 12, 1), Precision.month)


@pytest.mark.case("TIME-STATED-BEATS-RELATIVE")
def test_stated_date_wins_over_relative_phrase():
    got = finalize_time("last month, on 2026-03-20", utc(2026, 4, 2))
    assert got == (utc(2026, 3, 20), TimeBasis.stated, Precision.day)


@pytest.mark.case("TIME-STATED-IGNORES-NON-YEAR-NUMBERS")
def test_port_and_build_numbers_are_not_years():
    anchor = utc(2026, 3, 10)
    assert parse_stated("postgres on port 5432") is None
    assert parse_stated("build 0000") is None
    assert finalize_time("port 5432 upgraded today", anchor) == (
        utc(2026, 3, 10),
        TimeBasis.relative,
        Precision.day,
    )
    assert finalize_time("build 0000 shipped", anchor) == (
        utc(2026, 3, 10),
        TimeBasis.implicit,
        Precision.day,
    )


@pytest.mark.case("TIME-RELATIVE-NUMBER-WORDS")
def test_number_words_and_word_boundaries():
    assert resolve_relative("two months ago", utc(2026, 4, 2)) == (utc(2026, 2, 1), Precision.month)
    assert resolve_relative("a week ago", utc(2026, 3, 11)) == (utc(2026, 3, 2), Precision.week)
    assert resolve_relative("changed on Saturday", utc(2026, 3, 10)) is None
    assert resolve_relative("last weekend", utc(2026, 3, 10)) is None
