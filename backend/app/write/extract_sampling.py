"""Sample the extractor N times per seed episode and report how often it matches (spec 3.2).

The real model is not deterministic even at temperature 0, so the recording in
seed/llm_cache.jsonl is a single draw. Sampling takes separate, fresh draws: every sample gets
its own empty cache file, so nothing is replayed and the recording is never touched.
"""

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.llm.client import LLMError
from app.models import Claim, Episode
from app.registry import Registry
from app.write.extract_compare import diff
from app.write.worker import Extractor

TEXT_WIDTH = 60  # the report's text column


@dataclass(frozen=True)
class SampleResult:
    ok: bool  # matched the hand-checked claims
    error: str | None  # set only when the LLM call itself failed
    problems: list[str]  # what differed, from extract_compare.diff


@dataclass(frozen=True)
class EpisodeSampling:
    episode_id: str
    text: str
    samples: list[SampleResult]

    @property
    def passes(self) -> int:
        return sum(s.ok for s in self.samples)

    @property
    def errors(self) -> int:
        return sum(s.error is not None for s in self.samples)

    @property
    def rate(self) -> float:
        return self.passes / len(self.samples)


async def run_sampling(
    episodes: list[Episode],
    expected: dict[str, list[Claim]],
    registry: Registry,
    make_extractor: Callable[[Path], Extractor],
    samples: int,
    workdir: Path,
    known_entities: list[str],
    on_episode: Callable[[EpisodeSampling], None] | None = None,
    delay_s: float = 0.0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> list[EpisodeSampling]:
    if samples < 1:
        raise ValueError("samples must be at least 1")
    results: list[EpisodeSampling] = []
    first_request = True
    for ep in episodes:
        drawn: list[SampleResult] = []
        for i in range(1, samples + 1):
            cache_path = workdir / f"{ep.id}-sample{i}.jsonl"
            if cache_path.exists():
                raise FileExistsError(f"{cache_path} already exists: samples need fresh caches")
            if delay_s and not first_request:
                await sleep(delay_s)  # stay under the API's per-minute limit
            first_request = False
            extractor = make_extractor(cache_path)  # a new extractor, so no state is shared
            try:
                got = await extractor.extract_claims(ep, known_entities)
            except LLMError as exc:  # a failed request is a failed sample; any other error is a bug
                drawn.append(SampleResult(ok=False, error=str(exc), problems=[]))
                continue
            problems = diff(got, expected[ep.id], registry)
            drawn.append(SampleResult(ok=not problems, error=None, problems=problems))
        result = EpisodeSampling(episode_id=ep.id, text=ep.text, samples=drawn)
        results.append(result)
        if on_episode is not None:
            on_episode(result)
    return results


def _percent(part: int, whole: int) -> int:
    return int(100 * part / whole + 0.5)


def _oneline(text: str) -> str:
    """Model and episode text is untrusted Markdown input: one line, and no backticks that could
    open or close a code span."""
    return " ".join(text.split()).replace("`", "'")


def _cell(text: str) -> str:
    text = _oneline(text)
    text = text if len(text) <= TEXT_WIDTH else text[: TEXT_WIDTH - 3] + "..."
    return text.replace("|", "\\|")  # escape last, so the cut cannot land inside an escape


def render_report(
    results: list[EpisodeSampling],
    *,
    model: str,
    samples: int,
    generated_on: date,
    prompt_id: str,
) -> str:
    """Deterministic Markdown: the same results always render to the same text."""
    total = len(results) * samples
    matched = sum(r.passes for r in results)
    steady = sum(r.passes == len(r.samples) for r in results)
    out = [
        "# Extraction sampling",
        "",
        f"Model: `{model}` | Samples per episode: {samples} | "
        f"Date: {generated_on:%Y-%m-%d} | Prompt fingerprint: `{prompt_id}`",
        "",
        "## How to read this",
        "",
        "The recording in `seed/llm_cache.jsonl` is a single draw: the model is not deterministic "
        "even at temperature 0, so one recorded answer can be luckier or unluckier than the "
        "model's usual behaviour. These samples are separate, fresh draws (each in its own "
        "throwaway cache) that never touch the recording. An LLM error counts as a failed sample.",
        "",
        f"With only {samples} sample{'s' if samples != 1 else ''} per episode these are "
        "indicative counts, not estimates.",
        "",
        "## Per-episode pass rate",
        "",
        "| Episode | Pass rate | Passes | Errors | Text |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in results:
        rate = f"{r.passes}/{len(r.samples)} ({_percent(r.passes, len(r.samples))}%)"
        out.append(f"| {r.episode_id} | {rate} | {r.passes} | {r.errors} | {_cell(r.text)} |")
    out += [
        "",
        f"**{matched} of {total} samples matched ({_percent(matched, total)}%).**",
        "",
        f"Episodes matching in every sample: {steady} of {len(results)}",
    ]
    errored = sum(r.errors for r in results)
    if errored:
        out += [
            "",
            f"**Note: {errored} of {total} samples failed with an LLM error (a rate limit, an "
            "outage or an unusable answer) and count as failed. Rate limits and outages say "
            "nothing about the model, so the pass rates above may understate it; an unusable "
            "answer is a real model failure. Rerun with a larger `--delay` to rule out rate "
            "limits.**",
        ]
    for r in results:
        if r.passes == len(r.samples):
            continue
        seen: Counter[str] = Counter()
        for s in r.samples:
            if s.error is not None:
                seen[f"{_oneline(s.error)[:200]} (LLM error)"] += 1
            seen.update(
                {_oneline(line) for line in s.problems}
            )  # once per sample, however many times it repeats
        out += ["", f"### {r.episode_id}: what failed", ""]
        out += [f"- `{line}`: {n} of {len(r.samples)} samples" for line, n in seen.most_common()]
    out += [
        "",
        "## Reproduce",
        "",
        f"`python scripts/compare_extraction.py --samples {samples}` (needs GEMINI_API_KEY; "
        f"makes {samples} requests per episode, and results vary from run to run).",
        "",
    ]
    return "\n".join(out)
