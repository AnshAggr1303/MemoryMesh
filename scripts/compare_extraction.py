#!/usr/bin/env python3
"""Extract the 11 seed episodes with the real LLM and compare with seed/seed_claims.yaml.

  python scripts/compare_extraction.py              # uses seed/llm_cache.jsonl; calls Gemini
                                                    # only for prompts not recorded yet
  python scripts/compare_extraction.py --offline    # never calls the network: replay only
  python scripts/compare_extraction.py --min 10     # exit 1 if fewer episodes match

First run records the model's answers into seed/llm_cache.jsonl (commit it): later runs, CI and
the demo then work offline. Editing a prompt or the schema invalidates the recording.
"""

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend" / "tests")]

from app.config import Settings  # noqa: E402
from app.llm.client import LLMClient, LLMError  # noqa: E402
from app.registry import load_registry  # noqa: E402
from app.write.extract import LLMExtractor  # noqa: E402
from app.write.extract_compare import diff  # noqa: E402
from seed_files import load_claims, load_timeline  # noqa: E402

KNOWN_ENTITIES = ["payments-api"]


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


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="never call the network")
    ap.add_argument("--min", type=int, default=10, help="minimum matching episodes (default 10)")
    ap.add_argument("--model", help="override LLM_MODEL for this run")
    args = ap.parse_args()
    sys.exit(asyncio.run(main(args.offline, args.min, args.model)))
