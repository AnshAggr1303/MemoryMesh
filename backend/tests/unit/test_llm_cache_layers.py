"""The committed seed recording is read-only at runtime; live calls go to a gitignored file."""

import json
from pathlib import Path
from typing import Any

import pytest
from test_llm_client import SCHEMA, FakeTransport

import app.llm.client as client_mod
from app.config import Settings
from app.llm.client import LLMClient


@pytest.fixture
def seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in for seed/llm_cache.jsonl: the path the client treats as the protected seed."""
    path = tmp_path / "seed_cache.jsonl"
    monkeypatch.setattr(client_mod, "SEED_CACHE_PATH", path)
    return path


def settings(seed: Path, tmp_path: Path, **kw: Any) -> Settings:
    return Settings(
        _env_file=None,
        gemini_api_key=None,
        llm_cache_path=seed,
        llm_runtime_cache_path=tmp_path / "rt" / "runtime.jsonl",
        **kw,
    )


@pytest.mark.case("LLM-CACHE-SEED-READONLY")
async def test_a_live_call_does_not_touch_the_seed_file(seed: Path, tmp_path: Path) -> None:
    seed.write_text("")
    before = seed.read_bytes()
    c = LLMClient(settings(seed, tmp_path), transport=FakeTransport())
    await c.generate_json("sys", "live", SCHEMA)
    assert seed.read_bytes() == before, "the seed recording must stay byte-identical"
    rows = (tmp_path / "rt" / "runtime.jsonl").read_text().splitlines()
    assert len(rows) == 1, "the live answer goes to the runtime file"


@pytest.mark.case("LLM-CACHE-SEED-READONLY")
async def test_a_missing_seed_file_is_not_created_by_a_live_call(
    seed: Path, tmp_path: Path
) -> None:
    c = LLMClient(settings(seed, tmp_path), transport=FakeTransport())
    await c.generate_json("sys", "live", SCHEMA)
    assert not seed.exists()


@pytest.mark.case("LLM-CACHE-RUNTIME-AFTER-SEED")
async def test_runtime_answers_replay_offline_and_the_seed_wins_a_clash(
    seed: Path, tmp_path: Path
) -> None:
    live = LLMClient(settings(seed, tmp_path), transport=FakeTransport())
    key_answer = await live.generate_json("sys", "live", SCHEMA)
    offline = LLMClient(settings(seed, tmp_path))  # no key, no transport
    assert await offline.generate_json("sys", "live", SCHEMA) == key_answer
    assert offline.network_calls == 0, "the runtime file replays without the network"

    # Put the same request in the seed with a different answer: the seed is read first.
    row = json.loads((tmp_path / "rt" / "runtime.jsonl").read_text().splitlines()[0])
    seed.write_text(json.dumps({**row, "response": {"ok": "from seed"}}) + "\n")
    assert await LLMClient(settings(seed, tmp_path)).generate_json("sys", "live", SCHEMA) == {
        "ok": "from seed"
    }


@pytest.mark.case("LLM-CACHE-RECORD-WRITES-SEED")
async def test_record_mode_writes_the_seed_file_and_not_the_runtime_file(
    seed: Path, tmp_path: Path
) -> None:
    c = LLMClient(settings(seed, tmp_path, record=True), transport=FakeTransport())
    await c.generate_json("sys", "recorded", SCHEMA)
    assert len(seed.read_text().splitlines()) == 1
    assert not (tmp_path / "rt" / "runtime.jsonl").exists()


@pytest.mark.case("LLM-CACHE-RECORD-WRITES-SEED")
def test_the_record_script_turns_record_mode_on() -> None:
    from app.config import REPO_ROOT

    assert "record=True" in (REPO_ROOT / "scripts" / "record_seed_replay.py").read_text()
