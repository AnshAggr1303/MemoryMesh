"""Builders and readers for the generator tests (task 4.4). Import after `evalpath`.

Everything is read back from the files `write_world` writes, so the tests pin the file format
and never depend on the shape of the in-memory World.
"""

import tempfile
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401  (side effect: <repo>/eval on sys.path)
import yaml

FILES = ["episodes.yaml", "claims.yaml", "labels.yaml", "truth.yaml", "questions.yaml"]
KINDS = [
    "base",
    "corroboration",
    "stale_low_trust",
    "late_correction",
    "same_day_contradiction",
    "refinement",
    "staging",
    "dependency",
]
# Spec 3.4 fractions of changes; staging has no fraction.
RATES = {
    "corroboration": 0.30,
    "stale_low_trust": 0.15,
    "late_correction": 0.10,
    "same_day_contradiction": 0.05,
    "refinement": 0.10,
}
START = date(2026, 1, 1)
_KEEP: list[Any] = []  # keeps the temp dirs alive for the whole test session


def write(seed: int = 1337, **kw: Any) -> Path:
    """Generate a world and write it to a fresh directory."""
    import generate  # type: ignore[import-not-found]

    out = Path(tempfile.mkdtemp(prefix="gen-"))
    _KEEP.append(out)
    generate.write_world(generate.generate(seed, **kw), out)
    return out


@cache
def world_dir(seed: int = 1337, services: int = 20, days: int = 180, questions: int = 40) -> Path:
    return write(seed, services=services, days=days, questions=questions)


def load(directory: Path, name: str) -> Any:
    return yaml.safe_load((directory / name).read_text())


def d(value: Any) -> date:
    """A YAML date as a date, whether the file quoted it or not."""
    return date.fromisoformat(str(value)[:10])


class World:
    """The loaded files of one generated world."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.episodes: list[dict[str, Any]] = load(directory, "episodes.yaml")["episodes"]
        self.claims: dict[str, list[dict[str, Any]]] = load(directory, "claims.yaml")["claims"]
        # labels.yaml is read literally: a top-level mapping episode id -> label.
        self.labels: dict[str, dict[str, Any]] = load(directory, "labels.yaml")
        self.truth: dict[str, list[dict[str, Any]]] = load(directory, "truth.yaml")
        self.questions: list[dict[str, Any]] = load(directory, "questions.yaml")["questions"]
        self.by_id = {e["id"]: e for e in self.episodes}

    def ids(self, kind: str) -> list[str]:
        return [i for i, lab in self.labels.items() if lab["planted"] == kind]

    def claim_of(self, ep_id: str) -> dict[str, Any]:
        return self.claims[ep_id][0]

    def key_of(self, ep_id: str) -> str:
        c = self.claim_of(ep_id)
        return f"{c['subject']}/{c['predicate']}/{c['context']}"

    def order(self, ep_id: str) -> tuple[date, str]:
        return (d(self.by_id[ep_id]["occurred_at"]), ep_id)


@cache
def world(seed: int = 1337, services: int = 20, days: int = 180, questions: int = 40) -> World:
    return World(world_dir(seed, services, days, questions))


def default_world() -> World:
    return world()


def tiny_world() -> World:
    return world(1337, 3, 40, 8)
