"""Hand-made SeedResults for the multi-seed report tests (task 4.4). Import after `evalpath`."""

from typing import Any

import evalpath  # noqa: F401
from scoring import Totals  # type: ignore[import-not-found]

CATEGORIES = ["current", "as-of", "context", "conflict", "backfill", "dependency"]


def tot(passed: int, answered: int, errored: int = 0) -> Totals:
    return Totals(passed=passed, answered=answered, errored=errored, total=answered + errored)


def seed_result(
    seed: int,
    group: str = "dev",
    mm: dict[str, Totals] | None = None,
    bl: dict[str, Totals] | None = None,
    planted: dict[str, tuple[int, int]] | None = None,
    caveat: dict[str, tuple[int, int]] | None = None,
    stale: dict[str, tuple[int, int]] | None = None,
) -> Any:
    from multiseed import SeedResult  # type: ignore[import-not-found]

    return SeedResult(
        seed=seed,
        group=group,
        planted=planted or {"base": (1, 1), "overall": (1, 1)},
        qa={"memorymesh": mm or {"current": tot(1, 1)}, "baseline": bl or {"current": tot(1, 1)}},
        caveat=caveat or {"memorymesh": (1, 1), "baseline": (0, 1)},
        stale=stale or {"memorymesh": (0, 1), "baseline": (1, 1)},
    )


def meta(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "freeze_commit": "abc1234def5678",
        "services": 17,
        "days": 123,
        "questions": 31,
        "llm_model": "model-x",
        "embed_model": "embed-y",
        "notes": ["Note one is honest.", "Note two caveats the small n."],
        "reproduce": "python eval/multiseed.py --dev 1337,7,42 --heldout 2027,99,555",
    }
    return {**base, **kw}
