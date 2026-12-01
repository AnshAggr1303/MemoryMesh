"""Compare extracted claims with hand-checked ones (spec 3.2 done-when). Pure.

The signature leaves out extraction_confidence and evidence on purpose: the seed records 1.0 for
the hedged E6 so the trust gap alone triggers R6, while the real model rightly reports less.
"""

from collections import Counter
from typing import Any

from app.models import Claim
from app.registry import Registry, load_registry
from app.write.resolve import normalise_name
from app.write.values import normalise


def _value_type(registry: Registry, predicate: str) -> str:
    pred = registry.predicates.get(predicate)
    return pred.value_type if pred else "string"


def signature(claim: Claim, registry: Registry | None = None) -> tuple[Any, ...]:
    reg = registry or load_registry()
    deps = frozenset(
        (
            normalise_name(d.entity),
            d.predicate,
            normalise(d.value, _value_type(reg, d.predicate)) if d.value is not None else None,
        )
        for d in claim.depends_on
    )
    return (
        normalise_name(claim.subject),
        claim.predicate,
        normalise(claim.object, _value_type(reg, claim.predicate)),
        claim.context,
        claim.valid_from,
        claim.valid_to,
        claim.time_basis.value,
        claim.precision.value,
        deps,
    )


def _show(sig: tuple[Any, ...]) -> str:
    subject, predicate, value, context, valid_from, valid_to, basis, precision, deps = sig
    window = f"{valid_from:%Y-%m-%d}" if valid_from else "?"
    if valid_to:
        window += f"..{valid_to:%Y-%m-%d}"
    extra = f" depends_on={sorted(map(str, deps))}" if deps else ""
    return f"{subject} {predicate}={value} [{context}] {window} ({basis}/{precision}){extra}"


def diff(
    extracted: list[Claim], expected: list[Claim], registry: Registry | None = None
) -> list[str]:
    """[] when both lists describe the same claims (order-free, counts compared)."""
    reg = registry or load_registry()
    got = Counter(signature(c, reg) for c in extracted)
    want = Counter(signature(c, reg) for c in expected)
    lines = [f"missing: {_show(s)}" for s in (want - got).elements()]
    lines += [f"unexpected: {_show(s)}" for s in (got - want).elements()]
    return lines
