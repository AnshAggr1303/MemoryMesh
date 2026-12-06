#!/usr/bin/env python3
"""Run the generated eval on several seeds and report mean and spread (spec 3.4, freeze rule).

  python eval/multiseed.py --dev 1337,7,42 --heldout 2027,99,555 --out eval/results_multiseed.md

Dev seeds are the ones the generator and rules were developed against. Held-out seeds are run
only after the generator is frozen (the freeze commit is recorded in the report). Each seed's
world is generated into a temporary directory and deleted: only the report is written.
"""

import argparse
import json
import statistics
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import config as _config  # noqa: F401  (puts backend on sys.path)
from config import ROOT
from scoring import SYSTEMS, EvalResult, Totals, totals

CATEGORIES = ["current", "as-of", "context", "conflict", "backfill", "dependency"]
DEFAULT_OUT = ROOT / "eval" / "results_multiseed.md"
DEFAULT_CACHE_DIR = ROOT / "eval" / "cache" / "multiseed"
LABELS = {"memorymesh": "MemoryMesh", "baseline": "baseline"}
DEV_SEEDS = (
    1337,
    7,
    42,
)  # the seeds the generator and the rules were developed against
HELDOUT_SEEDS = (2027, 99, 555)  # run only after the freeze, and only as held-out
WATCHED = (
    "eval",
    "backend/app",
)  # a change here after the freeze invalidates the freeze


@dataclass
class SeedResult:
    seed: int
    group: str  # "dev" | "heldout"
    planted: dict[str, tuple[int, int]]  # kind (and "overall") -> matched, total
    qa: dict[str, dict[str, Totals]]  # system -> category -> totals
    caveat: dict[
        str, tuple[int, int]
    ]  # system -> caveats present, caveat questions answered
    stale: dict[str, tuple[int, int]]  # system -> stale answers, answered questions


@dataclass
class Stat:
    mean: float
    sd: float
    min: float
    max: float
    n: int


@dataclass
class Aggregate:
    qa: dict[str, dict[str, Stat]] = field(default_factory=dict)
    planted: dict[str, Stat] = field(default_factory=dict)


def is_frozen(root: Path = ROOT) -> bool:
    """True when nothing under eval/ or backend/app has uncommitted (or untracked) changes."""
    out = subprocess.run(
        ["git", "status", "--porcelain", "--", *WATCHED],
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return not out.strip()


def rates(pairs: list[tuple[int, int]]) -> list[float]:
    """passed / answered per seed; a seed that answered nothing is skipped, never 0%."""
    return [p / a for p, a in pairs if a > 0]


def _stat(values: list[float]) -> Stat | None:
    if not values:
        return None
    sd = statistics.stdev(values) if len(values) > 1 else 0.0  # sample sd (n - 1)
    return Stat(statistics.fmean(values), sd, min(values), max(values), len(values))


def aggregate(results: list[SeedResult]) -> Aggregate:
    agg = Aggregate()
    for system in SYSTEMS:
        cats: dict[str, Stat] = {}
        names = {c for r in results for c in r.qa[system]}
        for cat in sorted(names):
            stat = _stat(rates([(r.qa[system][cat].passed, r.qa[system][cat].answered)
                                for r in results if cat in r.qa[system]]))  # fmt: skip
            if stat:
                cats[cat] = stat
        overall = _stat(
            rates(
                [
                    (
                        sum(t.passed for t in r.qa[system].values()),
                        sum(t.answered for t in r.qa[system].values()),
                    )
                    for r in results
                ]  # fmt: skip
            )
        )
        if overall:
            cats["overall"] = overall
        agg.qa[system] = cats
    for kind in sorted({k for r in results for k in r.planted}):
        stat = _stat(rates([r.planted[kind] for r in results if kind in r.planted]))
        if stat:
            agg.planted[kind] = stat
    return agg


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _cell(stat: Stat | None, per_seed: list[str]) -> str:
    if stat is None:
        return "n/a"
    if stat.n == 1:  # one run says nothing about spread
        return f"{_pct(stat.mean)} (n=1) · {', '.join(per_seed)}"
    return (
        f"{_pct(stat.mean)} ± {_pct(stat.sd)} ({_pct(stat.min)}-{_pct(stat.max)})"
        f" · {', '.join(per_seed)}"
    )


def _per_seed(results: list[SeedResult], system: str, cat: str) -> list[str]:
    out = []
    for r in results:
        if cat == "overall":
            p = sum(t.passed for t in r.qa[system].values())
            a = sum(t.answered for t in r.qa[system].values())
        elif cat in r.qa[system]:
            p, a = r.qa[system][cat].passed, r.qa[system][cat].answered
        else:
            continue
        if a > 0:
            out.append(f"{p}/{a}")
    return out


def _group(title: str, results: list[SeedResult]) -> list[str]:
    agg = aggregate(results)
    seeds = ", ".join(str(r.seed) for r in results)
    lines = [f"## {title} ({seeds})", "", "### Question answering", ""]
    lines += [
        "Pass rate over answered questions, per seed: mean ± sample sd (min-max).",
        "",
    ]
    lines += ["| Category | MemoryMesh | baseline |", "| --- | --- | --- |"]
    for cat in [*CATEGORIES, "overall"]:
        cells = [
            _cell(agg.qa[s].get(cat), _per_seed(results, s, cat))
            for s in ("memorymesh", "baseline")
        ]
        lines.append(f"| {cat} | {cells[0]} | {cells[1]} |")
    errored = {
        s: sum(t.errored for r in results for t in r.qa[s].values())
        for s in ("memorymesh", "baseline")
    }
    lines += [
        "",
        f"**errored** (excluded from every rate, never counted as wrong): "
        f"MemoryMesh {errored['memorymesh']} · baseline {errored['baseline']}",
        "",
    ]
    for title_, attr in (("Caveat recall", "caveat"), ("Stale-answer rate", "stale")):
        parts = []
        for s in ("memorymesh", "baseline"):
            pairs = [getattr(r, attr)[s] for r in results]
            parts.append(f"{LABELS[s]} {', '.join(f'{k}/{n}' for k, n in pairs)}")
        lines.append(f"**{title_}** (per seed): " + " · ".join(parts))
    lines += ["", "### Decision match (planted vs actual)", ""]
    lines += [
        "| Planted kind | Match rate: mean ± sample sd (min-max) | Per seed |",
        "| --- | --- | --- |",
    ]
    kinds = [k for k in sorted(agg.planted) if k != "overall"] + ["overall"]
    for kind in kinds:
        stat = agg.planted.get(kind)
        per = ", ".join(f"{r.planted[kind][0]}/{r.planted[kind][1]}" for r in results
                        if kind in r.planted and r.planted[kind][1] > 0)  # fmt: skip
        body = (
            "n/a"
            if stat is None
            else f"{_pct(stat.mean)} ± {_pct(stat.sd)} ({_pct(stat.min)}-{_pct(stat.max)})"
        )
        lines.append(f"| {kind} | {body} | {per} |")
    lines.append("")
    return lines


def _freeze_lines(held_seeds: str, meta: dict[str, Any]) -> list[str]:
    commit = f"`{meta['freeze_commit']}`"
    if not held_seeds:  # the held-out run is a later step; nothing to claim yet
        return [
            "- **Held-out seeds**: have not been run yet. They are run once, after the generator "
            "is frozen, and reported separately.",
            f"- Commit at the time of this run (not a freeze): {commit}",
        ]
    if meta.get("frozen", True):
        return [
            f"- **Held-out seeds** ({held_seeds}): never run before the generator was frozen.",
            f"- Freeze commit (generator and engine as run, clean tree): {commit}",
        ]
    return [
        f"- **Held-out seeds** ({held_seeds}): **UNFROZEN run**. The tree had uncommitted changes "
        "under eval/ or backend/app, so this run does not establish a freeze and these seeds "
        "are not guaranteed to be held out.",
        f"- Commit at the time of the run (not a freeze): {commit}",
    ]


def render_multiseed(
    dev: list[SeedResult], heldout: list[SeedResult], meta: dict[str, Any]
) -> str:
    dev_seeds = ", ".join(str(r.seed) for r in dev)
    held_seeds = ", ".join(str(r.seed) for r in heldout)
    lines = [
        "# Multi-seed evaluation: MemoryMesh vs RAG with dates",
        "",
        "## Method",
        "",
        f"- **Dev seeds** ({dev_seeds}): the seeds the generator and the rules were "
        "developed against.",
        *_freeze_lines(held_seeds, meta),
        f"- World per seed: {meta['services']} services, {meta['days']} days, "
        f"{meta['questions']} questions at most.",
        f"- Models: {meta['llm_model']} (answers and parsing), {meta['embed_model']} (embeddings).",
        "- Both systems get the same episodes, embeddings, model and answer prompt; only the",
        "  memory layer differs. A question whose LLM call failed is `errored`, retried once, and",
        "  left out of the rates, never counted as wrong.",
        "- Spread is the sample standard deviation (n-1) over seeds, with the min-max range; with",
        "  only a few seeds per group it describes the runs, it is not a confidence interval.",
        "",
    ]
    lines += _group("Dev seeds", dev)
    if heldout:
        lines += _group("Held-out seeds", heldout)
    lines += ["## Reading this", ""]
    lines += [f"- {n}" for n in meta["notes"]]
    lines += ["", "Reproduce:", "", f"`{meta['reproduce']}`"]
    return "\n".join(lines) + "\n"


JSON_LABELS = {"memorymesh": "MemoryMesh", "baseline": "RAG with dates"}


def json_path(md_path: Path) -> Path:
    return md_path.with_suffix(".json")


def _stat_json(
    stat: Stat | None, per_seed: list[tuple[int, int]]
) -> dict[str, Any] | None:
    if stat is None:  # nobody answered: null, never 0%
        return None
    return {
        "mean": stat.mean, "spread": stat.sd, "min": stat.min, "max": stat.max,
        "n": stat.n, "per_seed": [list(p) for p in per_seed if p[1] > 0],
    }  # fmt: skip


def _group_json(results: list[SeedResult]) -> dict[str, Any]:
    agg = aggregate(results)

    def qa_pair(r: SeedResult, s: str, cat: str) -> tuple[int, int] | None:
        if cat == "overall":
            ts = r.qa[s].values()
            return sum(t.passed for t in ts), sum(t.answered for t in ts)
        t = r.qa[s].get(cat)
        return (t.passed, t.answered) if t else None

    qa: dict[str, Any] = {}
    for s in SYSTEMS:
        qa[s] = {}
        for cat in [*CATEGORIES, "overall"]:
            pairs = [p for r in results if (p := qa_pair(r, s, cat))]
            qa[s][cat] = _stat_json(agg.qa[s].get(cat), pairs)
    kinds = [k for k in sorted(agg.planted) if k != "overall"] + ["overall"]
    return {
        "seeds": [r.seed for r in results],
        "qa": qa,
        "errored": {
            s: sum(t.errored for r in results for t in r.qa[s].values())
            for s in SYSTEMS
        },
        "caveat": {s: [list(r.caveat[s]) for r in results] for s in SYSTEMS},
        "stale": {s: [list(r.stale[s]) for r in results] for s in SYSTEMS},
        "decision_match": {
            k: _stat_json(
                agg.planted.get(k), [r.planted[k] for r in results if k in r.planted]
            )
            for k in kinds
        },
    }


def render_report_json(
    dev: list[SeedResult], heldout: list[SeedResult], meta: dict[str, Any]
) -> str:
    """The file the Evaluation page reads (task 8.7); every number on the page comes from here."""
    keys = ("freeze_commit", "frozen", "services", "days", "questions", "llm_model",
            "embed_model", "reproduce")  # fmt: skip
    report = {
        "schema_version": 1,
        "systems": [{"id": s, "label": JSON_LABELS[s]} for s in SYSTEMS],
        "categories": CATEGORIES,
        "method": {k: meta.get(k, True if k == "frozen" else None) for k in keys},
        "notes": meta["notes"],
        "groups": {
            "dev": _group_json(dev),
            "heldout": _group_json(heldout) if heldout else None,
        },
    }
    return json.dumps(report, indent=2) + "\n"


def to_seed_result(seed: int, group: str, result: EvalResult) -> SeedResult:
    rows = result.results
    caveat, stale = {}, {}
    for s in SYSTEMS:
        runs = [r.runs[s] for r in rows if r.runs[s].status == "ok" and r.runs[s].score]
        scored = [r.score for r in runs if r.score and r.score.caveat_ok is not None]
        caveat[s] = (sum(bool(x.caveat_ok) for x in scored), len(scored))
        stale[s] = (sum(bool(r.score and r.score.stale) for r in runs), len(runs))
    planted = dict(result.planted["kinds"]) if result.planted else {}
    if result.planted:
        planted["overall"] = tuple(result.planted["overall"])
    return SeedResult(
        seed, group, {k: (int(v[0]), int(v[1])) for k, v in planted.items()},
        {s: totals(rows, s) for s in SYSTEMS}, caveat, stale,
    )  # fmt: skip


def _seeds(text: str) -> list[int]:
    return [int(x) for x in text.split(",") if x.strip()]


def _embedder_label(configured: str) -> str:
    """The embedder the run really used: the local model unless EMBED_PROVIDER=gemini."""
    from app.config import get_settings

    st = get_settings()
    return (
        f"{st.embed_local_model} (local)"
        if st.embed_provider == "local"
        else configured
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument("--dev", type=_seeds, required=True)
    ap.add_argument("--heldout", type=_seeds, default=[], help="omit until the freeze")
    ap.add_argument("--services", type=int, default=20)
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--questions", type=int, default=40)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--offline", action="store_true", help="never call the network")
    ap.add_argument("--freeze-commit", default=None)
    ap.add_argument(
        "--notes-file", type=Path, default=None, help="extra notes, one per line"
    )
    args = ap.parse_args(argv)
    shared = set(args.dev) & set(args.heldout)
    if shared:  # a held-out seed that was also a dev seed would not be held out
        ap.error(f"seeds {sorted(shared)} are in both --dev and --heldout")
    burned = sorted(set(args.dev) & set(HELDOUT_SEEDS))
    if burned:  # running a held-out seed as a dev seed would use it up
        ap.error(f"seeds {burned} are held-out seeds and cannot be run as --dev")
    leaked = sorted(set(args.heldout) & set(DEV_SEEDS))
    if leaked:
        ap.error(f"seeds {leaked} are dev seeds and cannot be run as --heldout")
    return args


FROZEN_NOTE = (
    "Dev seeds were run while the generator and the labels were being corrected; held-out seeds "
    "were run once, after the freeze commit above, with no change to the generator or the engine."
)
NOTES = [
    "Planted labels are written from the rule table at plant time; matching them is a check of "
    "the engine against the spec, and plants are steered away from ambiguous cases.",
    "Scoring is strict: a less specific answer (3.12 for 3.12.4) is wrong for both systems.",
    "A handful of seeds per group is a small sample: read the ranges, not just the means.",
]


def main(argv: list[str] | None = None, *, transport: Any = None) -> int:
    import generate
    import harness

    args = parse_args(argv)
    commit = (
        args.freeze_commit
        or subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    )
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, list[SeedResult]] = {"dev": [], "heldout": []}
    first: EvalResult | None = None
    for group, seeds in (("dev", args.dev), ("heldout", args.heldout)):
        for seed in seeds:
            with tempfile.TemporaryDirectory(prefix=f"gen-{seed}-") as tmp:
                world = generate.generate(
                    seed, args.services, args.days, args.questions
                )
                generate.write_world(world, Path(tmp))
                run_args = harness.parse_args(
                    ["--set", "generated", "--gen-dir", tmp,
                     "--cache", str(args.cache_dir / f"seed-{seed}.jsonl"),
                     "--out", str(Path(tmp) / "unused.md")]
                    + (["--offline"] if args.offline else [])
                )  # fmt: skip
                result = harness.execute(run_args, transport)
            if result is None:
                print(f"seed {seed}: ingestion failed", file=sys.stderr)
                return 1
            first = first or result
            results[group].append(to_seed_result(seed, group, result))
            print(f"seed {seed} ({group}): {result.requests} LLM requests")
    assert first is not None
    frozen = is_frozen()
    notes = ([FROZEN_NOTE] if frozen and args.heldout else []) + NOTES
    if args.notes_file:
        notes += [
            ln.strip() for ln in args.notes_file.read_text().splitlines() if ln.strip()
        ]
    meta = {
        "freeze_commit": commit,
        "frozen": frozen,
        "services": args.services,
        "days": args.days,
        "questions": args.questions,
        "llm_model": first.config.llm_model,
        "embed_model": _embedder_label(first.config.embed_model),
        "notes": notes,
        "reproduce": (
            f"python eval/multiseed.py --dev {','.join(map(str, args.dev))} "
            + (f"--heldout {','.join(map(str, args.heldout))} " if args.heldout else "")
            + f"--services {args.services} --days {args.days} --questions {args.questions}"
        ),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_multiseed(results["dev"], results["heldout"], meta))
    json_path(args.out).write_text(
        render_report_json(results["dev"], results["heldout"], meta)
    )
    print(f"wrote {args.out} and {json_path(args.out).name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
