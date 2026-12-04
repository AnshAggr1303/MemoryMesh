#!/usr/bin/env python3
"""Replay the seed timeline E1-E11 into the local dev Neo4j (make dev-reset). Fakes: no LLM key.

Uses the local embedder when its weights are cached, so search works in the console; otherwise
facts are stored without embeddings. Refuses any Neo4j that is not on localhost.
"""

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["USE_FAKES"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from app.api.deps import in_process_key  # noqa: E402
from app.clock import FixedClock  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.llm.embedder import build_embedder  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import load_timeline  # noqa: E402


def main() -> int:
    settings = get_settings()
    host = urlparse(settings.neo4j_uri).hostname
    if host not in ("localhost", "127.0.0.1", "::1"):
        print(
            f"Refusing to seed {settings.neo4j_uri}: dev-reset only touches a local Neo4j."
        )
        return 1
    episodes = load_timeline()
    clock = FixedClock(episodes[0].occurred_at)
    embed = embed_query = None
    try:
        emb = build_embedder(settings)
        embed, embed_query = emb.embed_document, emb.embed_query
    except Exception as exc:  # no weights, no network: seed without embeddings
        print(f"No embedder ({exc}); seeding without embeddings.")
    app = create_app(clock=clock, embed=embed, embed_query=embed_query)
    with TestClient(app, headers={"X-API-Key": in_process_key()}) as c:
        for ep in episodes:
            clock.t = (
                ep.occurred_at
            )  # recorded_at follows the episode, like the golden replay
            r = c.post(
                "/memory/add?wait=true",
                json={
                    "text": ep.text,
                    "source_name": ep.source_name,
                    "source_type": ep.source_type,
                    "occurred_at": ep.occurred_at.isoformat(),
                },
            )
            if r.status_code != 200 or r.json().get("status") != "done":
                print(f"{ep.id} failed: {r.status_code} {r.text[:200]}")
                return 1
            print(f"{ep.id} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
