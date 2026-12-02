#!/usr/bin/env python3
"""Synthetic world generator (spec 3.4): data the rules were never tuned on.

  python eval/generate.py --seed 1337 --services 20 --days 180 [--questions 40] [--out DIR]

Ground truth first: every service x predicate gets change points over the window and values
from version ladders. Episodes are rendered from that truth, with planted extras whose expected
decisions are written down at planting time from the rule table (spec 1.1), never by running
the engine. Questions come from the truth with their own RNG stream and template file. The
output is byte-identical for a given seed: sorted YAML, LF newlines, no timestamps.
"""

import argparse
import random
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
START = date(2026, 1, 1)
LADDERS = {
    "runs_python": ["3.8", "3.9", "3.10", "3.11", "3.12"],
    "runs_postgres": ["12", "13", "14", "15", "16"],
}
NAMES = [
    "orders-api", "billing-worker", "inventory-api", "search-gateway", "catalog-service",
    "checkout-api", "notifications", "shipping-api", "auth-service", "reports-worker",
    "payments-core", "ledger-api", "email-sender", "media-resizer", "pricing-api",
    "recommender", "analytics-api", "fraud-check", "gateway-edge", "loyalty-api",
]  # fmt: skip
# Trust >= 0.90, so a stale claim from a 0.50 source clears REJECT_GAP even after some decay.
CHANGE_SOURCES = ["deploy_log", "runbook", "ops_chat"]
CORROBORATORS = ["deploy_log", "runbook", "ops_chat", "health_check"]
QUOTAS = [  # spec 3.4: planted extras as a fraction of the changes
    ("corroboration", 0.30),
    ("stale_low_trust", 0.15),
    ("late_correction", 0.10),
    ("same_day_contradiction", 0.05),
    ("refinement", 0.10),
]
CONFLICT_KINDS = {"stale_low_trust", "late_correction", "same_day_contradiction", "refinement"}
LIBS = ["foo", "bar-lib", "baz-sdk", "qux-client", "zeta-utils", "omega-sdk"]
DEP_SHARE = 0.6  # the share of services that get a verified-compatible claim relying on Python
QUESTION_WEIGHTS = {  # spec 3.4 mix: current is at most a quarter of the questions
    "current": 0.20, "as-of": 0.25, "context": 0.10,
    "conflict": 0.20, "backfill": 0.10, "dependency": 0.15,
}  # fmt: skip
MIN_GAP, MAX_GAP, TAIL = 20, 60, 8  # days between changes; room left after the last for a plant


@dataclass
class World:
    episodes: list[dict[str, Any]] = field(default_factory=list)
    claims: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    labels: dict[str, dict[str, Any]] = field(default_factory=dict)
    truth: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    questions: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Change:
    svc: str
    pred: str
    day: int
    value: str
    first: bool
    kind: str | None = None  # the planted extra attached to this change


@dataclass
class Ep:
    day: int
    seq: int
    stype: str
    sname: str | None
    kind: str
    types: list[str]
    rules: list[str]
    svc: str
    pred: str
    ctx: str
    value: str
    template: str = "change"  # change | late | dependency
    dep_value: str | None = None  # dependency: the python value the claim relies on
    valid_from: int | None = None  # claim start in days; the episode's own day when None
    valid_to: int | None = None
    mode: str = "implicit"


def _load(name: str) -> Any:
    return yaml.safe_load((HERE / "templates" / name).read_text())


def _names(n: int) -> list[str]:
    return [NAMES[i] if i < len(NAMES) else f"svc-{i:03d}" for i in range(n)]


def _iso(offset: int | None) -> str | None:
    return None if offset is None else (START + timedelta(days=offset)).isoformat()


def _other(rng: random.Random, ladder: list[str], *avoid: str) -> str:
    return rng.choice([v for v in ladder if v not in avoid])


def _plan_changes(rng: random.Random, services: list[str], days: int) -> list[Change]:
    changes: list[Change] = []
    for svc in services:
        for pred, ladder in LADDERS.items():
            day = rng.randint(0, min(10, max(days // 4, 1)))
            value = rng.choice(ladder)
            changes.append(Change(svc, pred, day, value, True))
            while True:
                day += rng.randint(MIN_GAP, MAX_GAP)
                if day > days - TAIL or rng.random() > 0.8:
                    break
                value = _other(rng, ladder, value)
                changes.append(Change(svc, pred, day, value, False))
    return changes


def _assign_kinds(rng: random.Random, changes: list[Change]) -> None:
    """Exact quotas of the real changes, shuffled, so the rates hold whatever the seed."""
    real = [c for c in changes if not c.first]
    kinds: list[str | None] = []
    for kind, p in QUOTAS:
        kinds += [kind] * round(p * len(real))
    kinds += [None] * max(0, len(real) - len(kinds))
    rng.shuffle(kinds)
    for c, planted in zip(real, kinds, strict=False):
        c.kind = planted
    prev: dict[tuple[str, str], Change] = {}
    for c in changes:
        before = prev.get((c.svc, c.pred))
        # A late correction splits the interval before it, which must not be a refined one.
        if c.kind == "late_correction" and before is not None and before.kind == "refinement":
            c.kind = None
        prev[(c.svc, c.pred)] = c


def _plan_episodes(
    rng: random.Random, changes: list[Change], services: list[str], days: int
) -> tuple[list[Ep], dict[str, list[dict[str, Any]]], dict[str, list[Any]]]:
    """Episodes, ground-truth intervals and question seeds, with each plant's expected decision.

    Labels follow the rule table (spec 1.1), three rules doing most of the work:
    - R5: a change back to a value held as *rejected* (a stale plant, or the loser of a dispute)
      from another source is a REVIVE, so such plants are avoided or labelled as revivals;
    - R10 then R13: a same-day dispute stays open only if both sides are within RESOLVE_GAP, and a
      later corroboration lifts the winner at least RESOLVE_GAP above the loser;
    - R12: a late correction describes an interval inside a *closed* earlier interval.
    """
    eps: list[Ep] = []
    truth: dict[str, list[dict[str, Any]]] = {}
    extras: dict[str, list[Any]] = {"backfill": [], "deps": []}
    seq = 0

    def add(day: int, stype: str, kind: str, types: list[str], rules: list[str], c: Change,
            value: str, ctx: str = "prod", **kw: Any) -> None:  # fmt: skip
        nonlocal seq
        seq += 1
        mode = kw.pop("mode", None) or rng.choice(["stated", "relative", "implicit"])
        eps.append(Ep(day, seq, stype, kw.pop("sname", None), kind, types, rules,
                      c.svc, c.pred, ctx, value, mode=mode, **kw))  # fmt: skip

    by_key: dict[tuple[str, str], list[Change]] = {}
    for c in changes:
        by_key.setdefault((c.svc, c.pred), []).append(c)
    for (svc, pred), cs in by_key.items():
        ladder = LADDERS[pred]
        iv: list[dict[str, Any]] = []
        # Values the engine will hold as rejected facts (stale plants, losing sides of a dispute):
        # R5 revives them when the same value comes back from another source.
        rejected: set[str] = set()
        for i, c in enumerate(cs):
            if iv:
                iv[-1]["valid_to"] = c.day
            # Keep each plant's label unambiguous: no plant that would itself be a revival, and no
            # same-day dispute on a revival (its boosted confidence would settle it at once).
            if c.kind == "stale_low_trust" and cs[i - 1].value in rejected:
                c.kind = None
            if c.kind == "same_day_contradiction":
                free = [v for v in ladder if v not in (c.value, cs[i - 1].value, *rejected)]
                if c.value in rejected or not free:
                    c.kind = None
            if c.kind == "late_correction" and not [
                v for v in ladder if v not in (cs[i - 1].value, c.value, *rejected)
            ]:
                c.kind = None
            types, rules = (["NEW"], ["R0"]) if c.first else (["SUPERSEDE"], ["R11"])
            if c.value in rejected:  # back to a rejected value, from another source: R5
                types, rules = ["REVIVE"], ["R5"]
            # A same-day dispute must stay open: both sides within RESOLVE_GAP, so a 0.90 source.
            pool = ["runbook", "ops_chat"] if c.kind == "same_day_contradiction" else CHANGE_SOURCES
            source = rng.choice(pool)
            add(c.day, source, "base", types, rules, c, c.value)
            base_name = source  # the source type stands in for the name until rendering
            if c.kind == "corroboration":
                other = rng.choice([s for s in CORROBORATORS if s != base_name])
                add(
                    c.day + rng.randint(1, 5),
                    other,
                    "corroboration",
                    ["DUPLICATE"],
                    ["R3"],
                    c,
                    c.value,
                )
            elif c.kind == "stale_low_trust":
                add(
                    c.day + rng.randint(1, 7),
                    "intern_slack",
                    "stale_low_trust",
                    ["REJECT"],
                    ["R6"],
                    c,
                    cs[i - 1].value,
                )
                rejected.add(cs[i - 1].value)
            elif c.kind == "same_day_contradiction":
                wrong = _other(rng, ladder, c.value, cs[i - 1].value, *rejected)
                rejected.add(wrong)  # the loser of the dispute is a rejected fact from now on
                add(c.day, "monitoring", "same_day_contradiction", ["DISPUTE"], ["R10"], c, wrong)
                add(c.day + rng.randint(1, 3), "health_check", "same_day_contradiction",
                    ["DUPLICATE", "RESOLVE"], ["R3", "R13"], c, c.value)  # fmt: skip
            elif c.kind == "late_correction":
                prev = cs[i - 1]
                a, b = prev.day + 9, prev.day + 13  # inside the previous interval, after any plant
                x = _other(rng, ladder, prev.value, c.value, *rejected)
                late_day = c.day + rng.randint(1, 5)
                add(late_day, "deploy_log", "late_correction", ["BACKFILL"], ["R12"], c, x,
                    template="late", valid_from=a, valid_to=b, mode="stated")  # fmt: skip
                extras["backfill"].append((f"{svc}/{pred}/prod", a, b, x))
                last = iv[-1]  # [V, from, c.day) becomes V, X, V
                iv[-1:] = [
                    {"value": last["value"], "valid_from": last["valid_from"], "valid_to": a},
                    {"value": x, "valid_from": a, "valid_to": b},
                    {"value": last["value"], "valid_from": b, "valid_to": c.day},
                ]
            if c.kind == "refinement":
                r = c.day + rng.randint(1, 7)
                patch = f"{c.value}.{rng.randint(1, 9)}"
                add(
                    r,
                    rng.choice(["deploy_log", "health_check"]),
                    "refinement",
                    ["REFINE"],
                    ["R8"],
                    c,
                    patch,
                )
                iv.append({"value": c.value, "valid_from": c.day, "valid_to": r})
                iv.append({"value": patch, "valid_from": r, "valid_to": None})
            else:
                iv.append({"value": c.value, "valid_from": c.day, "valid_to": None})
        truth[f"{svc}/{pred}/prod"] = iv
        if pred == "runs_python" and rng.random() < DEP_SHARE:
            _plan_dependency(rng, cs, days, add, truth, extras)
        # Some services also run staging, with a value of their own (COEXIST beside the prod fact).
        if services.index(svc) % 3 == 0:
            first = cs[0]
            sv = _other(rng, ladder, first.value)
            add(
                first.day + 2,
                "deploy_log",
                "staging",
                ["COEXIST"],
                ["R1"],
                first,
                sv,
                ctx="staging",
            )
            truth[f"{svc}/{pred}/staging"] = [
                {"value": sv, "valid_from": first.day + 2, "valid_to": None}
            ]
    return eps, truth, extras


def _plan_dependency(
    rng: random.Random, cs: list[Change], days: int, add: Any,
    truth: dict[str, list[dict[str, Any]]], extras: dict[str, list[Any]],
) -> None:  # fmt: skip
    """A library verified while the python value is current; the engine flags it needs_review
    exactly when the service's python key changes later (spec 1.6 propagation)."""
    eligible = []
    for i, c in enumerate(cs):
        nxt = cs[i + 1].day if i + 1 < len(cs) else days
        # A single open python fact to depend on: no refinement of it, and 20 days of room.
        if c.kind != "refinement" and nxt - c.day >= 20:
            eligible.append(i)
    if not eligible:
        return
    i = rng.choice(eligible)
    c = cs[i]
    day, lib = c.day + rng.randint(14, 18), rng.choice(LIBS)
    dep = Change(c.svc, "verified_compatible", day, lib, False)
    add(day, "qa_note", "dependency", ["NEW"], ["R0"], dep, lib, template="dependency",
        dep_value=c.value, mode="implicit")  # fmt: skip
    truth[f"{c.svc}/verified_compatible/prod"] = [
        {"value": lib, "valid_from": day, "valid_to": None}
    ]
    extras["deps"].append({"svc": c.svc, "lib": lib, "day": day, "flagged": i + 1 < len(cs)})


def _render(eps: list[Ep], tpl: dict[str, Any], rng: random.Random) -> World:
    world = World()
    eps = sorted(eps, key=lambda e: (e.day, e.seq))
    for n, e in enumerate(eps, start=1):
        eid = f"G{n:04d}"
        name = e.sname or tpl["sources"][e.stype].format(service=e.svc)
        vf = e.day if e.valid_from is None else e.valid_from
        tech = tpl["tech"].get(e.pred, "Python")  # a dependency relies on Python
        fields = {"service": e.svc, "tech": tech, "value": e.value, "context": e.ctx,
                  "date": _iso(vf), "date_to": _iso(e.valid_to), "ticket": n}  # fmt: skip
        if e.template == "dependency":
            fields.update(lib=e.value, value=e.dep_value)
            variants = tpl["dependency"]
        else:
            variants = tpl["late"] if e.template == "late" else tpl["change"][e.mode]
        v = rng.choice(variants)
        text, evidence = v["text"].format(**fields), v["evidence"].format(**fields)
        assert evidence in text, f"{eid}: evidence is not in the text"
        claim: dict[str, Any] = {
            "subject": e.svc, "predicate": e.pred, "object": e.value, "context": e.ctx,
            "valid_from": _iso(vf), "time_basis": "stated" if e.template == "late" else e.mode,
            "precision": "day", "extraction_confidence": 1.0, "evidence": evidence,
        }  # fmt: skip
        if e.valid_to is not None:
            claim["valid_to"] = _iso(e.valid_to)
        if e.template == "dependency":
            claim["depends_on"] = [
                {"entity": e.svc, "predicate": "runs_python", "value": e.dep_value}
            ]
        world.episodes.append({"id": eid, "occurred_at": _iso(e.day), "source_name": name,
                               "source_type": e.stype, "text": text})  # fmt: skip
        world.claims[eid] = [claim]
        world.labels[eid] = {"planted": e.kind, "types": e.types, "rules": e.rules}
    return world


def _iv_points(iv: list[dict[str, Any]]) -> list[int]:
    pts: list[int] = []
    for r in iv:
        pts += [r["valid_from"]] + ([r["valid_to"]] if r["valid_to"] is not None else [])
    return pts


def _value_at(iv: list[dict[str, Any]], day: int) -> str | None:
    for r in iv:
        if r["valid_from"] <= day and (r["valid_to"] is None or day < r["valid_to"]):
            return str(r["value"])
    return None


def _date_text(day: int) -> str:
    d = START + timedelta(days=day)
    return f"{d.day} {d:%b %Y}"


def _allocate(limit: int) -> dict[str, int]:
    want = {cat: round(w * limit) for cat, w in QUESTION_WEIGHTS.items()}
    while sum(want.values()) > limit:  # rounding must never exceed the limit
        want[max(want, key=lambda c: want[c])] -= 1
    return want


def _questions(
    seed: int, truth: dict[str, list[dict[str, Any]]], tpl: dict[str, Any],
    conflict_keys: set[str], extras: dict[str, list[Any]], days: int, limit: int,
) -> list[dict[str, Any]]:  # fmt: skip
    """Questions from the truth, with their own RNG stream: the episodes never depend on them."""
    rng = random.Random(f"{seed}:questions")
    qt = _load("questions.yaml")
    tech = tpl["tech"]
    want = _allocate(limit)
    version_keys = sorted(k for k in truth if k.split("/")[1] in LADDERS)
    prod = [k for k in version_keys if k.endswith("/prod")]
    staging = [k for k in version_keys if k.endswith("/staging")]
    plain = [k for k in prod if k not in conflict_keys]
    conflict = sorted(k for k in conflict_keys if k in truth)
    out: list[dict[str, Any]] = []

    def version_question(cat: str, key: str, as_of_day: int | None = None) -> dict[str, Any] | None:
        svc, pred, ctx = key.split("/")
        fields = {"service": svc, "tech": tech[pred], "context": ctx}
        iv = truth[key]
        q: dict[str, Any] = {"category": cat, "key": key}
        if as_of_day is None and cat == "as-of":
            pts = _iv_points(iv)
            ok = [d for d in range(days + 1) if all(abs(d - p) > 1 for p in pts)]
            if not ok:
                return None
            as_of_day = rng.choice(ok)
        if as_of_day is not None:
            fields["date"] = _date_text(as_of_day)
            q.update(type="as_of", as_of=_iso(as_of_day), expected_value=_value_at(iv, as_of_day))
        else:
            q.update(type="current", expected_value=str(iv[-1]["value"]))
        q["question"] = rng.choice(qt[cat]).format(**fields)
        return q

    for cat, pool in (
        ("current", plain),
        ("as-of", prod),
        ("context", staging),
        ("conflict", conflict),
    ):
        pool = list(pool)
        rng.shuffle(pool)
        for key in pool[: want[cat]]:
            q = version_question(cat, key)
            if q:
                out.append(q)
    backfill = list(extras["backfill"])
    rng.shuffle(backfill)
    for key, a, _b, _x in backfill[: want["backfill"]]:
        # Two days into the corrected interval [a, b): not adjacent to either change point.
        q = version_question("backfill", key, a + 2)
        if q:
            out.append(q)
    out += _dependency_questions(rng, extras["deps"], qt["dependency"], want["dependency"], days)
    # "current" is capped, never padded: drop surplus current questions until it is <= 25%.
    while sum(q["category"] == "current" for q in out) * 4 > len(out):
        last = max(i for i, q in enumerate(out) if q["category"] == "current")
        del out[last]
    for n, q in enumerate(out, start=1):
        q["id"] = f"q{n}"
    return out


def _dependency_questions(
    rng: random.Random, deps: list[dict[str, Any]], templates: dict[str, Any], n: int, days: int
) -> list[dict[str, Any]]:
    if not deps or n <= 0:
        return []
    pool = list(deps)
    rng.shuffle(pool)
    # Both outcomes must be asked: put one flagged and one unflagged service first if they exist.
    first = [next((d for d in pool if d["flagged"] == f), None) for f in (True, False)]
    ordered = [d for d in first if d] + [d for d in pool if d not in first]
    n_current = min((n + 1) // 2, len(ordered))  # never ask about one service twice
    n_before = (n - n_current) // 2
    out: list[dict[str, Any]] = []
    for k in range(n):
        dep = ordered[k % len(ordered)]
        svc, lib, day = dep["svc"], dep["lib"], dep["day"]
        q: dict[str, Any] = {"category": "dependency", "key": f"{svc}/verified_compatible/prod"}
        fields = {"service": svc, "lib": lib}
        if k < n_current:
            q.update(type="current", expected_value=lib)
            if dep["flagged"]:  # its python base changed after the verification
                q["expected_caveat"] = "needs_review"
            template = templates["current"]
        else:
            before = k - n_current < n_before
            span = range(day - 1) if before else range(day + 2, days + 1)
            if not span:
                continue
            at = rng.choice(span)
            fields["date"] = _date_text(at)
            q.update(type="as_of", as_of=_iso(at), expected_value=None if before else lib)
            template = templates["as-of"]
        q["question"] = rng.choice(template).format(**fields)
        out.append(q)
    return out


def generate(seed: int, services: int = 20, days: int = 180, questions: int = 40) -> World:
    tpl = _load("episodes.yaml")
    rng = random.Random(f"{seed}:episodes")
    names = _names(services)
    changes = _plan_changes(rng, names, days)
    _assign_kinds(rng, changes)
    eps, truth, extras = _plan_episodes(rng, changes, names, days)
    world = _render(eps, tpl, rng)
    conflict_keys = {f"{c.svc}/{c.pred}/prod" for c in changes if c.kind in CONFLICT_KINDS}
    world.truth = {
        k: [
            {
                "value": r["value"],
                "valid_from": _iso(r["valid_from"]),
                "valid_to": _iso(r["valid_to"]),
            }
            for r in iv
        ]  # fmt: skip
        for k, iv in truth.items()
    }
    world.questions = _questions(seed, truth, tpl, conflict_keys, extras, days, questions)
    return world


def _dump(data: Any) -> str:
    return yaml.safe_dump(
        data, sort_keys=True, default_flow_style=False, allow_unicode=True, width=1000
    )


def write_world(world: World, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "episodes.yaml": {"episodes": world.episodes},
        "claims.yaml": {"claims": world.claims},
        "labels.yaml": world.labels,
        "truth.yaml": world.truth,
        "questions.yaml": {"questions": world.questions},
    }
    for name, data in files.items():
        (out / name).write_bytes(_dump(data).encode())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--services", type=int, default=20)
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--questions", type=int, default=40, help="at most this many questions")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    out = args.out or HERE / "generated" / f"seed-{args.seed}"
    world = generate(args.seed, args.services, args.days, args.questions)
    write_world(world, out)
    print(f"wrote {len(world.episodes)} episodes, {len(world.questions)} questions to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
