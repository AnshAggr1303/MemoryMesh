"""Sampling the extractor N times with fresh caches (3.2 follow-up). No network."""

import hashlib
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from app.config import REPO_ROOT
from app.llm.client import LLMError
from app.models import Claim, Episode
from app.registry import load_registry
from app.write.extract_sampling import EpisodeSampling, SampleResult, render_report, run_sampling
from seed_files import load_claims, load_timeline

REG = load_registry()
EXPECTED = load_claims()
RECORDING = REPO_ROOT / "seed" / "llm_cache.jsonl"
KNOWN = ["payments-api"]


def episodes(n: int = 3) -> list[Episode]:
    return load_timeline()[:n]


class ScriptedExtractor:
    """Outcomes per episode id, consumed one per call: ok | bad | llm-error | bug."""

    def __init__(self, script: dict[str, list[str]], cache_path: Path, calls: dict[str, int]):
        self.script, self.cache_path, self.calls = script, cache_path, calls

    async def extract_claims(self, ep: Episode, known_entities: list[str]) -> list[Claim]:
        assert known_entities == KNOWN
        n = self.calls.get(ep.id, 0)
        self.calls[ep.id] = n + 1
        outcome = self.script[ep.id][n]
        self.cache_path.write_text("{}\n")  # simulate a cache write
        if outcome == "ok":
            return [c.model_copy(deep=True) for c in EXPECTED[ep.id]]
        if outcome == "bad":
            return []
        if outcome == "llm-error":
            raise LLMError("boom-503")
        raise RuntimeError("bug in extractor")


class Harness:
    def __init__(self, script: dict[str, list[str]]):
        self.script, self.paths, self.calls = script, [], {}

    def make(self, path: Path) -> ScriptedExtractor:
        self.paths.append(path)
        return ScriptedExtractor(self.script, path, self.calls)


async def run(h: Harness, eps: list[Episode], samples: int, workdir: Path) -> list[EpisodeSampling]:
    return await run_sampling(eps, EXPECTED, REG, h.make, samples, workdir, KNOWN)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---- EXT-SAMPLING-FRESH-CACHES


@pytest.mark.case("EXT-SAMPLING-FRESH-CACHES")
async def test_every_sample_gets_its_own_new_cache_path_inside_the_workdir(tmp_path: Path) -> None:
    eps = episodes(3)
    h = Harness({e.id: ["ok"] * 3 for e in eps})
    await run(h, eps, 3, tmp_path)
    assert len(h.paths) == 9, "one extractor per episode per sample"
    assert len(set(h.paths)) == 9, "cache paths must be distinct so samples are independent"
    assert all(p.parent == tmp_path for p in h.paths), "caches must live in the workdir"
    assert h.paths[0] == tmp_path / f"{eps[0].id}-sample1.jsonl"


@pytest.mark.case("EXT-SAMPLING-FRESH-CACHES")
async def test_no_sample_ever_uses_the_recorded_seed_cache(tmp_path: Path) -> None:
    eps = episodes(2)
    h = Harness({e.id: ["ok"] * 2 for e in eps})
    await run(h, eps, 2, tmp_path)
    assert RECORDING not in h.paths, "the recording must never be a sample cache"
    assert all(RECORDING.resolve() != p.resolve() for p in h.paths)


@pytest.mark.case("EXT-SAMPLING-FRESH-CACHES")
async def test_cache_paths_did_not_exist_before_the_sample_ran(tmp_path: Path) -> None:
    eps = episodes(2)
    seen: list[bool] = []

    def make(path: Path) -> ScriptedExtractor:
        seen.append(path.exists())
        return ScriptedExtractor({e.id: ["ok"] * 2 for e in eps}, path, {})

    await run_sampling(eps, EXPECTED, REG, make, 2, tmp_path, KNOWN)
    assert seen == [False] * 4, "a sample cache must be fresh when its extractor is built"


@pytest.mark.case("EXT-SAMPLING-FRESH-CACHES")
async def test_a_preexisting_cache_file_raises_instead_of_being_reused(tmp_path: Path) -> None:
    eps = episodes(2)
    (tmp_path / f"{eps[1].id}-sample1.jsonl").write_text("stale\n")
    h = Harness({e.id: ["ok"] for e in eps})
    with pytest.raises(FileExistsError):
        await run(h, eps, 1, tmp_path)


@pytest.mark.case("EXT-SAMPLING-FRESH-CACHES")
async def test_sampling_leaves_the_recorded_cache_bytes_unchanged(tmp_path: Path) -> None:
    before = sha(RECORDING)
    eps = episodes(3)
    await run(Harness({e.id: ["ok", "bad", "llm-error"] for e in eps}), eps, 3, tmp_path)
    assert sha(RECORDING) == before, "sampling must never write seed/llm_cache.jsonl"


# ---- EXT-SAMPLING-PASS-RATE


@pytest.mark.case("EXT-SAMPLING-PASS-RATE")
async def test_passes_errors_and_rate_are_counted_per_episode_in_order(tmp_path: Path) -> None:
    eps = episodes(3)
    script = {
        eps[0].id: ["ok", "ok", "ok"],
        eps[1].id: ["ok", "bad", "ok"],
        eps[2].id: ["bad", "llm-error", "llm-error"],
    }
    res = await run(Harness(script), eps, 3, tmp_path)
    assert [r.episode_id for r in res] == [e.id for e in eps], "order must be preserved"
    assert [r.text for r in res] == [e.text for e in eps]
    assert [r.passes for r in res] == [3, 2, 0]
    assert [r.errors for r in res] == [0, 0, 2]
    assert res[1].rate == pytest.approx(2 / 3, abs=0.005)
    assert res[0].rate == pytest.approx(1.0)
    assert res[2].rate == pytest.approx(0.0)
    assert all(len(r.samples) == 3 for r in res)


@pytest.mark.case("EXT-SAMPLING-PASS-RATE")
async def test_an_llm_error_is_a_failed_sample_with_the_message_and_no_problems(
    tmp_path: Path,
) -> None:
    eps = episodes(1)
    [res] = await run(Harness({eps[0].id: ["llm-error"]}), eps, 1, tmp_path)
    s = res.samples[0]
    assert s.ok is False, "an LLM error must never count as a pass"
    assert s.error is not None and "boom-503" in s.error
    assert s.problems == []


@pytest.mark.case("EXT-SAMPLING-PASS-RATE")
async def test_a_mismatch_is_a_failed_sample_with_diff_lines_and_no_error(tmp_path: Path) -> None:
    eps = episodes(1)
    [res] = await run(Harness({eps[0].id: ["bad", "ok"]}), eps, 2, tmp_path)
    bad, good = res.samples
    assert bad.ok is False and bad.error is None
    assert any(p.startswith("missing:") for p in bad.problems)
    assert good == SampleResult(ok=True, error=None, problems=[])


@pytest.mark.case("EXT-SAMPLING-PASS-RATE")
async def test_a_non_llm_exception_propagates_and_is_not_counted_as_a_sample(
    tmp_path: Path,
) -> None:
    eps = episodes(2)
    with pytest.raises(RuntimeError, match="bug in extractor"):
        await run(Harness({eps[0].id: ["ok"], eps[1].id: ["bug"]}), eps, 1, tmp_path)


@pytest.mark.case("EXT-SAMPLING-PASS-RATE")
@pytest.mark.parametrize("n", [0, -1])
async def test_fewer_than_one_sample_raises_before_any_extractor_is_built(
    tmp_path: Path, n: int
) -> None:
    h = Harness({})
    with pytest.raises(ValueError):
        await run(h, episodes(2), n, tmp_path)
    assert h.paths == [], "no extractor may be built when samples < 1"
    assert list(tmp_path.iterdir()) == []


# ---- EXT-SAMPLING-REPORT


def sampling(eid: str, text: str, samples: list[SampleResult]) -> EpisodeSampling:
    return EpisodeSampling(episode_id=eid, text=text, samples=samples)


OK = SampleResult(ok=True, error=None, problems=[])


def miss(*lines: str) -> SampleResult:
    return SampleResult(ok=False, error=None, problems=list(lines))


LLM_ERR = SampleResult(ok=False, error="boom-503", problems=[])
LONG = "x" * 100


def results() -> list[EpisodeSampling]:
    return [
        sampling("E1", "payments-api runs Python 3.10 in prod.", [OK, OK, OK]),
        sampling(
            "E2",
            LONG,
            [OK, miss("missing: A-claim", "unexpected: B-claim"), miss("missing: A-claim")],
        ),
        sampling("E3", "third", [LLM_ERR, OK, LLM_ERR]),
    ]


def report() -> str:
    return render_report(
        results(),
        model="gemini-test-1",
        samples=3,
        generated_on=date(2026, 12, 2),
        prompt_id="ab12cd34",
    )


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_is_deterministic_markdown_with_a_title() -> None:
    assert report() == report(), "same inputs must give identical text"
    assert report().splitlines()[0].startswith("# ")


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_states_model_samples_date_and_prompt_fingerprint() -> None:
    r = report()
    for needle in ("gemini-test-1", "2026-12-02", "ab12cd34"):
        assert needle in r, f"report must state {needle}"


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_table_has_header_and_one_row_per_episode_with_rates() -> None:
    lines = report().splitlines()
    header = next(ln for ln in lines if ln.startswith("|") and "Episode" in ln)
    for col in ("Episode", "Pass rate", "Passes", "Errors", "Text"):
        assert col in header
    row = {
        e: next(ln for ln in lines if ln.startswith("|") and f" {e} " in ln)
        for e in ("E1", "E2", "E3")
    }
    assert "3/3 (100%)" in row["E1"]
    assert "1/3 (33%)" in row["E2"]
    assert "1/3 (33%)" in row["E3"]
    cells = [c.strip() for c in row["E3"].strip("|").split("|")]
    assert cells[3] == "2", "E3 had two LLM errors in the Errors column"


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_truncates_long_episode_text_to_60_characters() -> None:
    r = report()
    row = next(ln for ln in r.splitlines() if ln.startswith("|") and " E2 " in ln)
    text_cell = row.strip().strip("|").split("|")[-1].strip()
    assert len(text_cell) <= 60
    assert LONG not in r


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_overall_line_counts_matched_samples_over_episodes_times_samples() -> None:
    assert "5 of 9 samples matched (56%)" in report()


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_counts_episodes_that_matched_in_every_sample() -> None:
    assert "Episodes matching in every sample: 1 of 3" in report()


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_groups_distinct_problem_lines_with_how_many_samples_showed_each() -> None:
    lines = report().splitlines()
    a = next(ln for ln in lines if "missing: A-claim" in ln)
    b = next(ln for ln in lines if "unexpected: B-claim" in ln)
    assert "2" in a, "missing: A-claim showed in 2 samples"
    assert "1" in b
    assert sum("missing: A-claim" in ln for ln in lines) == 1, "distinct lines are listed once"


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_lists_an_llm_error_as_its_own_line_and_skips_clean_episodes() -> None:
    lines = report().splitlines()
    err = next(ln for ln in lines if "boom-503" in ln)
    assert "2" in err, "the LLM error happened in 2 samples"
    all_ok = render_report(
        [sampling("E1", "t", [OK, OK])],
        model="m",
        samples=2,
        generated_on=date(2026, 12, 2),
        prompt_id="00000000",
    )
    assert "Episodes matching in every sample: 1 of 1" in all_ok
    assert "missing:" not in all_ok and "boom" not in all_ok


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_report_explains_the_recording_is_one_draw_and_gives_the_reproduce_command() -> None:
    r = report()
    assert "How to read this" in r
    assert "seed/llm_cache.jsonl" in r and "single draw" in r
    assert "python scripts/compare_extraction.py --samples 3" in r
    assert "Reproduce" in r


# ---- EXT-SAMPLING-CLI-GUARDS


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "GEMINI_API_KEY": ""}  # a guard that works must exit before any request
    return subprocess.run(
        [sys.executable, "scripts/compare_extraction.py", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.case("EXT-SAMPLING-CLI-GUARDS")
def test_samples_with_offline_is_refused_with_exit_2_because_fresh_samples_need_the_network() -> (
    None
):
    p = run_cli("--samples", "2", "--offline")
    assert p.returncode == 2
    assert "network" in p.stderr.lower()
    assert "Traceback" not in p.stderr


@pytest.mark.case("EXT-SAMPLING-CLI-GUARDS")
@pytest.mark.parametrize("n", ["-1", "-5"])
def test_a_negative_sample_count_is_refused_with_exit_2_naming_the_minimum(n: str) -> None:
    p = run_cli("--samples", n)
    assert p.returncode == 2
    assert "at least 1" in p.stderr
    assert "Traceback" not in p.stderr


# ---- EXT-SAMPLING-PACING / EXT-SAMPLING-ERROR-WARNING


@pytest.mark.case("EXT-SAMPLING-PACING")
async def test_delay_is_waited_between_requests_but_not_before_the_first_or_after_the_last(
    tmp_path: Path,
) -> None:
    eps = episodes(2)
    h = Harness({e.id: ["ok"] * 2 for e in eps})
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    await run_sampling(eps, EXPECTED, REG, h.make, 2, tmp_path, KNOWN, delay_s=4.5, sleep=sleep)
    assert waits == [4.5, 4.5, 4.5], "4 requests => 3 gaps, across episode boundaries too"


@pytest.mark.case("EXT-SAMPLING-PACING")
async def test_no_delay_means_no_waiting(tmp_path: Path) -> None:
    eps = episodes(2)
    h = Harness({e.id: ["ok"] * 2 for e in eps})
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    await run_sampling(eps, EXPECTED, REG, h.make, 2, tmp_path, KNOWN, sleep=sleep)
    assert waits == []


@pytest.mark.case("EXT-SAMPLING-ERROR-WARNING")
def test_report_warns_when_samples_failed_from_errors_and_not_otherwise() -> None:
    warned = report()  # E3 has two LLM-error samples
    note = next(ln for ln in warned.splitlines() if "understate" in ln)
    assert "2" in note and "--delay" in note, "says how many samples errored and what to do"
    clean = render_report(
        [sampling("E1", "t", [OK, miss("missing: A-claim")])],
        model="m",
        samples=2,
        generated_on=date(2026, 12, 2),
        prompt_id="00000000",
    )
    assert "understate" not in clean, "wrong answers are not errors: no warning"


@pytest.mark.case("EXT-SAMPLING-REPORT-HONEST")
def test_report_says_small_samples_give_indicative_counts_not_estimates() -> None:
    r = report()
    assert "indicative counts, not estimates" in r
    assert "3 samples per episode" in r, "the caveat names the actual N"


@pytest.mark.case("EXT-SAMPLING-REPORT-HONEST")
def test_error_warning_covers_unusable_answers_as_well_as_rate_limits() -> None:
    note = next(ln for ln in report().splitlines() if "understate" in ln)
    for kind in ("rate limit", "outage", "unusable answer"):
        assert kind in note, f"the warning must not blame the service only: add {kind!r}"


@pytest.mark.case("EXT-SAMPLING-REPORT-HONEST")
def test_backticks_and_newlines_cannot_break_the_table_or_the_code_spans() -> None:
    nasty = sampling(
        "E9",
        "has `ticks`\nand a newline | and a pipe",
        [miss("missing: weird `value`\nwith newline"), OK, OK],
    )
    r = render_report(
        [nasty], model="m", samples=3, generated_on=date(2026, 12, 2), prompt_id="00000000"
    )
    row = [ln for ln in r.splitlines() if ln.startswith("|") and " E9 " in ln]
    assert len(row) == 1, "episode text with a newline stays on one table row"
    assert "`" not in row[0], "a backtick in the text is neutralised"
    weird = [ln for ln in r.splitlines() if "weird" in ln]
    assert len(weird) == 1, "a newline in a problem line must not split it"
    assert weird[0].count("`") == 2, "exactly one code span: the line's own backticks are removed"
