"""Shared bits of the 7.5 auth tests: configure several workspace keys, send them explicitly."""

import pytest

from app.config import get_settings

KEYS = "keyA:A,keyB:B,keyC:C"


def set_keys(monkeypatch: pytest.MonkeyPatch, raw: str = KEYS) -> None:
    """Settings are read per request, so a cleared cache is all the app needs to see new keys."""
    monkeypatch.setenv("MEMORYMESH_API_KEYS", raw)
    get_settings.cache_clear()


def key(k: str) -> dict[str, str]:
    return {"X-API-Key": k}


class Writer:
    """POST /memory/add?wait=true with an explicit key; episodes are told apart by their text."""

    def __init__(self, client: object, script: dict[str, list[object]]) -> None:
        self.c, self.script, self.n = client, script, 0

    def add(
        self,
        k: str | None,
        claims: list[object],
        *,
        day: int = 1,
        source_type: str = "runbook",
        query: str = "",
        **fields: object,
    ) -> dict[str, object]:
        from factories import utc

        self.n += 1
        text = f"auth episode {self.n}"
        self.script[text] = claims
        body = {
            "text": text,
            "source_name": f"{source_type}-{self.n}",
            "source_type": source_type,
            "occurred_at": utc(2026, 3, day).isoformat(),
            **fields,
        }
        r = self.c.post(f"/memory/add?wait=true{query}", json=body, headers=key(k) if k else {})  # type: ignore[attr-defined]
        assert r.status_code == 200, r.text
        out: dict[str, object] = r.json()
        assert out["status"] == "done", out
        return out
