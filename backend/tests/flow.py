"""Helpers for end-to-end tests that drive the real app with a ScriptedExtractor."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi.testclient import TestClient

from app.models import Claim
from fakes import ScriptedExtractor

Run = Callable[[Callable[[Any], Awaitable[Any]]], Any]


class Flow:
    """Add episodes one by one (wait=true) and read the graph back."""

    def __init__(self, client: TestClient, script: dict[str, list[Claim]]) -> None:
        self.client, self.script, self.n = client, script, 0

    def add(
        self, source_type: str, occurred_at: datetime, claims: list[Claim], name: str | None = None
    ) -> dict[str, Any]:
        self.n += 1
        text = f"scripted episode {self.n}"
        self.script[text] = claims
        body = {
            "text": text,
            "source_name": name or f"{source_type}-{self.n}",
            "source_type": source_type,
            "occurred_at": occurred_at.isoformat(),
        }
        r = self.client.post("/memory/add?wait=true", json=body)
        assert r.status_code == 200, r.text
        out: dict[str, Any] = r.json()
        assert out["status"] == "done", out
        return out


def new_script() -> tuple[ScriptedExtractor, dict[str, list[Claim]]]:
    script: dict[str, list[Claim]] = {}
    return ScriptedExtractor(script), script


async def rows(driver: Any, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as s:
        res = await s.run(cypher, **params)
        return [r.data() async for r in res]


async def facts_by_value(driver: Any, predicate: str) -> dict[str, dict[str, Any]]:
    """value_norm -> fact node properties (assumes one fact per value in the test)."""
    got = await rows(driver, "MATCH (f:Fact {predicate:$p}) RETURN f", p=predicate)
    return {r["f"]["value_norm"]: r["f"] for r in got}
