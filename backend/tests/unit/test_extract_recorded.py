"""Tests that need the RECORDED real-LLM answers in seed/llm_cache.jsonl (spec 3.2).

Strictly offline: no key, no transport. Red (LLMKeyMissingError) until the cache is recorded.
"""

import pytest

from app.config import Settings
from app.llm.client import LLMClient
from app.registry import load_registry
from app.seed import load_claims, load_timeline
from app.write.extract import LLMExtractor
from app.write.extract_compare import diff

ENTITIES = ["payments-api"]


def offline_extractor() -> LLMExtractor:
    # Default llm_cache_path is the repo's seed cache; a cache miss with no key must raise.
    settings = Settings(_env_file=None, gemini_api_key=None)  # type: ignore[call-arg]
    return LLMExtractor(LLMClient(settings), load_registry())


@pytest.mark.case("EXT-HEDGE-LOWERS-CONFIDENCE")
async def test_hedged_intern_message_extracts_with_confidence_below_0_7() -> None:
    e6 = next(e for e in load_timeline() if e.id == "E6")
    claims = await offline_extractor().extract_claims(e6, ENTITIES)
    assert claims, "E6 states a fact, at least one claim expected"
    assert all(c.extraction_confidence < 0.7 for c in claims), "'pretty sure' must lower confidence"


@pytest.mark.case("EXT-SEED-REPLAY-OFFLINE")
async def test_at_least_10_of_11_seed_episodes_extract_to_the_hand_checked_claims() -> None:
    extractor, expected, reg = offline_extractor(), load_claims(), load_registry()
    mismatches: dict[str, list[str]] = {}
    episodes = load_timeline()
    assert len(episodes) == 11
    for e in episodes:
        got = await extractor.extract_claims(e, ENTITIES)
        if lines := diff(got, expected.get(e.id, []), reg):
            mismatches[e.id] = lines
    assert len(episodes) - len(mismatches) >= 10, f"3.2 done-when: mismatches {mismatches}"
