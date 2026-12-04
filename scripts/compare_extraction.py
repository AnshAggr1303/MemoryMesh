#!/usr/bin/env python3
"""Extract the 11 seed episodes with the real LLM and compare with seed/seed_claims.yaml.

  python scripts/compare_extraction.py              # uses seed/llm_cache.jsonl; calls Gemini
                                                    # only for prompts not recorded yet
  python scripts/compare_extraction.py --offline    # never calls the network: replay only
  python scripts/compare_extraction.py --min 10     # exit 1 if fewer episodes match
  python scripts/compare_extraction.py --samples 3  # N fresh draws per episode, in throwaway
                                                    # caches; writes eval/extraction_sampling.md
                                                    # and never touches the recording

First run records the model's answers into .cache/llm_cache.runtime.jsonl (RECORD=1 writes seed/llm_cache.jsonl instead; commit that): later runs, CI and
the demo then work offline. Editing a prompt or the schema invalidates the recording.
"""

import argparse
import asyncio
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend" / "tests")]

from app.config import Settings  # noqa: E402
from app.llm.client import LLMClient, LLMError  # noqa: E402
from app.llm.prompts import prompt_fingerprint  # noqa: E402
from app.registry import load_registry  # noqa: E402
from app.write.extract import LLMExtractor  # noqa: E402
from app.write.extract_compare import diff  # noqa: E402
from app.write.extract_sampling import render_report, run_sampling  # noqa: E402
from seed_files import load_claims, load_timeline  # noqa: E402

KNOWN_ENTITIES = ["payments-api"]
DEFAULT_REPORT = ROOT / "eval" / "extraction_sampling.md"


async def main(offline: bool, minimum: int, model: str | None) -> int:
    overrides = {"gemini_api_key": None} if offline else {}
    if model:
        overrides["llm_model"] = model
    settings = Settings(**overrides)
    registry = load_registry()
    extractor = LLMExtractor(LLMClient(settings), registry)
    expected = load_claims()

    print(f"model: {settings.llm_model} | cache: {settings.llm_cache_path.name}"
          f" | {'offline' if offline or not settings.gemini_api_key else 'may call the API'}")
    matched = 0
    for ep in load_timeline():
        try:
            got = await extractor.extract_claims(ep, KNOWN_ENTITIES)
        except LLMError as exc:
            print(f"ERROR {ep.id:<4} {exc}")
            continue
        problems = diff(got, expected[ep.id], registry)
        matched += not problems
        print(f"{'MATCH' if not problems else 'DIFF ':<5} {ep.id:<4} {ep.text[:60]}")
        for line in problems:
            print(f"        {line}")
    total = len(expected)
    print(f"\n{matched} of {total} seed episodes match the hand-checked claims")
    return 0 if matched >= minimum else 1


async def sample(n: int, report_path: Path, model: str | None, delay: float) -> int:
    """N fresh draws per seed episode. Each draw gets its own empty cache file in a temporary
    directory, so nothing is replayed and seed/llm_cache.jsonl is never read or written."""
    overrides = {"llm_model": model} if model else {}
    settings = Settings(**overrides)
    registry = load_registry()

    def make_extractor(cache_path: Path) -> LLMExtractor:
        return LLMExtractor(LLMClient(Settings(**overrides, llm_cache_path=cache_path)), registry)

    print(
        f"model: {settings.llm_model} | {n} fresh samples per episode | {delay}s between requests"
        " | recording untouched"
    )
    with tempfile.TemporaryDirectory(prefix="extraction-sampling-") as tmp:
        results = await run_sampling(
            load_timeline(),
            load_claims(),
            registry,
            make_extractor,
            n,
            Path(tmp),
            KNOWN_ENTITIES,
            delay_s=delay,
            on_episode=lambda r: print(
                f"{r.episode_id:<4} {r.passes}/{len(r.samples)}"
                f" ({int(100 * r.rate + 0.5)}%)  errors={r.errors}  {r.text[:50]}",
                flush=True,
            ),
        )
    report = render_report(
        results,
        model=settings.llm_model,
        samples=n,
        generated_on=datetime.now(UTC).date(),
        prompt_id=prompt_fingerprint(registry),
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report)
    matched = sum(r.passes for r in results)
    print(f"\n{matched} of {len(results) * n} samples matched; report: {report_path}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="never call the network")
    ap.add_argument("--min", type=int, default=10, help="minimum matching episodes (default 10)")
    ap.add_argument("--model", help="override LLM_MODEL for this run")
    ap.add_argument("--samples", type=int, default=0, help="N fresh draws per episode (network)")
    ap.add_argument("--delay", type=float, default=5.0, help="seconds between --samples requests")
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="where --samples writes")
    args = ap.parse_args()
    if args.samples < 0:
        ap.error("--samples must be at least 1 (omit it for the single recorded run)")
    if args.delay < 0:
        ap.error("--delay must not be negative")
    if args.samples and args.offline:
        ap.error("--samples needs the network: fresh draws cannot be replayed offline")
    if args.samples and not Settings().gemini_api_key:
        ap.error("--samples needs GEMINI_API_KEY (environment or the repo-root .env file)")
    if args.samples:
        sys.exit(asyncio.run(sample(args.samples, args.report, args.model, args.delay)))
    sys.exit(asyncio.run(main(args.offline, args.min, args.model)))
