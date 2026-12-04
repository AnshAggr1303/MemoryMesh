#!/usr/bin/env python3
"""Replay the 11 seed episodes through the REAL pipeline and compare with the golden decisions.

  python scripts/record_seed_replay.py              # records missing answers into seed/llm_cache.jsonl
  python scripts/record_seed_replay.py --offline    # never calls the network: replay only

Needs Neo4j (the local test database is wiped first). The prompts depend on the entities already
in the graph, so the recording must come from the worker's own replay, not from a standalone
extraction. Rate-limited episodes are retried after a pause; answers already cached are free.
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend" / "tests")]

from dbguard import require_wipeable_db  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from neo4j import AsyncGraphDatabase  # noqa: E402
from seed_files import load_expected, load_timeline  # noqa: E402

from app.api.deps import in_process_key  # noqa: E402
from app.clock import FixedClock  # noqa: E402
from app.config import Settings, get_settings  # noqa: E402
from app.graph.db import apply_schema  # noqa: E402
from app.llm.client import LLMClient  # noqa: E402
from app.llm.judge import LLMJudge  # noqa: E402
from app.main import create_app  # noqa: E402
from app.registry import load_registry  # noqa: E402
from app.write.extract import LLMExtractor  # noqa: E402
from app.write.values import CachingJudge  # noqa: E402


async def wipe() -> None:
    s = get_settings()
    require_wipeable_db(s.neo4j_uri)
    driver = AsyncGraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password))
    try:
        async with driver.session() as session:
            await (await session.run("MATCH (n) DETACH DELETE n")).consume()
        await apply_schema(driver)
    finally:
        await driver.close()


def replay(offline: bool) -> tuple[dict[str, list[tuple[str, str]]], list[str], int]:
    """One pass over the seed. Returns decisions, the failed episode ids and network calls."""
    asyncio.run(wipe())
    settings = Settings(gemini_api_key=None, record=True) if offline else Settings(record=True)
    client = LLMClient(settings)
    episodes = load_timeline()
    clock = FixedClock(episodes[0].occurred_at)
    app = create_app(
        extractor=LLMExtractor(client, load_registry()),
        judge=CachingJudge(LLMJudge(client)),
        embed=client.embed,
        clock=clock,
    )
    decisions: dict[str, list[tuple[str, str]]] = {}
    failed: list[str] = []
    with TestClient(app, headers={"X-API-Key": in_process_key()}) as c:
        for ep in episodes:
            clock.t = ep.occurred_at
            r = c.post(
                "/memory/add?wait=true",
                json={
                    "text": ep.text,
                    "source_name": ep.source_name,
                    "source_type": ep.source_type,
                    "occurred_at": ep.occurred_at.isoformat(),
                },
            )
            body = r.json()
            if r.status_code != 200 or body.get("status") != "done":
                failed.append(ep.id)
                print(f"  {ep.id}: FAILED {body.get('error') or body}")
                break  # later episodes depend on this one's entities and facts
            decisions[ep.id] = [(d["type"], d["rule_id"]) for d in body["decisions"]]
    return decisions, failed, client.network_calls


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="replay from the cache only")
    ap.add_argument("--attempts", type=int, default=5)
    ap.add_argument("--pause", type=float, default=65.0, help="seconds between attempts")
    args = ap.parse_args()
    if not args.offline and not Settings().gemini_api_key:
        ap.error("GEMINI_API_KEY is not set; use --offline to replay the recording")

    for attempt in range(1, (1 if args.offline else args.attempts) + 1):
        print(f"pass {attempt}")
        decisions, failed, calls = replay(args.offline)
        print(f"  network calls: {calls}")
        if not failed:
            break
        if attempt < args.attempts and not args.offline:
            print(f"  pausing {args.pause:.0f}s before retrying")
            time.sleep(args.pause)
    if failed:
        print(f"INCOMPLETE: {failed} did not finish")
        return 1

    expected = load_expected()["decisions"]
    wrong = 0
    for ep_id, spec in expected.items():
        want = list(zip(spec["types"], spec["rules"], strict=True))
        got = decisions.get(ep_id)
        ok = got == want
        wrong += not ok
        print(f"{'ok  ' if ok else 'DIFF'} {ep_id}: got {got}" + ("" if ok else f" want {want}"))
    print(f"{len(expected) - wrong} of {len(expected)} episodes match the golden decisions")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
