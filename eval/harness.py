#!/usr/bin/env python3
"""Run the seed questions through MemoryMesh and the RAG-with-dates baseline (spec 3.3).

  python eval/harness.py --set seed                    # graph from the hand-checked claims
  python eval/harness.py --set seed --ingest recorded  # graph from the recorded LLM extraction

All LLM answers and embeddings go through a disk cache (default eval/llm_cache.jsonl, started as
a copy of seed/llm_cache.jsonl), so a second run makes no LLM calls and gives an identical file.
A question whose LLM call fails is ERRORED, retried once at the end, and never counted as wrong.
"""

import argparse
import asyncio
import shutil
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import yaml
from baseline_rag import BaselineRunner
from config import ROOT, EvalConfig
from memorymesh_runner import MemoryMeshRunner
from results import render_results
from scoring import EvalResult, QuestionResult, SystemRun, load_truth, score

from app.api.deps import in_process_key
from app.llm.client import LLMClient, LLMError
from app.llm.embedder import GeminiEmbedder, build_embedder

DEFAULT_OUT = ROOT / "eval" / "results.md"
GENERATED_OUT = ROOT / "eval" / "results_generated.md"
DEFAULT_CACHE = ROOT / "eval" / "llm_cache.jsonl"
SEED_CACHE = ROOT / "seed" / "llm_cache.jsonl"
QUESTIONS = {"seed": ROOT / "eval" / "questions" / "seed_questions.yaml"}


class TrackingClient:
    """Wraps the shared LLM client and counts every failure, even one a caller later absorbs
    (the query parser's regex fallback, the answer's plain fallback): such a question is not a
    real measurement."""

    def __init__(self, inner: Any, embedder: Any = None) -> None:
        self.inner = inner
        self.failures = 0
        # One embedder for MemoryMesh and the baseline; Gemini through this tracker by default.
        self.embedder = embedder if embedder is not None else GeminiEmbedder(self)

    @property
    def network_calls(self) -> int:
        return int(getattr(self.inner, "network_calls", 0))

    async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        try:
            return await self.inner.generate_json(system, user, schema)
        except LLMError:
            self.failures += 1
            raise

    async def embed(self, text: str) -> list[float]:
        try:
            return list(await self.inner.embed(text))
        except LLMError:
            self.failures += 1
            raise


def prepare_cache(path: Path, seed_cache: Path = SEED_CACHE) -> None:
    """A new eval cache starts as a copy of the seed recording; an existing one is left alone."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(seed_cache, path)


async def _attempt(
    runner: Any, question: dict[str, Any], tracker: TrackingClient, cfg: Any, truth: Any
) -> SystemRun:
    before = tracker.failures
    try:
        outcome = await runner.ask(question)
    except LLMError:
        return SystemRun("errored", None, None)
    if tracker.failures > before:
        return SystemRun("errored", None, None)  # a fallback hid a failure: discard the value
    return SystemRun("ok", outcome, score(question, outcome, truth, cfg.now))


def run_eval(
    cfg: Any,
    questions: list[dict[str, Any]],
    systems: dict[str, Any],
    tracker: TrackingClient,
    ingest: str = "seed",
    truth: Any = None,
) -> EvalResult:
    truth = load_truth() if truth is None else truth

    async def go() -> list[QuestionResult]:
        results = [QuestionResult(q, {}) for q in questions]
        for r in results:
            for name, runner in systems.items():
                r.runs[name] = await _attempt(runner, r.question, tracker, cfg, truth)
        for name, runner in systems.items():  # one retry per errored question, at the very end
            for r in results:
                if r.runs[name].status == "errored":
                    r.runs[name] = await _attempt(runner, r.question, tracker, cfg, truth)
        return results

    return EvalResult(config=cfg, ingest=ingest, results=asyncio.run(go()))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--set", choices=["seed", "generated"], required=True)
    ap.add_argument("--gen-dir", type=Path, help="a world written by eval/generate.py")
    ap.add_argument("--ingest", choices=["seed", "recorded"], default="seed")
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--offline", action="store_true", help="never call the network")
    args = ap.parse_args(argv)
    if args.set == "generated" and args.gen_dir is None:
        ap.error("--set generated needs --gen-dir")
    if args.set == "generated" and args.ingest == "recorded":
        ap.error("a generated world has no recorded extraction: it replays its own claims")
    if args.out is None:
        args.out = GENERATED_OUT if args.set == "generated" else DEFAULT_OUT
    return args


def _build_graph(
    args: argparse.Namespace, cfg: Any, tracker: TrackingClient, app_clock: Any
) -> Any:
    from app.llm.fakes import FakeJudge, SeedReplayExtractor
    from app.llm.judge import LLMJudge
    from app.main import create_app
    from app.registry import load_registry
    from app.write.extract import LLMExtractor
    from app.write.values import CachingJudge

    extractor: Any
    judge: Any
    if args.set == "generated":  # the generator's hand-checked claims, replayed
        from app.seed import load_claims_file, load_timeline_file

        extractor = SeedReplayExtractor(
            claims=load_claims_file(args.gen_dir / "claims.yaml"),
            timeline=load_timeline_file(args.gen_dir / "episodes.yaml"),
        )
        judge = FakeJudge()
    elif args.ingest == "seed":
        extractor, judge = SeedReplayExtractor(), FakeJudge()
    else:
        extractor = LLMExtractor(tracker, load_registry())
        judge = CachingJudge(LLMJudge(tracker))
    return create_app(
        extractor=extractor,
        judge=judge,
        embed=tracker.embedder.embed_document,
        embed_query=tracker.embedder.embed_query,
        llm=tracker,
        clock=app_clock,
    )


async def _wipe() -> None:
    from dbguard import require_wipeable_db  # type: ignore[import-not-found]
    from neo4j import AsyncGraphDatabase

    from app.config import get_settings
    from app.graph.db import apply_schema

    s = get_settings()
    require_wipeable_db(s.neo4j_uri)  # the eval rebuilds the graph: local databases only
    driver = AsyncGraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password))
    try:
        async with driver.session() as session:
            await (await session.run("MATCH (n) DETACH DELETE n")).consume()
        await apply_schema(driver)
    finally:
        await driver.close()


def _planted(labels_file: Path, actual: dict[str, list[str]]) -> dict[str, Any]:
    """Planted (expected) decisions against the ones the engine made, per planted kind."""
    labels = yaml.safe_load(labels_file.read_text())
    kinds: dict[str, list[int]] = {}
    mismatches: list[tuple[str, str, str, str]] = []
    for eid, lab in labels.items():
        row = kinds.setdefault(lab["planted"], [0, 0])
        row[1] += 1
        if actual.get(eid) == lab["types"]:
            row[0] += 1
        else:
            mismatches.append(
                (
                    eid,
                    lab["planted"],
                    "+".join(lab["types"]),
                    "+".join(actual.get(eid, [])) or "none",
                )
            )
    total = sum(r[1] for r in kinds.values())
    return {
        "kinds": {k: (r[0], r[1]) for k, r in kinds.items()},
        "overall": (sum(r[0] for r in kinds.values()), total),
        "mismatches": mismatches,
    }


def execute(args: argparse.Namespace, transport: Any = None) -> EvalResult | None:
    """Everything a run does except writing the report; None when ingestion failed."""
    from fastapi.testclient import TestClient

    from app.clock import FixedClock
    from app.config import Settings
    from app.seed import load_timeline, load_timeline_file

    prepare_cache(args.cache)
    overrides: dict[str, Any] = {"gemini_api_key": None} if (args.offline or transport) else {}
    settings = Settings(llm_cache_path=args.cache, **overrides)
    tracker = TrackingClient(LLMClient(settings, transport=transport))
    tracker.embedder = build_embedder(settings, tracker)  # type: ignore[arg-type]
    cfg = EvalConfig.from_settings(settings)
    generated = args.set == "generated"
    questions_file = args.gen_dir / "questions.yaml" if generated else QUESTIONS[args.set]
    questions = yaml.safe_load(questions_file.read_text())["questions"]
    episodes = load_timeline_file(args.gen_dir / "episodes.yaml") if generated else load_timeline()
    truth = load_truth(args.gen_dir / "truth.yaml") if generated else None
    if generated:  # "now" is the day after the world ends, so current questions see every change
        cfg.now = episodes[-1].occurred_at + timedelta(days=1)

    asyncio.run(_wipe())
    clock = FixedClock(episodes[0].occurred_at)
    actual: dict[str, list[str]] = {}
    with TestClient(
        _build_graph(args, cfg, tracker, clock), headers={"X-API-Key": in_process_key()}
    ) as api:
        for ep in episodes:
            clock.t = ep.occurred_at  # recorded_at follows the simulated clock
            r = api.post(
                "/memory/add?wait=true",
                json={
                    "text": ep.text,
                    "source_name": ep.source_name,
                    "source_type": ep.source_type,
                    "occurred_at": ep.occurred_at.isoformat(),
                },
            )
            if r.status_code != 200 or r.json()["status"] != "done":
                print(f"ingest of {ep.id} failed: {r.text[:300]}", file=sys.stderr)
                return None
            actual[ep.id] = [d["type"] for d in r.json()["decisions"]]
        clock.t = cfg.now  # "now" for the questions is the eval's fixed today
        systems = {
            "memorymesh": MemoryMeshRunner(cfg, api),
            "baseline": BaselineRunner(
                cfg, tracker, tracker.embedder, episodes=episodes if generated else None
            ),
        }
        result = run_eval(
            cfg, questions, systems, tracker, ingest="generated" if generated else args.ingest,
            truth=truth,
        )  # fmt: skip
        if generated:
            result.planted = _planted(args.gen_dir / "labels.yaml", actual)
            result.reproduce = f"python eval/harness.py --set generated --gen-dir {args.gen_dir}"
    result.requests = tracker.network_calls
    return result


def main(argv: list[str] | None = None, *, transport: Any = None) -> int:
    args = parse_args(argv)
    result = execute(args, transport)
    if result is None:
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_results(result))
    errored = sum(r.runs[s].status == "errored" for r in result.results for s in r.runs)
    print(
        f"wrote {args.out}: {len(result.results)} questions, {errored} errored runs, "
        f"{result.requests} LLM requests"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
