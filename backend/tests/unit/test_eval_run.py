"""Task 4.3: run_eval, errored questions, reproducibility from the cache, the cache copy.

Fake runners and fake transports only: no network, no DB.
"""

import hashlib
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401
import pytest
from baseline_rag import BaselineRunner  # type: ignore[import-not-found]
from eval_helpers import (
    CallRunner,
    CountingTransport,
    answering,
    eval_config,
    question,
    seed_questions,
)
from evalpath import REPO_ROOT
from harness import (  # type: ignore[import-not-found]
    DEFAULT_OUT,
    TrackingClient,
    parse_args,
    prepare_cache,
    run_eval,
)
from results import render_results  # type: ignore[import-not-found]
from scoring import Outcome, totals  # type: ignore[import-not-found]

from app.config import Settings
from app.llm.client import LLMClient, LLMError
from fakes import FakeJsonClient

Q1 = question("q1")
Q2 = question("q2", "context", "3.13", "payments-api/runs_python/staging", text="staging?")
Q3 = question("q3", "as-of", "3.11", text="17 Feb?", as_of="2026-02-17")


def _tracker(client: Any = None) -> Any:
    return TrackingClient(client or FakeJsonClient(None))


def _run(systems: dict[str, Any], questions: list[dict[str, Any]], tracker: Any = None) -> Any:
    return run_eval(eval_config(), questions, systems, tracker or _tracker(), ingest="seed")


def _fails_first_n(n: int, value: str = "3.12.4") -> CallRunner:
    async def fn(q: dict[str, Any], attempt: int) -> Outcome:
        if attempt <= n:
            raise LLMError("LLM request failed after 4 attempts: 429")
        return Outcome(value)

    return CallRunner(fn)


def _run_of(result: Any, qid: str, system: str = "baseline") -> Any:
    return next(r.runs[system] for r in result.results if r.question["id"] == qid)


# ---------- EVAL-ERRORED-RETRIED-NOT-WRONG ----------


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_a_failed_question_that_succeeds_on_the_retry_is_ok_and_counted_normally() -> None:
    runner = _fails_first_n(1)
    result = _run({"baseline": runner}, [Q1])
    run = _run_of(result, "q1")
    assert runner.attempts == {"q1": 2}
    assert run.status == "ok" and run.score.passed, "the retry's answer is scored like any other"


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_a_question_failing_twice_stays_errored_after_exactly_one_retry() -> None:
    runner = _fails_first_n(99)
    result = _run({"baseline": runner}, [Q1])
    run = _run_of(result, "q1")
    assert runner.attempts == {"q1": 2}, "retried ONCE, not until it works"
    assert run.status == "errored"
    assert run.outcome is None and run.score is None, "an errored run carries no value to score"


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_the_retry_happens_at_the_end_of_the_run_not_straight_away() -> None:
    async def fn(q: dict[str, Any], attempt: int) -> Outcome:
        if q["id"] == "q1" and attempt == 1:
            raise LLMError("429")
        return Outcome("3.12.4")

    runner = CallRunner(fn)
    _run({"baseline": runner}, [Q1, Q2, Q3])
    assert runner.order == ["q1", "q2", "q3", "q1"]


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_a_failing_question_never_crashes_the_run_and_the_others_are_scored() -> None:
    async def fn(q: dict[str, Any], attempt: int) -> Outcome:
        if q["id"] == "q2":
            raise LLMError("boom")
        return Outcome(q["expected_value"])

    result = _run({"baseline": CallRunner(fn)}, [Q1, Q2, Q3])
    assert [_run_of(result, q).status for q in ("q1", "q2", "q3")] == ["ok", "errored", "ok"]
    assert _run_of(result, "q3").score.passed


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_an_errored_question_is_never_counted_as_wrong() -> None:
    result = _run({"baseline": _fails_first_n(99)}, [Q1])
    t = totals(result.results, "baseline")["current"]
    assert (t.passed, t.answered, t.errored, t.total) == (0, 0, 1, 1)


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_the_systems_are_retried_independently() -> None:
    bad, good = _fails_first_n(99), answering("3.12.4")
    result = _run({"memorymesh": bad, "baseline": good}, [Q1])
    assert _run_of(result, "q1", "memorymesh").status == "errored"
    assert _run_of(result, "q1", "baseline").status == "ok"
    assert good.attempts == {"q1": 1}, "a healthy system is not re-run because the other failed"


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_a_failure_absorbed_by_a_fallback_still_marks_the_question_errored() -> None:
    tracker = _tracker(FakeJsonClient(exc=LLMError("quota")))

    async def fn(q: dict[str, Any], attempt: int) -> Outcome:
        try:
            await tracker.generate_json("sys", "user", {})
        except Exception:  # like the answer's deterministic fallback or the query parser's
            return Outcome("3.12.4")  # a plausible-looking value from the fallback path
        raise AssertionError("the fake client should have failed")

    runner = CallRunner(fn)
    result = _run({"baseline": runner}, [Q1], tracker)
    run = _run_of(result, "q1")
    assert run.status == "errored", "a degraded answer is not a real measurement"
    assert run.outcome is None, "the fallback's value is discarded, not scored"


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
def test_an_absorbed_failure_that_clears_on_the_retry_ends_ok() -> None:
    class FlakyClient(FakeJsonClient):
        async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Any:
            self.calls.append((system, user, schema))
            if len(self.calls) == 1:
                raise LLMError("429")
            return {"ok": True}

    tracker = _tracker(FlakyClient())

    async def fn(q: dict[str, Any], attempt: int) -> Outcome:
        try:
            await tracker.generate_json("s", "u", {})
        except LLMError:
            pass  # absorbed
        return Outcome("3.12.4")

    result = _run({"baseline": CallRunner(fn)}, [Q1], tracker)
    assert _run_of(result, "q1").status == "ok", (
        "failures of the first try must not poison the retry"
    )


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
async def test_tracking_client_counts_failures_and_still_raises_them() -> None:
    tracker = _tracker(FakeJsonClient(exc=LLMError("quota")))
    with pytest.raises(LLMError):
        await tracker.generate_json("s", "u", {})
    assert tracker.failures == 1


@pytest.mark.case("EVAL-ERRORED-RETRIED-NOT-WRONG")
async def test_tracking_client_passes_successes_through_without_counting() -> None:
    inner = FakeJsonClient({"answer_value": "x"})
    tracker = _tracker(inner)
    assert await tracker.generate_json("s", "u", {}) == {"answer_value": "x"}
    assert tracker.failures == 0 and len(inner.calls) == 1


# ---------- EVAL-REPORT-WRITTEN (pure part: seed questions + fakes) ----------


@pytest.mark.case("EVAL-REPORT-WRITTEN")
def test_seed_questions_with_fake_systems_render_both_columns_and_a_totals_line_per_category() -> (
    None
):
    qs = seed_questions()
    result = _run({"memorymesh": answering("3.12.4"), "baseline": answering("3.10")}, qs)
    assert len(result.results) == 16
    text = render_results(result)
    assert "| MemoryMesh |" in text and "| Baseline |" in text
    for cat in ("current", "as-of", "context", "conflict", "dependency"):
        assert f"**{cat}**: MemoryMesh " in text, f"no totals line for {cat}"
    assert "**overall**: MemoryMesh " in text
    assert sum(1 for line in text.splitlines() if line.startswith("| q")) == 16


@pytest.mark.case("EVAL-REPORT-WRITTEN")
def test_the_default_output_is_results_md_and_the_default_set_is_runnable() -> None:
    assert DEFAULT_OUT == REPO_ROOT / "eval" / "results.md", "the owner asked for results.md"
    args = parse_args(["--set", "seed"])
    assert Path(args.out) == DEFAULT_OUT
    assert args.ingest == "seed", "the documented command must work with no LLM for ingestion"


# ---------- EVAL-REPRODUCIBLE-FROM-CACHE (baseline alone, no DB) ----------


def _baseline_run(cache: Path, transport: CountingTransport) -> Any:
    settings = Settings(gemini_api_key=None, llm_cache_path=cache)
    client = LLMClient(settings, transport=transport)  # a NEW client each time, same cache file
    tracker = TrackingClient(client)
    cfg = eval_config()
    runner = BaselineRunner(cfg, tracker, tracker.embedder)
    return run_eval(cfg, seed_questions(), {"baseline": runner}, tracker, ingest="seed")


def _snapshot(result: Any) -> list[tuple[Any, ...]]:
    return [
        (
            r.question["id"],
            r.runs["baseline"].status,
            r.runs["baseline"].outcome,
            r.runs["baseline"].score,
        )
        for r in result.results
    ]


@pytest.mark.case("EVAL-REPRODUCIBLE-FROM-CACHE")
def test_a_second_baseline_run_on_the_same_cache_makes_no_transport_calls(tmp_path: Path) -> None:
    cache = tmp_path / "eval_cache.jsonl"
    t1, t2 = CountingTransport(), CountingTransport()
    first = _baseline_run(cache, t1)
    second = _baseline_run(cache, t2)
    assert t1.calls > 0, "test setup: the first run must have used the transport"
    assert t2.calls == 0, "every answer and embedding must come from the cache the first run wrote"
    assert _snapshot(second) == _snapshot(first), "identical outcomes and scores"
    assert all(r.runs["baseline"].status == "ok" for r in first.results)


# ---------- EVAL-CACHE-COPY-OF-SEED ----------


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.case("EVAL-CACHE-COPY-OF-SEED")
def test_a_missing_cache_starts_as_a_copy_of_the_seed_recording(tmp_path: Path) -> None:
    seed = tmp_path / "seed_llm_cache.jsonl"
    seed.write_text('{"key": "k1", "response": 1}\n{"key": "k2", "response": 2}\n')
    cache = tmp_path / "run" / "eval_cache.jsonl"
    prepare_cache(cache, seed_cache=seed)
    assert cache.read_bytes() == seed.read_bytes()


@pytest.mark.case("EVAL-CACHE-COPY-OF-SEED")
def test_an_existing_cache_is_left_alone(tmp_path: Path) -> None:
    seed = tmp_path / "seed.jsonl"
    seed.write_text("seed\n")
    cache = tmp_path / "mine.jsonl"
    cache.write_text("my own answers\n")
    prepare_cache(cache, seed_cache=seed)
    assert cache.read_text() == "my own answers\n", "never overwrite a cache a run has been filling"


@pytest.mark.case("EVAL-CACHE-COPY-OF-SEED")
def test_writes_to_the_copy_never_reach_the_seed_recording(tmp_path: Path) -> None:
    real_seed = REPO_ROOT / "seed" / "llm_cache.jsonl"
    before = _sha(real_seed)
    cache = tmp_path / "copy.jsonl"
    prepare_cache(cache, seed_cache=real_seed)
    with cache.open("a") as f:
        f.write('{"key": "new", "kind": "generate", "model": "m", "response": {}}\n')
    assert _sha(real_seed) == before, "the seed recording is read-only for the eval"
    assert cache.stat().st_size > real_seed.stat().st_size


@pytest.mark.case("EVAL-CACHE-COPY-OF-SEED")
def test_the_default_seed_cache_is_the_repos_recording(tmp_path: Path) -> None:
    cache = tmp_path / "c.jsonl"
    prepare_cache(cache)
    assert cache.read_bytes() == (REPO_ROOT / "seed" / "llm_cache.jsonl").read_bytes()
