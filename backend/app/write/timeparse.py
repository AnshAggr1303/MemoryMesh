"""Time resolution and comparison. PURE: no I/O (spec 1.3)."""

import re
from datetime import UTC, datetime, timedelta

from app.models import Precision, TimeBasis

_MONTHS = {
    name: i
    for i, name in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
# Only 1900-2099 count as years, so ports and build numbers (5432, 0000) are not dates.
_YEAR_RE = r"((?:19|20)\d{2})"
_ISO_DAY = re.compile(rf"\b{_YEAR_RE}-(\d{{2}})-(\d{{2}})\b")
_MONTH_YEAR = re.compile(r"\b(" + "|".join(_MONTHS) + rf")\s+{_YEAR_RE}\b", re.IGNORECASE)
_YEAR = re.compile(rf"\b{_YEAR_RE}\b")
_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}  # fmt: skip
_TODAY = re.compile(r"\btoday\b")
_YESTERDAY = re.compile(r"\byesterday\b")
_LAST_WEEK = re.compile(r"\blast week\b")
_LAST_MONTH = re.compile(r"\blast month\b")
_N_AGO = re.compile(
    r"\b(\d+|" + "|".join(_NUMBER_WORDS) + r")\s+(day|week|month)s?\s+ago\b", re.IGNORECASE
)


def _utc(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


def _day_start(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def _shift_months(dt: datetime, months_back: int) -> datetime:
    idx = dt.year * 12 + (dt.month - 1) - months_back
    return _utc(idx // 12, idx % 12 + 1, 1)


def _week_start(dt: datetime) -> datetime:
    day = _day_start(dt)
    return day - timedelta(days=day.weekday())  # Monday


def resolve_relative(text: str, anchor: datetime) -> tuple[datetime, Precision] | None:
    """Resolve 'today', 'N days ago', 'last month' ... against the episode's date.

    Spec 1.3 is silent on week anchors: a week starts Monday (ISO); a month starts on the 1st.
    """
    t = text.lower()
    base = _day_start(anchor)
    if _TODAY.search(t):
        return base, Precision.day
    if _YESTERDAY.search(t):
        return base - timedelta(days=1), Precision.day
    if m := _N_AGO.search(t):
        raw = m.group(1)
        n, unit = (int(raw) if raw.isdigit() else _NUMBER_WORDS[raw]), m.group(2)
        if unit == "day":
            return base - timedelta(days=n), Precision.day
        if unit == "week":
            return _week_start(base - timedelta(weeks=n)), Precision.week
        return _shift_months(base, n), Precision.month
    if _LAST_WEEK.search(t):
        return _week_start(base - timedelta(weeks=1)), Precision.week
    if _LAST_MONTH.search(t):
        return _shift_months(base, 1), Precision.month
    return None


def parse_stated(text: str) -> tuple[datetime, Precision] | None:
    """A date written in the text; a month means the 1st, a year means Jan 1."""
    if m := _ISO_DAY.search(text):
        try:
            return _utc(int(m.group(1)), int(m.group(2)), int(m.group(3))), Precision.day
        except ValueError:
            return None
    if m := _MONTH_YEAR.search(text):
        return _utc(int(m.group(2)), _MONTHS[m.group(1).lower()], 1), Precision.month
    if m := _YEAR.search(text):
        return _utc(int(m.group(1)), 1, 1), Precision.year
    return None


def finalize_time(text: str, occurred_at: datetime) -> tuple[datetime, TimeBasis, Precision]:
    """Fallback order: stated, relative, then occurred_at as implicit 'true by this date'."""
    if (stated := parse_stated(text)) is not None:
        return stated[0], TimeBasis.stated, stated[1]
    if (rel := resolve_relative(text, occurred_at)) is not None:
        return rel[0], TimeBasis.relative, rel[1]
    return _day_start(occurred_at), TimeBasis.implicit, Precision.day


def _window_end(start: datetime, precision: Precision) -> datetime:
    # Month and year starts are always the 1st (stated and relative dates normalise to it).
    if precision is Precision.day:
        return start + timedelta(days=1)
    if precision is Precision.week:
        return start + timedelta(days=7)
    if precision is Precision.month:
        return _shift_months(start, -1)
    return _utc(start.year + 1, 1, 1)


def comparable(a: datetime, pa: Precision, b: datetime, pb: Precision) -> bool:
    """True only when the two [start, start + unit) windows don't overlap, so order is known."""
    return _window_end(a, pa) <= b or _window_end(b, pb) <= a
