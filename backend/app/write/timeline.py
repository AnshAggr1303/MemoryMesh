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

    end = anchor.valid_to
    if end is None and t_end is None:
        raise ValueError("t falls in an open interval: that is R11 SUPERSEDE, not a backfill")

    n = new.model_copy(
        update={"valid_to": t_end if end is None else min(t_end or end, end), **historical}
    )
    created = [n]
    updates: dict[str, Any] = {anchor.id: {"valid_to": t}}
    if end is None:
        # Bounded claim on the open fact: the fact must survive after t_end, so E is not lost.
        updates[anchor.id]["status"] = FactStatus.historical
        tail = {"valid_from": t_end, "valid_to": None, "status": anchor.status}
    elif t_end is not None and t_end < end:
        tail = {"valid_from": t_end, "valid_to": end, **historical}
    else:
        return created, updates
    # 3-way: the rest of E survives as a copy, so no history is lost.
    created.append(anchor.model_copy(update={"id": f"{anchor.id}~{new.id}", **tail}))
    return created, updates


def supersedes_chain(timeline: list[Fact]) -> list[tuple[str, str, str]]:
    """(later, SUPERSEDES, earlier) for each consecutive pair; rebuilt from scratch every time."""
    ordered = sorted(
        (f for f in timeline if f.status in _ON_CHAIN), key=lambda f: (f.valid_from, f.recorded_at)
    )
    return [
        (later.id, "SUPERSEDES", earlier.id)
        for earlier, later in zip(ordered, ordered[1:], strict=False)
    ]
