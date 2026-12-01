"""Timestamps must keep one representation across a read-then-write round trip (task 2.4)."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from neo4j.time import DateTime

from app.graph.convert import to_native
from app.write.apply import _plain


@pytest.mark.case("DB-DATETIME-ROUNDTRIP-OFFSET")
def test_zone_id_utc_comes_back_as_a_fixed_offset() -> None:
    # What Neo4j returns for a value stored with the zone id 'UTC' (REFINE copies such a value).
    stored = DateTime.from_native(datetime(2026, 3, 2, tzinfo=ZoneInfo("UTC")))
    got = to_native(stored)
    assert got == datetime(2026, 3, 2, tzinfo=UTC), "same instant"
    assert got.tzinfo is UTC, "a zone id would be written back as a different stored value"


@pytest.mark.case("DB-DATETIME-ROUNDTRIP-OFFSET")
def test_nested_values_and_other_zones_are_normalised_to_utc() -> None:
    ist = DateTime.from_native(datetime(2026, 3, 2, 5, 30, tzinfo=ZoneInfo("Asia/Kolkata")))
    out = to_native({"a": [ist], "b": "keep"})
    assert out["a"][0] == datetime(2026, 3, 2, tzinfo=UTC) and out["a"][0].tzinfo is UTC
    assert out["b"] == "keep"


@pytest.mark.case("DB-DATETIME-ROUNDTRIP-OFFSET")
def test_writes_normalise_aware_datetimes_and_leave_other_values_alone() -> None:
    zi = datetime(2026, 3, 2, tzinfo=ZoneInfo("UTC"))
    out = _plain({"valid_from": zi, "n": 1, "s": "x", "l": [zi]})
    assert out["valid_from"].tzinfo is UTC and out["l"][0].tzinfo is UTC
    assert (out["n"], out["s"]) == (1, "x")
