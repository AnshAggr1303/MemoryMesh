"""Value normalisation and relation (spec 2D). Rules are PURE; only `relation` may call a judge."""

import copy
import math
import re
from typing import Any, Protocol

from app.config import THRESHOLDS
from app.models import Predicate, Relation

_DOTTED = re.compile(r"\d+(?:\.\d+)*")
_TRUE = {"yes", "true", "y", "1"}
_FALSE = {"no", "false", "n", "0"}
_JUDGE_RELATIONS = {
    Relation.same,
    Relation.refines,
    Relation.generalizes,
    Relation.different,
    Relation.compatible,
}


class Judge(Protocol):
    async def __call__(self, predicate: Predicate, old: str, new: str) -> dict[str, Any]: ...


def normalise(value: str, value_type: str) -> str:
    text = " ".join(value.lower().split())
    if value_type == "version":
        m = _DOTTED.search(text)
        return m.group(0) if m else text
    if value_type == "number":
        try:
            num = float(text)
        except ValueError:
            return text
        if not math.isfinite(num):
            return text  # nan/inf/1e400 are not comparable numbers
        return str(int(num)) if num == int(num) else repr(num)
    if value_type == "bool":
        return "true" if text in _TRUE else "false" if text in _FALSE else text
    return text


def rule_relation(old: str, new: str, value_type: str) -> Relation | None:
    """Relation of two normalised values; None means the rules can't tell (ask the judge)."""
    if old == new:
        return Relation.same
    if value_type == "version":
        if not (_DOTTED.fullmatch(old) and _DOTTED.fullmatch(new)):
            return None
        o, n = old.split("."), new.split(".")
        if n[: len(o)] == o:
            return Relation.refines
        if o[: len(n)] == n:
            return Relation.generalizes
        return Relation.different
    if value_type in ("number", "bool"):
        return Relation.different
    return None


async def relation(
    new: str,
    old: str,
    pred: Predicate,
    judge: Judge,
    min_conf: float = THRESHOLDS.JUDGE_MIN_CONF,
) -> tuple[Relation, dict[str, Any] | None]:
    """Rules first; the judge is asked at most once, and any doubt becomes `unclear`."""
    ruled = rule_relation(
        normalise(old, pred.value_type), normalise(new, pred.value_type), pred.value_type
    )
    if ruled is not None:
        return ruled, None
    try:
        verdict = await judge(pred, old, new)
        rel = Relation(verdict["relation"])
        confidence = float(verdict["confidence"])
    except Exception:  # a timeout or bad JSON must never overwrite a fact (spec 2D)
        return Relation.unclear, None
    if rel not in _JUDGE_RELATIONS or confidence < min_conf:
        return Relation.unclear, verdict
    return rel, verdict


class CachingJudge:
    """Asks the inner judge once per (predicate, old, new); a failed call is never remembered.

    The key is directed (refines is not generalizes) and uses normalised values. Kept in memory:
    the set of distinct string pairs is small, and the LLM client caches the answers on disk.
    """

    def __init__(self, inner: Judge) -> None:
        self._inner = inner
        self._seen: dict[tuple[str, str, str], dict[str, Any]] = {}

    async def __call__(self, predicate: Predicate, old: str, new: str) -> dict[str, Any]:
        key = (
            predicate.name,
            normalise(old, predicate.value_type),
            normalise(new, predicate.value_type),
        )
        if key not in self._seen:
            self._seen[key] = await self._inner(predicate, old, new)
        return copy.deepcopy(self._seen[key])  # callers must not be able to edit the cache
