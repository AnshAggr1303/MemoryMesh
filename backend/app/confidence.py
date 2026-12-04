"""Confidence maths. PURE: no I/O (spec 1.6)."""

from datetime import datetime

from app.models import Fact, Predicate

_SECONDS_PER_DAY = 86400.0


def noisy_or(*cs: float) -> float:
    """Combine independent confidences: 1 - prod(1 - c)."""
    miss = 1.0
    for c in cs:
        miss *= 1.0 - c
    return 1.0 - miss


def effective(fact: Fact, at: datetime, pred: Predicate) -> float:
    """Stored confidence decayed since last confirmation; open facts with a half-life only."""
    # A closed interval already says when it changed, so it never decays.
    if fact.valid_to is not None or pred.half_life_days is None:
        return fact.confidence
    elapsed_days = max(0.0, (at - fact.last_confirmed_at).total_seconds() / _SECONDS_PER_DAY)
    return float(fact.confidence * 2.0 ** (-elapsed_days / pred.half_life_days))


def after_losing_sources(current: float, all_confs: list[float], kept_confs: list[float]) -> float:
    """Confidence once some sources are gone: keep any penalty already applied (the ratio),
    but rebuild the evidence part from the sources that remain."""
    before = noisy_or(*all_confs)
    if before <= 0.0:
        return current
    return min(1.0, current * noisy_or(*kept_confs) / before)
