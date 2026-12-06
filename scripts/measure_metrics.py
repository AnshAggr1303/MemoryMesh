"""Measure remember->fact and ask->answer latency and Gemini token use, live (docs/metrics.md).

  python scripts/measure_metrics.py            # wipes the LOCAL dev Neo4j, then uses the live API

Runs the real app in-process (ASGI, no socket) with the real worker, local embedder and Gemini, on
an empty LLM cache so every call is live. Operations are paced so the limiter never waits: the
numbers are model and database time, not queueing. Prints JSON; copy it into docs/metrics.md.
"""

import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "eval"))

KEY = "metrics-key"
PACE_S = 15.0  # >= 15 s between operations keeps us under 12 requests a minute
TMP = Path(tempfile.mkdtemp(prefix="mm-metrics-"))
os.environ.update(
    {
        "MEMORYMESH_API_KEYS": f"{KEY}:default",
        "LLM_MAX_RPM": "12",
        "WORKERS": "1",
        "LLM_CACHE_PATH": str(
            TMP / "seed-empty.jsonl"
        ),  # no recorded answers: every call is live
        "LLM_RUNTIME_CACHE_PATH": str(TMP / "runtime.jsonl"),
    }
)

import httpx
from app.clock import FixedClock
from app.config import get_settings
from app.graph.db import apply_schema, make_driver
from app.llm import gemini
from app.main import create_app
from app.seed import load_timeline
from google.genai import types

USAGE: list[dict[str, int]] = []  # one entry per live generate call, in order


async def _generate_with_usage(
    self: Any,
    *,
    model: str,
    system: str,
    user: str,
    schema: dict[str, Any],
    temperature: float,
) -> str:
    """GeminiTransport.generate, plus a record of the token counts the API reports."""
    config = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json",
        response_json_schema=schema,
        temperature=temperature,
    )
    response = await self._call(
        self._client.aio.models.generate_content(
            model=model, contents=user, config=config
        )
    )
    u = response.usage_metadata
    USAGE.append(
        {
            "prompt": int(getattr(u, "prompt_token_count", 0) or 0),
            "output": int(getattr(u, "candidates_token_count", 0) or 0),
            "thinking": int(getattr(u, "thoughts_token_count", 0) or 0),
            "total": int(getattr(u, "total_token_count", 0) or 0),
        }
    )
    return str(response.text)


gemini.GeminiTransport.generate = _generate_with_usage  # type: ignore[method-assign]

REMEMBER = [  # novel, single-claim statements about services the seed does not mention
    "orders-api runs Python 3.11 in prod.",
    "search-gateway prod runs Postgres 15.",
    "billing-worker is owned by the platform team.",
    "inventory-api runs Python 3.9 in staging.",
    "notifications-api is deployed in eu-west-1.",
    "orders-api staging runs Python 3.12.",
    "search-gateway is owned by the discovery team.",
    "billing-worker prod runs Postgres 14.",
    "inventory-api prod runs Python 3.10.",
    "notifications-api prod runs Python 3.12.",
]
ASK = [
    "What Python does payments-api run in prod?",
    "Which Postgres does payments-api use in prod?",
    "What Python does orders-api run in prod?",
    "Which team owns billing-worker?",
    "What Python does inventory-api run in staging?",
    "Which Postgres does search-gateway run in prod?",
    "Where is notifications-api deployed?",
    "What Python did payments-api run on 17 Feb 2026?",
    "Is foo verified on payments-api prod?",
    "What Python does notifications-api run in prod?",
]
COMPARE = "What Python does payments-api run in prod?"


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


def summarise(xs: list[float]) -> dict[str, float]:
    return {
        "n": len(xs),
        "p50_s": round(statistics.median(xs), 2),
        "p90_s": round(pct(xs, 0.9), 2),
        "min_s": round(min(xs), 2),
        "max_s": round(max(xs), 2),
    }


def tokens(since: int) -> dict[str, int]:
    calls = USAGE[since:]
    return {
        "llm_calls": len(calls),
        **{
            k: sum(c[k] for c in calls)
            for k in ("prompt", "output", "thinking", "total")
        },
    }


def sh(*cmd: str) -> str:
    return subprocess.run(
        cmd, capture_output=True, text=True, check=False
    ).stdout.strip()


async def main() -> int:
    settings = get_settings()
    if (urlparse(settings.neo4j_uri).hostname or "") not in (
        "localhost",
        "127.0.0.1",
        "::1",
    ):
        print(f"Refusing to wipe {settings.neo4j_uri}: local Neo4j only.")
        return 1
    if not settings.gemini_api_key:
        print("GEMINI_API_KEY is not set: this measures live calls.")
        return 1
    driver = make_driver(settings)
    async with driver.session() as s:
        await (await s.run("MATCH (n) DETACH DELETE n")).consume()
        rec = await (
            await s.run("CALL dbms.components() YIELD name, versions, edition")
        ).data()
    await apply_schema(driver)
    await driver.close()

    app = create_app(clock=FixedClock(load_timeline()[-1].occurred_at))
    h = {"X-API-Key": KEY}
    out: dict[str, Any] = {}
    async with app.router.lifespan_context(app):
        http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://api", timeout=120.0
        )

        async def remember(
            text: str, src: str = "ops_chat", when: str | None = None
        ) -> float:
            body = {"text": text, "source_name": f"{src}-x", "source_type": src}
            if when:
                body["occurred_at"] = when
            t0 = time.perf_counter()
            r = await http.post("/memory/add?wait=true", json=body, headers=h)
            dt = time.perf_counter() - t0
            if r.status_code != 200 or r.json().get("status") != "done":
                raise RuntimeError(f"remember failed: {r.status_code} {r.text[:200]}")
            return dt

        # Warm up the local embedder and load the seed (not measured).
        for ep in load_timeline():
            await remember(ep.text, ep.source_type, ep.occurred_at.isoformat())
            await asyncio.sleep(PACE_S)
        print("seed loaded", file=sys.stderr)

        rem_t: list[float] = []
        rem_tok: list[dict[str, int]] = []
        for text in REMEMBER:
            mark = len(USAGE)
            rem_t.append(await remember(text))
            rem_tok.append(tokens(mark))
            print(f"remember {len(rem_t)}: {rem_t[-1]:.2f}s", file=sys.stderr)
            await asyncio.sleep(PACE_S)

        async def search(q: str) -> tuple[float, dict[str, Any]]:
            t0 = time.perf_counter()
            r = await http.post(
                "/memory/search", json={"query": q, "answer": True}, headers=h
            )
            dt = time.perf_counter() - t0
            if r.status_code != 200 or not (r.json().get("answer") or {}).get(
                "answer_text"
            ):
                raise RuntimeError(f"ask failed: {r.status_code} {r.text[:200]}")
            return dt, r.json()

        ask_t: list[float] = []
        ask_tok: list[dict[str, int]] = []
        for q in ASK:
            mark = len(USAGE)
            dt, _ = await search(q)
            ask_t.append(dt)
            ask_tok.append(tokens(mark))
            print(f"ask {len(ask_t)}: {dt:.2f}s", file=sys.stderr)
            await asyncio.sleep(PACE_S)

        # Compare with RAG: the search call plus the baseline's answer call, as the console does.
        mark = len(USAGE)
        t0 = time.perf_counter()
        await search(COMPARE + " (compare)")
        mm_tok = tokens(mark)
        mark = len(USAGE)
        r = await http.post(
            "/baseline/ask", json={"query": COMPARE + " (compare)"}, headers=h
        )
        if r.status_code != 200:
            raise RuntimeError(f"baseline failed: {r.status_code} {r.text[:200]}")
        base_tok = tokens(mark)
        compare_s = time.perf_counter() - t0

    def med(rows: list[dict[str, int]], k: str) -> int:
        return int(statistics.median(r[k] for r in rows))

    out["latency"] = {
        "remember_to_fact": summarise(rem_t),
        "ask_to_answer": summarise(ask_t),
    }
    out["tokens"] = {
        "one_extraction (median of 10 remembers)": {
            k: med(rem_tok, k)
            for k in ("llm_calls", "prompt", "output", "thinking", "total")
        },
        "one_question (median of 10 asks)": {
            k: med(ask_tok, k)
            for k in ("llm_calls", "prompt", "output", "thinking", "total")
        },
        "compare_with_rag (search + baseline)": {
            "memorymesh_search": mm_tok,
            "baseline_answer": base_tok,
            "total": mm_tok["total"] + base_tok["total"],
            "wall_s": round(compare_s, 2),
        },
    }
    out["environment"] = {
        "llm_model": settings.llm_model,
        "embedder": f"{settings.embed_local_model} (local, EMBED_PROVIDER={settings.embed_provider})",
        "neo4j": [f"{r['name']} {r['versions']} {r['edition']}" for r in rec],
        "hardware": {
            "cpu": sh("sysctl", "-n", "machdep.cpu.brand_string")
            or platform.processor(),
            "cores": os.cpu_count(),
            "memory_gb": round(int(sh("sysctl", "-n", "hw.memsize") or 0) / 2**30, 1),
            "os": f"{platform.system()} {platform.release()}",
            "python": platform.python_version(),
        },
        "method": f"in-process ASGI, one worker, ops paced {PACE_S:.0f} s apart, empty LLM cache",
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
