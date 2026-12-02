"""The deterministic scorer and per-category totals (spec 3.3). PURE: no I/O beyond load_truth."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import config as _config  # noqa: F401  (puts backend on sys.path)
import yaml
from config import EVAL_NOW

from app.registry import load_registry
from app.seed import load_expected
from app.write.values import normalise

Truth = dict[tuple[str, str, str], list[tuple[str, datetime, datetime | None]]]
SYSTEMS = ("memorymesh", "baseline")


@dataclass
class Outcome:
    value: str | None
    caveats: list[str] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)


@dataclass
class Score:
    passed: bool
    stale: bool
    caveat_ok: bool | None


@dataclass
class Totals:
    passed: int
    answered: int
    errored: int
    total: int


@dataclass
class SystemRun:
    status: str  # "ok" or "errored"
    outcome: Outcome | None
    score: Score | None


@dataclass
class QuestionResult:
    question: dict[str, Any]
    runs: dict[str, SystemRun]


@dataclass
class EvalResult:
    config: Any
    ingest: str
    results: list[QuestionResult]
    planted: dict[str, Any] | None = None  # generated worlds: planted decisions vs the actual ones
    reproduce: str | None = None
    requests: int = 0  # LLM requests this run made (0 when it replayed from the cache)


def load_truth(path: Path | None = None) -> Truth:
    """Every value that was ever true per (entity, predicate, context); rejected ones never were.

    No path: the seed (final_facts of seed/expected.yaml). A path: a generated truth.yaml.
    """
    truth: Truth = {}
    reg = load_registry()
    if path is None:
        for f in load_expected()["final_facts"]:
            if f["status"] == "rejected":
                continue
            entity, predicate = f["key"].split("/")
            vtype = reg.predicates[predicate].value_type
            truth.setdefault((entity, predicate, f["context"]), []).append(
                (normalise(str(f["value"]), vtype), f["valid_from"], f["valid_to"])
            )
        return truth
    for key, rows in yaml.safe_load(path.read_text()).items():
        entity, predicate, context = key.split("/")
        vtype = reg.predicates[predicate].value_type
        truth[(entity, predicate, context)] = [
            (
                normalise(str(r["value"]), vtype),
                _day(str(r["valid_from"])),
                None if r["valid_to"] is None else _day(str(r["valid_to"])),
            )
            for r in rows
        ]
    return truth


def _day(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def _asked_at(question: dict[str, Any], now: datetime) -> datetime:
    return _day(str(question["as_of"])) if question.get("as_of") else now


def _vtype(key: str) -> str:
    return load_registry().predicates[key.split("/")[1]].value_type


def _same(a: str | None, b: str | None, vtype: str) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return normalise(str(a), vtype) == normalise(str(b), vtype)


def _valid_then(
    intervals: list[tuple[str, datetime, datetime | None]], value: str, at: datetime
) -> bool:
    return any(v == value and f <= at and (t is None or at < t) for v, f, t in intervals)


def score(
    question: dict[str, Any], outcome: Outcome, truth: Truth, now: datetime = EVAL_NOW
) -> Score:
    vtype = _vtype(question["key"])
    passed = _same(outcome.value, question.get("expected_value"), vtype)
    stale = False
    if not passed and outcome.value is not None:
        entity, predicate, context = question["key"].split("/")
        intervals = truth.get((entity, predicate, context), [])
        value = normalise(str(outcome.value), vtype)
        at = _asked_at(question, now)
        # Stale: true at some other time, but not at the time asked.
        stale = any(v == value for v, _, _ in intervals) and not _valid_then(intervals, value, at)
    caveat_ok: bool | None = None
    if question.get("expected_caveat"):
        needle = {"needs_review": "may be outdated", "disputed": "disputed"}[
            question["expected_caveat"]
        ]
        caveat_ok = any(needle in c.lower() for c in outcome.caveats)
    return Score(passed, stale, caveat_ok)


def totals(results: list[QuestionResult], system: str) -> dict[str, Totals]:
    """passed / answered per category; an errored question leaves `answered`, it is never wrong."""
    out: dict[str, Totals] = {}
    for r in results:
        t = out.setdefault(r.question["category"], Totals(0, 0, 0, 0))
        run = r.runs[system]
        t.total += 1
        if run.status == "errored":
            t.errored += 1
        else:
            t.answered += 1
            t.passed += bool(run.score and run.score.passed)
    return out
