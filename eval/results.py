"""eval/results.md: a per-question table, a totals line per category, and the headline metrics.

No timestamps and no ids: the same cache must give a byte-identical file.
"""

import config as _config  # noqa: F401  (puts backend on sys.path)
from scoring import SYSTEMS, EvalResult, SystemRun, totals

CATEGORIES = ["current", "as-of", "context", "conflict", "dependency"]
OK, BAD, WARN = "✅", "❌", "⚠️"
NAMES = {"memorymesh": "MemoryMesh", "baseline": "baseline"}


def _cell(text: object) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _value(run: SystemRun) -> str:
    if run.status == "errored" or run.outcome is None:
        return "ERRORED"
    return "null" if run.outcome.value is None else _cell(run.outcome.value)


def _mark(run: SystemRun) -> str:
    if run.status == "errored" or run.score is None:
        return WARN
    return OK if run.score.passed else BAD


def render_results(result: EvalResult) -> str:
    cfg, rows = result.config, result.results
    lines = [
        "# Eval results: MemoryMesh vs RAG with dates",
        "",
        f"- llm_model: {cfg.llm_model}",
        f"- embed_model: {cfg.embed_model}",
        f"- top_k: {cfg.top_k} (facts for MemoryMesh, episodes for the baseline)",
        f"- ingest: {result.ingest} (how the MemoryMesh graph was built)",
        f"- {len(rows)} questions, asked as of {cfg.now:%Y-%m-%d} unless a date is given",
        "",
        "Both systems get the same episodes, embeddings, model and answer prompt; only the memory",
        "layer differs. A question whose LLM call failed is `ERRORED` (⚠️): it is retried once at",
        "the end and never counted as wrong.",
        "",
        "| # | Category | Question | Expected | MemoryMesh | Baseline | MemoryMesh pass |"
        " Baseline pass |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        q = r.question
        expected = "null" if q.get("expected_value") is None else _cell(q["expected_value"])
        mm, bl = r.runs["memorymesh"], r.runs["baseline"]
        lines.append(
            f"| {q['id']} | {q['category']} | {_cell(q['question'])} | {expected} | "
            f"{_value(mm)} | {_value(bl)} | {_mark(mm)} | {_mark(bl)} |"
        )
    lines.append("")

    per = {s: totals(rows, s) for s in SYSTEMS}
    present = [c for c in CATEGORIES if c in per["memorymesh"]]
    extra = sorted(set(per["memorymesh"]) - set(CATEGORIES))
    for cat in [*present, *extra]:
        m, b = per["memorymesh"][cat], per["baseline"][cat]
        lines.append(
            f"**{cat}**: MemoryMesh {m.passed}/{m.answered} · baseline {b.passed}/{b.answered}"
            f" · errored {m.errored}/{b.errored}"
        )
    sums = {
        s: [sum(getattr(t, f) for t in per[s].values()) for f in ("passed", "answered", "errored")]
        for s in SYSTEMS
    }
    sm, sb = sums["memorymesh"], sums["baseline"]
    lines.append(
        f"**overall**: MemoryMesh {sm[0]}/{sm[1]} · baseline {sb[0]}/{sb[1]}"
        f" · errored {sm[2]}/{sb[2]}"
    )
    lines.append("")

    def stale(s: str) -> str:
        runs = [r.runs[s] for r in rows if r.runs[s].status == "ok" and r.runs[s].score]
        return f"{sum(bool(x.score and x.score.stale) for x in runs)}/{len(runs)}"

    def caveat(s: str) -> str:
        scored = [x for x in (r.runs[s].score for r in rows) if x and x.caveat_ok is not None]
        return f"{sum(bool(x.caveat_ok) for x in scored)}/{len(scored)}"

    lines.append(
        f"**stale-answer rate**: MemoryMesh {stale('memorymesh')} · baseline {stale('baseline')}"
    )
    lines.append(
        f"**caveat recall**: MemoryMesh {caveat('memorymesh')} · baseline {caveat('baseline')}"
    )
    if result.planted:
        lines += ["", "## Planted decisions", ""]
        lines.append(
            "The generator wrote the expected decision of each planted episode from the rule table,"
        )
        lines.append("not by running the engine; a mismatch is a finding about the engine.")
        lines.append("")
        for kind, (got, total) in sorted(result.planted["kinds"].items()):
            lines.append(f"**{kind}**: matched {got}/{total}")
        got, total = result.planted["overall"]
        lines.append(f"**overall**: matched {got}/{total}")
        for eid, kind, want, actual in result.planted["mismatches"][:20]:
            lines.append(f"- {eid} ({kind}): expected {want}, got {actual}")
    reproduce = result.reproduce or f"python eval/harness.py --set seed --ingest {result.ingest}"
    lines += [
        "",
        "Reproduce (the second run on the same cache makes no LLM calls and gives this same file):",
        "",
        f"`{reproduce}`",
    ]
    return "\n".join(lines) + "\n"
