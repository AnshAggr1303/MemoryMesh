"""Loads seed/*.yaml into typed models (spec 3.1). No DB, no LLM."""

from datetime import UTC, datetime
from hashlib import sha1
from pathlib import Path
from typing import Any

import yaml

from app.models import Claim, Episode
from app.registry import load_registry

# backend/app/seed.py -> repo root / seed
SEED_DIR = Path(__file__).resolve().parents[2] / "seed"


def _read(name: str) -> Any:
    return yaml.safe_load((SEED_DIR / name).read_text())


def _dt(value: str | None) -> datetime | None:
    """'2026-03-02' -> midnight UTC (a day-precision date is stored as midnight, spec 2B)."""
    if value is None:
        return None
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def load_timeline() -> list[Episode]:
    """The 11 seed episodes in replay order: by occurred_at, ties keep file order."""
    reg = load_registry()
    episodes = []
    for e in _read("seed_timeline.yaml")["episodes"]:
        at = _dt(e["occurred_at"])
        assert at is not None
        episodes.append(
            Episode(
                id=e["id"],
                text=e["text"],
                source_name=e["source_name"],
                source_type=e["source_type"],
                occurred_at=at,
                ingested_at=at,
                trust=reg.trust_for(e["source_type"]),
                content_hash=sha1(e["text"].encode()).hexdigest(),
            )
        )
    return sorted(episodes, key=lambda ep: ep.occurred_at)  # sorted() is stable


def load_claims() -> dict[str, list[Claim]]:
    out: dict[str, list[Claim]] = {}
    for ep_id, claims in _read("seed_claims.yaml")["claims"].items():
        out[ep_id] = [
            Claim(
                **{
                    **c,
                    "valid_from": _dt(c.get("valid_from")),
                    "valid_to": _dt(c.get("valid_to")),
                }
            )
            for c in claims
        ]
    return out


def _ref(r: dict[str, Any]) -> dict[str, Any]:
    return {"value": str(r["value"]), "valid_from": _dt(r["valid_from"])}


def load_expected() -> dict[str, Any]:
    raw = _read("expected.yaml")
    facts = [
        {**f, "valid_from": _dt(f["valid_from"]), "valid_to": _dt(f["valid_to"])}
        for f in raw["final_facts"]
    ]
    edges: dict[str, list[Any]] = {}
    for name, items in raw["edges"].items():
        if name == "supersedes_chain":
            edges[name] = [_ref(i) for i in items]
        else:
            edges[name] = [{"from": _ref(i["from"]), "to": _ref(i["to"])} for i in items]
    return {"decisions": raw["decisions"], "final_facts": facts, "edges": edges}
