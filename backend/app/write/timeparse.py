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
_ISO_DAY = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MONTH_YEAR = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{4})\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(\d{4})\b")
_N_AGO = re.compile(r"\b(\d+)\s+(day|week|month)s?\s+ago\b", re.IGNORECASE)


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
    """Resolve 'today', 'N days ago', 'last month' ... against the episode's date."""
    t = text.lower()
    base = _day_start(anchor)
    if "today" in t:
        return base, Precision.day
    if "yesterday" in t:
        return base - timedelta(days=1), Precision.day
    if m := _N_AGO.search(t):
        n, unit = int(m.group(1)), m.group(2)
        if unit == "day":
            return base - timedelta(days=n), Precision.day
        if unit == "week":
            return _week_start(base - timedelta(weeks=n)), Precision.week
        return _shift_months(base, n), Precision.month
    if "last week" in t:
        return _week_start(base - timedelta(weeks=1)), Precision.week
    if "last month" in t:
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
