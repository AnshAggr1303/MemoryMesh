"""LLM_MAX_RPM: a client-side limiter so a free-tier quota is waited out, not hit."""

from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.llm.client import LLMClient, LLMError, RateLimitError, TransientLLMError

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


class Transport:
    def __init__(self, script: list[Any] | None = None) -> None:
        self.script = list(script or [])
        self.generates = 0

    async def generate(self, **_: Any) -> str:
        self.generates += 1
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, BaseException):
                raise item
        return '{"ok": true}'

    async def embed(self, *, dim: int, **_: Any) -> list[float]:
        return [0.0] * dim


class FakeTime:
    """A clock the injected sleep moves forward, so the limiter runs without real waiting."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


def make(tmp_path: Path, rpm: int | None, t: Transport, ft: FakeTime) -> LLMClient:
    kw: dict[str, Any] = {} if rpm is None else {"llm_max_rpm": rpm}
    settings = Settings(
        _env_file=None, gemini_api_key=None, llm_cache_path=tmp_path / "c.jsonl", **kw
    )
    return LLMClient(settings, transport=t, sleep=ft.sleep, clock=ft.clock, rng=lambda: 0.0)


@pytest.mark.case("LLM-MAX-RPM-WAITS")
async def test_the_call_over_the_limit_waits_for_a_slot_instead_of_failing(tmp_path: Path) -> None:
    ft, t = FakeTime(), Transport()
    client = make(tmp_path, 3, t, ft)
    for i in range(3):
        await client.generate_json("s", f"u{i}", SCHEMA)
        ft.now += 1.0  # the calls are one second apart
    assert ft.sleeps == [], "the first three calls fit in the minute"
    await client.generate_json("s", "u3", SCHEMA)
    assert ft.sleeps == [pytest.approx(57.0)], "waits until the first call is 60 s old"
    assert t.generates == 4


@pytest.mark.case("LLM-MAX-RPM-WAITS")
async def test_a_slot_frees_up_as_the_minute_passes(tmp_path: Path) -> None:
    ft, t = FakeTime(), Transport()
    client = make(tmp_path, 2, t, ft)
    await client.generate_json("s", "a", SCHEMA)
    await client.generate_json("s", "b", SCHEMA)
    ft.now += 61.0
    await client.generate_json("s", "c", SCHEMA)
    assert ft.sleeps == [], "both earlier calls are older than a minute"


@pytest.mark.case("LLM-MAX-RPM-DEFAULT")
def test_default_is_twelve_and_zero_switches_it_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("LLM_MAX_RPM", raising=False)
    assert Settings(_env_file=None).llm_max_rpm == 12
    monkeypatch.setenv("LLM_MAX_RPM", "0")
    assert Settings(_env_file=None).llm_max_rpm == 0


@pytest.mark.case("LLM-MAX-RPM-DEFAULT")
async def test_zero_means_no_waiting_at_all(tmp_path: Path) -> None:
    ft, t = FakeTime(), Transport()
    client = make(tmp_path, 0, t, ft)
    for i in range(30):
        await client.generate_json("s", f"u{i}", SCHEMA)
    assert ft.sleeps == []


@pytest.mark.case("LLM-MAX-RPM-CACHE-HITS-FREE")
async def test_cache_hits_and_embeddings_use_no_generate_slot(tmp_path: Path) -> None:
    ft, t = FakeTime(), Transport()
    client = make(tmp_path, 1, t, ft)
    await client.generate_json("s", "same", SCHEMA)
    await client.generate_json("s", "same", SCHEMA)  # cache hit
    await client.embed("hello")
    await client.embed("world")
    assert ft.sleeps == [] and t.generates == 1


@pytest.mark.case("LLM-MAX-RPM-WAITS")
async def test_a_retry_also_takes_a_slot(tmp_path: Path) -> None:
    ft, t = FakeTime(), Transport([TransientLLMError("503")])
    client = make(tmp_path, 1, t, ft)
    await client.generate_json("s", "u", SCHEMA)
    assert t.generates == 2
    assert any(s >= 59 for s in ft.sleeps), "the retry waited for the limiter's next slot"


@pytest.mark.case("LLM-429-RETRY-AFTER-65")
async def test_a_62_second_retry_after_is_waited_out(tmp_path: Path) -> None:
    ft, t = FakeTime(), Transport([RateLimitError("429 per minute", 62.0)])
    out = await make(tmp_path, 0, t, ft).generate_json("s", "u", SCHEMA)
    assert out == {"ok": True} and ft.sleeps == [62.0]


@pytest.mark.case("LLM-429-RETRY-AFTER-65")
async def test_a_70_second_retry_after_still_gives_up(tmp_path: Path) -> None:
    ft, t = FakeTime(), Transport([RateLimitError("429", 70.0)])
    with pytest.raises(LLMError) as exc:
        await make(tmp_path, 0, t, ft).generate_json("s", "u", SCHEMA)
    assert not isinstance(exc.value, TransientLLMError) and ft.sleeps == []
