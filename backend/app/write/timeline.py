"""Timeline re-split and SUPERSEDES chain (spec 1.6). PURE: no I/O."""

from datetime import datetime
from typing import Any

from app.models import Fact, FactStatus

_ON_CHAIN = (FactStatus.current, FactStatus.historical)


def _contains(f: Fact, t: datetime) -> bool:
    return f.valid_from <= t and (f.valid_to is None or t < f.valid_to)


def resplit(timeline: list[Fact], new: Fact) -> tuple[list[Fact], dict[str, dict[str, Any]]]:
    """Place a backfilled fact N into a single-valued key's timeline.

    Returns the facts to create (N first, then the copy E' of a 3-way split) and the field
    updates for the anchor. A later fact is never overwritten: N is clipped at its start.
    """
    t, t_end = new.valid_from, new.valid_to
    anchor = next(
        (f for f in sorted(timeline, key=lambda f: f.valid_from) if _contains(f, t)), None
    )
    historical = {"status": FactStatus.historical}

    if anchor is None:
        # Before F1, or in a gap: N runs until the next known change point.
        starts = [f.valid_from for f in timeline if f.valid_from > t]
        bounds = [b for b in (t_end, min(starts) if starts else None) if b is not None]
        n = new.model_copy(update={"valid_to": min(bounds) if bounds else None, **historical})
        return [n], {}

    if anchor.valid_to is None:
        raise ValueError("t falls in an open interval: that is R11 SUPERSEDE, not a backfill")

    end = anchor.valid_to
    n = new.model_copy(
        update={"valid_to": min(t_end, end) if t_end is not None else end, **historical}
    )
    created = [n]
    if t_end is not None and t_end < end:
        # 3-way: the rest of E survives as a copy, so no history is lost.
        copy = anchor.model_copy(
            update={
                "id": f"{anchor.id}~{new.id}",
                "valid_from": t_end,
                "valid_to": end,
                **historical,
            }
        )
        created.append(copy)
    return created, {anchor.id: {"valid_to": t}}


def supersedes_chain(timeline: list[Fact]) -> list[tuple[str, str, str]]:
    """(later, SUPERSEDES, earlier) for each consecutive pair; rebuilt from scratch every time."""
    ordered = sorted(
        (f for f in timeline if f.status in _ON_CHAIN), key=lambda f: (f.valid_from, f.recorded_at)
    )
    return [
        (later.id, "SUPERSEDES", earlier.id)
        for earlier, later in zip(ordered, ordered[1:], strict=False)
    ]
