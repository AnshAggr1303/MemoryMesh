"""Task 7.5: forgetting a user recomputes the confidence of workspace facts that lose a source."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from flow import rows

from app.clock import FixedClock
from app.confidence import noisy_or
from app.config import THRESHOLDS, get_settings
from app.models import Claim, EpisodeIn
from app.registry import load_registry
from app.write.forget import delete_user
from app.write.ingest import ingest
from app.write.worker import Worker
from factories import claim, utc
from fakes import FakeJudge, HashEmbedder, ScriptedExtractor

REG = load_registry()
Run = Callable[..., Any]
PY, PG = "runs_python", "runs_postgres"


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


def source_conf(extraction: float, source_type: str) -> float:
    """What the worker stores for one source: clamp(extraction_confidence) * trust."""
    clamped = min(max(extraction, THRESHOLDS.EXTRACT_CONF_MIN), THRESHOLDS.EXTRACT_CONF_MAX)
    return clamped * REG.trust_for(source_type)


C1 = source_conf(0.80, "deploy_log")
C2 = source_conf(0.70, "ops_chat")


async def _setup(driver: Any) -> dict[str, float]:
    """Fact python=3.12.4 has two sources (deploy_log, and ops_chat by user u1);
    fact postgres=16 has only the deploy_log source. Returns confidences before deleting."""
    script: dict[str, list[Claim]] = {}
    worker = Worker(driver, REG, ScriptedExtractor(script), FakeJudge(), embed=HashEmbedder())
    await worker.start()
    clock = FixedClock(utc(2026, 4, 1))
    try:
        for text, source_type, user, claims in (
            (
                "first",
                "deploy_log",
                None,
                [
                    claim("3.12.4", extraction_confidence=0.80),
                    claim("16", predicate=PG, extraction_confidence=0.80),
                ],
            ),
            ("second", "ops_chat", "u1", [claim("3.12.4", extraction_confidence=0.70)]),
        ):
            script[text] = claims
            ep, created = await ingest(
                driver,
                EpisodeIn(
                    text=text, source_name=f"{source_type}-{text}", source_type=source_type,
                    occurred_at=utc(2026, 3, 1 if text == "first" else 2), user_id=user,
                ),
                clock, REG, workspace_id="A",
            )  # fmt: skip
            assert created
            worker.submit(ep.id, "A")
            await worker.drain()
    finally:
        await worker.stop()
    return await _confidences(driver)


async def _confidences(driver: Any) -> dict[str, float]:
    got = await rows(
        driver, "MATCH (f:Fact {workspace_id:'A'}) RETURN f.predicate AS p, f.confidence AS c"
    )
    return {r["p"]: r["c"] for r in got}


@pytest.mark.integration
@pytest.mark.case("AUTH-DELETE-USER-RECOMPUTES-CONFIDENCE")
def test_a_fact_that_loses_a_source_falls_back_to_the_remaining_sources_confidence(
    use_fakes: None, clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> tuple[dict[str, float], dict[str, float], dict[str, Any]]:
        before = await _setup(driver)
        counts = await delete_user(driver, "A", "u1")
        return before, await _confidences(driver), counts

    before, after, counts = run_db(go)
    assert before[PY] == pytest.approx(noisy_or(C1, C2), abs=0.005), "setup: R5 corroborated it"
    assert counts["episodes"] == 1, "setup: u1 wrote one episode"
    assert after[PY] == pytest.approx(C1, abs=0.005), (
        "confidence must be recomputed from the sources that remain, not left at noisy_or(c1, c2)"
    )


@pytest.mark.integration
@pytest.mark.case("AUTH-DELETE-USER-RECOMPUTES-CONFIDENCE")
def test_the_fact_survives_losing_a_source_and_stays_current(
    use_fakes: None, clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> list[dict[str, Any]]:
        await _setup(driver)
        await delete_user(driver, "A", "u1")
        return await rows(
            driver, f"MATCH (f:Fact {{predicate:'{PY}'}}) RETURN f.status AS st, f.valid_to AS vt"
        )

    assert run_db(go) == [{"st": "current", "vt": None}], "the workspace fact stays, still open"


@pytest.mark.integration
@pytest.mark.case("AUTH-DELETE-USER-RECOMPUTES-CONFIDENCE")
def test_a_fact_whose_sources_are_all_untouched_keeps_its_confidence(
    use_fakes: None, clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> tuple[dict[str, float], dict[str, float]]:
        before = await _setup(driver)
        await delete_user(driver, "A", "u1")
        return before, await _confidences(driver)

    before, after = run_db(go)
    assert before[PG] == pytest.approx(C1, abs=0.005), "setup: one source"
    assert after[PG] == pytest.approx(before[PG], abs=1e-9), "no source lost: nothing recomputed"
