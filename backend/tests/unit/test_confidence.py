from datetime import timedelta

import pytest

from app.confidence import effective, noisy_or
from factories import fact, predicate, utc


@pytest.mark.case("CONF-NOISY-OR")
def test_noisy_or_combines_independent_confirmations():
    assert noisy_or(0.95, 0.90) == pytest.approx(0.995, abs=1e-9), "noisy-or is 1 - prod(1-c)"
    assert noisy_or(0.995, 0.90) == pytest.approx(0.9995, abs=1e-9), "third source chains"
    assert noisy_or(0.7) == pytest.approx(0.7), "single input is identity"


@pytest.mark.case("CONF-DECAY-OPEN-ONLY")
def test_closed_fact_never_decays():
    t = utc(2026, 3, 2)
    closed = fact(0.90, last_confirmed_at=t, valid_to=utc(2026, 3, 20))
    got = effective(closed, t + timedelta(days=87), predicate(half_life_days=90))
    assert got == 0.90, "closed intervals never decay"


@pytest.mark.case("CONF-DECAY-OPEN-ONLY")
def test_open_fact_does_decay_by_half_life():
    t = utc(2026, 3, 2)
    open_ = fact(0.90, last_confirmed_at=t)
    pred = predicate(half_life_days=90)
    assert effective(open_, t + timedelta(days=90), pred) == pytest.approx(0.45, abs=0.005), (
        "one half-life halves an open fact"
    )
    assert effective(open_, t - timedelta(days=5), pred) == pytest.approx(0.90), (
        "time before last_confirmed_at counts as zero elapsed"
    )


@pytest.mark.case("CONF-NO-DECAY-WITHOUT-HALFLIFE")
def test_open_fact_without_half_life_keeps_stored_confidence():
    t = utc(2026, 3, 2)
    f = fact(0.80, last_confirmed_at=t, predicate="verified_compatible")
    pred = predicate("verified_compatible", half_life_days=None)
    assert effective(f, t + timedelta(days=365), pred) == 0.80, "half_life None never decays"


@pytest.mark.case("CONF-E6-GAP")
def test_e6_gap_between_decayed_fact_and_weak_claim_is_044():
    f = fact(0.995, last_confirmed_at=utc(2026, 3, 2))
    eff = effective(f, utc(2026, 3, 10), predicate(half_life_days=90))
    assert eff - 0.50 == pytest.approx(0.44, abs=0.005), "E6 gap must land in the REJECT band"


@pytest.mark.case("CONF-DECAY-NEVER-INCREASES")
def test_effective_before_last_confirmed_is_stored_confidence():
    f = fact(confidence=0.8, last_confirmed_at=utc(2026, 3, 10))
    assert effective(f, utc(2026, 3, 1), predicate(half_life_days=90)) == 0.8
