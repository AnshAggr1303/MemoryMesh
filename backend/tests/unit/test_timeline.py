import pytest

from app.models import FactStatus
from app.write.timeline import resplit, supersedes_chain
from factories import fact, utc

JAN5, FEB15, FEB20 = utc(2026, 1, 5), utc(2026, 2, 15), utc(2026, 2, 20)
MAR2, MAR10 = utc(2026, 3, 2), utc(2026, 3, 10)


def closed_e():
    return fact(
        0.90,
        last_confirmed_at=JAN5,
        valid_from=JAN5,
        valid_to=MAR2,
        id="e",
        value="Python 3.10",
        value_norm="3.10",
    )


def new_n(valid_to=None):
    return fact(
        0.80,
        last_confirmed_at=FEB15,
        valid_from=FEB15,
        valid_to=valid_to,
        id="n",
        value="Python 3.11",
        value_norm="3.11",
        status=FactStatus.historical,
    )


@pytest.mark.case("TL-SPLIT-2WAY")
def test_split_without_end_truncates_anchor_and_extends_new_to_anchor_end():
    created, updates = resplit([closed_e()], new_n())
    assert updates == {"e": {"valid_to": FEB15}}, "E is cut at t"
    assert len(created) == 1, "2-way split creates only N"
    assert created[0].id == "n"
    assert (created[0].valid_from, created[0].valid_to) == (FEB15, MAR2), "N = [Feb 15, Mar 2)"
    assert created[0].status == FactStatus.historical, "backfilled N is historical"


@pytest.mark.case("TL-SPLIT-3WAY")
def test_split_with_end_inside_anchor_creates_copy_after_new():
    created, updates = resplit([closed_e()], new_n(valid_to=FEB20))
    assert updates == {"e": {"valid_to": FEB15}}, "E = [Jan 5, Feb 15)"
    assert len(created) == 2, "3-way split creates N and E'"
    n, copy = created
    assert (n.id, n.valid_from, n.valid_to) == ("n", FEB15, FEB20), "N = [Feb 15, Feb 20)"
    assert (copy.valid_from, copy.valid_to) == (FEB20, MAR2), "E' = [Feb 20, Mar 2)"
    assert copy.id not in {"e", "n"}, "E' gets a new id, never E's"
    assert copy.status == FactStatus.historical
    assert (copy.value, copy.value_norm, copy.confidence) == ("Python 3.10", "3.10", 0.90), (
        "E' copies E's value and confidence"
    )
    assert copy.last_confirmed_at == JAN5, "E' copies last_confirmed_at"


@pytest.mark.case("TL-SPLIT-TEND-AT-END")
def test_split_with_end_equal_to_anchor_end_makes_no_empty_copy():
    created, updates = resplit([closed_e()], new_n(valid_to=MAR2))
    assert len(created) == 1, "t_end == E.valid_to is a 2-way split, no empty E'"
    assert (created[0].valid_from, created[0].valid_to) == (FEB15, MAR2)
    assert updates == {"e": {"valid_to": FEB15}}


@pytest.mark.case("TL-SPLIT-TEND-PAST-END")
def test_split_with_end_past_anchor_end_clips_and_keeps_next_fact():
    later = fact(0.995, last_confirmed_at=MAR2, valid_from=MAR2, id="g", value="Python 3.12")
    created, updates = resplit([later, closed_e()], new_n(valid_to=MAR10))
    assert len(created) == 1, "no copy when t_end is past E's end"
    assert (created[0].valid_from, created[0].valid_to) == (FEB15, MAR2), "N clipped to E's end"
    assert set(updates) == {"e"}, "the later fact is not overwritten"


@pytest.mark.case("TL-CHAIN-ORDER")
def test_supersedes_chain_links_consecutive_facts_by_valid_from():
    a = fact(last_confirmed_at=JAN5, valid_from=JAN5, valid_to=FEB15, id="a")
    b = fact(last_confirmed_at=FEB15, valid_from=FEB15, valid_to=FEB20, id="b")
    c = fact(last_confirmed_at=FEB20, valid_from=FEB20, valid_to=MAR2, id="c")
    d = fact(last_confirmed_at=MAR2, valid_from=MAR2, id="d")
    assert supersedes_chain([c, d, a, b]) == [
        ("b", "SUPERSEDES", "a"),
        ("c", "SUPERSEDES", "b"),
        ("d", "SUPERSEDES", "c"),
    ], "pairs follow valid_from order, not input order"


@pytest.mark.case("TL-CHAIN-ORDER")
def test_supersedes_chain_skips_rejected_and_refined_facts():
    a = fact(last_confirmed_at=JAN5, valid_from=JAN5, valid_to=MAR2, id="a")
    d = fact(last_confirmed_at=MAR2, valid_from=MAR2, id="d")
    rej = fact(last_confirmed_at=MAR10, valid_from=MAR10, id="x", status=FactStatus.rejected)
    ref = fact(last_confirmed_at=FEB15, valid_from=FEB15, id="y", status=FactStatus.refined)
    assert supersedes_chain([a, rej, ref, d]) == [("d", "SUPERSEDES", "a")], (
        "only current/historical facts are on the chain"
    )


@pytest.mark.case("TL-SPLIT-BEFORE-FIRST")
def test_split_before_first_fact_ends_at_first_fact_start():
    first = fact(0.90, last_confirmed_at=JAN5, valid_from=JAN5, id="f1")
    nov = utc(2025, 11, 1)
    for t_end in (None, utc(2026, 2, 1)):  # past F1's start is clipped too
        n = new_n(valid_to=t_end).model_copy(update={"valid_from": nov})
        created, updates = resplit([first], n)
        assert updates == {}, "F1 is not modified"
        assert (created[0].valid_from, created[0].valid_to) == (nov, JAN5)


@pytest.mark.case("TL-SPLIT-IN-GAP")
def test_split_in_gap_ends_at_next_fact_start():
    a = fact(0.90, last_confirmed_at=JAN5, valid_from=JAN5, valid_to=utc(2026, 1, 20), id="a")
    b = fact(0.90, last_confirmed_at=MAR2, valid_from=MAR2, id="b")
    created, updates = resplit([a, b], new_n())  # N starts Feb 15, inside the gap
    assert updates == {}
    assert (created[0].valid_from, created[0].valid_to) == (FEB15, MAR2)
    clipped, _ = resplit([a, b], new_n(valid_to=FEB20))
    assert clipped[0].valid_to == FEB20, "an earlier t_end wins over the next fact's start"
