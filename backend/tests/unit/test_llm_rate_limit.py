"""429 rate-limit policy of LLMClient: own attempt limit, jittered backoff, Retry-After."""

from pathlib import Path
from typing import Any

import pytest

from app.config import THRESHOLDS, Settings
from app.llm.client import LLMClient, LLMError, RateLimitError, TransientLLMError

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
OK_TEXT = '{"ok": true}'


class ScriptedTransport:
    """Each generate call pops the next outcome (value or exception); the last one repeats."""

    def __init__(self, script: list[Any]):
        self.script = list(script)
        self.calls = 0

    async def generate(self, **_: Any) -> str:
        self.calls += 1
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            raise item
        return item

    async def embed(self, **_: Any) -> list[float]:
        raise AssertionError("not used")


def rate_limits(n: int, retry_after: float | None = None) -> list[Any]:
    return [RateLimitError("429 slow down", retry_after) for _ in range(n)]


async def run(
    tmp_path: Path, script: list[Any], rng_value: float = 0.0
) -> tuple[ScriptedTransport, list[float], Any]:
    """Run one generate_json; return transport, recorded sleeps and the answer or the error."""
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    t = ScriptedTransport(script)
    settings = Settings(_env_file=None, gemini_api_key=None, llm_cache_path=tmp_path / "c.jsonl")
    client = LLMClient(settings, transport=t, sleep=sleep, rng=lambda: rng_value)
    try:
        outcome: Any = await client.generate_json("s", "u", SCHEMA)
    except LLMError as exc:
        outcome = exc
    return t, sleeps, outcome


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
def test_rate_limit_error_is_transient_and_carries_retry_after():
    assert issubclass(RateLimitError, TransientLLMError), "429 must still count as transient"
    assert RateLimitError("m", 7.0).retry_after == 7.0
    assert RateLimitError("m").retry_after is None, "retry_after defaults to None"


@pytest.mark.case("LLM-429-BACKOFF")
def test_rate_limit_thresholds_have_spec_values():
    c = THRESHOLDS
    assert c.LLM_RATE_LIMIT_ATTEMPTS == 6
    assert (c.LLM_RATE_LIMIT_BASE_S, c.LLM_RATE_LIMIT_CAP_S) == (2.0, 30.0)
    assert c.LLM_RATE_LIMIT_BUDGET_S == 60.0


@pytest.mark.case("LLM-429-BACKOFF")
@pytest.mark.parametrize(
    ("rng_value", "expected"),
    [(0.0, [1, 2, 4, 8, 16]), (1.0, [2, 4, 8, 16, 30])],
    ids=["rng-0", "rng-1"],
)
async def test_429_waits_are_capped_exponential_times_half_to_full_jitter(
    tmp_path, rng_value, expected
):
    t, sleeps, out = await run(tmp_path, [*rate_limits(5), OK_TEXT], rng_value)
    assert out == {"ok": True}, "5 failures then success returns the answer"
    assert t.calls == 6, "rate limits allow 6 attempts"
    assert sleeps == pytest.approx(expected), "wait = base*2**(k-1), cap 30, x(0.5+0.5*rng)"


@pytest.mark.case("LLM-429-BACKOFF")
@pytest.mark.parametrize("rng_value", [0.0, 0.5, 1.0])
async def test_429_total_waiting_never_exceeds_the_60s_budget(tmp_path, rng_value):
    _, sleeps, _ = await run(tmp_path, rate_limits(6), rng_value)
    assert sum(sleeps) <= THRESHOLDS.LLM_RATE_LIMIT_BUDGET_S, "waits must fit the 60 s budget"


@pytest.mark.case("LLM-429-BACKOFF")
async def test_ordinary_transient_errors_keep_the_short_policy_without_jitter(tmp_path):
    t, sleeps, out = await run(tmp_path, [TransientLLMError("503")] * 2 + [OK_TEXT], 1.0)
    assert out == {"ok": True} and t.calls == 3
    assert sleeps == [0.5, 1.0], "non-429 transient errors: 0.5 s doubling, no jitter"


@pytest.mark.case("LLM-429-GIVES-UP-AFTER-6")
async def test_six_straight_429s_raise_plain_llm_error_after_five_sleeps(tmp_path):
    t, sleeps, out = await run(tmp_path, rate_limits(6))
    assert isinstance(out, LLMError) and not isinstance(out, TransientLLMError), "final error"
    assert t.calls == 6, "exactly 6 transport calls"
    assert len(sleeps) == 5, "5 sleeps between 6 attempts"
    assert "6 attempts" in str(out), "message names the attempt count"


@pytest.mark.case("LLM-429-JITTER")
async def test_different_rng_values_give_different_waits_inside_half_to_full_delay(tmp_path):
    _, low, _ = await run(tmp_path, rate_limits(6), 0.2)
    _, high, _ = await run(tmp_path, rate_limits(6), 0.8)
    assert low != high, "jitter must depend on rng"
    for k, (a, b) in enumerate(zip(low, high, strict=True), start=1):
        d = min(2.0 * 2 ** (k - 1), 30.0)
        assert d / 2 <= a <= d and d / 2 <= b <= d, f"wait {k} must lie in [d/2, d], d={d}"


@pytest.mark.case("LLM-429-RETRY-AFTER")
async def test_retry_after_hint_replaces_the_computed_backoff_without_jitter(tmp_path):
    script = [RateLimitError("429", 7.0), *rate_limits(1), OK_TEXT]
    t, sleeps, out = await run(tmp_path, script, 1.0)
    assert out == {"ok": True} and t.calls == 3
    assert sleeps == pytest.approx([7.0, 4.0]), "hint used exactly once; next wait is computed"


@pytest.mark.case("LLM-429-RETRY-AFTER")
async def test_missing_retry_after_uses_the_computed_backoff(tmp_path):
    _, sleeps, _ = await run(tmp_path, [*rate_limits(1), OK_TEXT], 0.0)
    assert sleeps == pytest.approx([1.0]), "no hint: base * 2**0 * 0.5"


@pytest.mark.case("LLM-429-RETRY-AFTER-OVER-BUDGET")
async def test_retry_after_larger_than_remaining_budget_gives_up_at_once(tmp_path):
    t, sleeps, out = await run(tmp_path, [RateLimitError("429", 120.0), OK_TEXT])
    assert isinstance(out, LLMError) and not isinstance(out, TransientLLMError)
    assert sleeps == [], "never sleep minutes"
    assert t.calls == 1, "no retry once the hint exceeds the budget"


@pytest.mark.case("LLM-429-MIXED-ERRORS")
async def test_5xx_after_429s_is_judged_by_the_short_limit_over_the_whole_call(tmp_path):
    script = [*rate_limits(2), TransientLLMError("503"), TransientLLMError("503"), OK_TEXT]
    t, _, out = await run(tmp_path, script)
    assert isinstance(out, LLMError) and not isinstance(out, TransientLLMError)
    assert t.calls == 3, "429,429,503: the 503 meets the short limit of 3 across the call"
