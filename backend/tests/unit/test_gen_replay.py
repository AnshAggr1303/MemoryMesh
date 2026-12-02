"""Task 4.4: the seed replay extractor and the file loaders work on generated worlds."""

import asyncio

import evalpath  # noqa: F401
import pytest
from gen_helpers import tiny_world

from app.llm.fakes import SeedReplayExtractor
from app.registry import load_registry
from app.seed import SEED_DIR, load_claims, load_timeline


def _extractor_inputs() -> tuple[object, object, object]:
    from app.seed import load_claims_file, load_timeline_file

    w = tiny_world()
    return w, load_claims_file(w.dir / "claims.yaml"), load_timeline_file(w.dir / "episodes.yaml")


@pytest.mark.case("GEN-REPLAY-EXTRACTOR")
def test_the_file_loaders_read_the_seed_files_like_the_old_loaders() -> None:
    from app.seed import load_claims_file, load_timeline_file

    assert load_claims_file(SEED_DIR / "seed_claims.yaml") == load_claims()
    assert load_timeline_file(SEED_DIR / "seed_timeline.yaml") == load_timeline()


@pytest.mark.case("GEN-REPLAY-EXTRACTOR")
def test_the_timeline_loader_gives_generated_episodes_the_registry_trust() -> None:
    w, _, timeline = _extractor_inputs()
    reg = load_registry()
    assert [e.id for e in timeline] == [e["id"] for e in w.episodes]  # type: ignore[attr-defined]
    assert all(e.trust == reg.trust_for(e.source_type) for e in timeline), (  # type: ignore[attr-defined]
        "trust comes from the source type, as for the seed"
    )


@pytest.mark.case("GEN-REPLAY-EXTRACTOR")
def test_an_extractor_given_generated_claims_replays_them_for_every_generated_episode() -> None:
    w, claims, timeline = _extractor_inputs()
    ex = SeedReplayExtractor(claims=claims, timeline=timeline)  # type: ignore[arg-type]
    for ep in timeline:  # type: ignore[attr-defined]
        got = asyncio.run(ex.extract_claims(ep, []))
        want = w.claims[ep.id]  # type: ignore[attr-defined]
        assert [(c.subject, c.predicate, c.object, c.context) for c in got] == [
            (c["subject"], c["predicate"], str(c["object"]), c["context"]) for c in want
        ], f"{ep.id}: generated claims not replayed"
        assert all(c.evidence in ep.text for c in got)


@pytest.mark.case("GEN-REPLAY-EXTRACTOR")
def test_an_extractor_given_generated_claims_invents_nothing_for_a_seed_episode() -> None:
    _, claims, timeline = _extractor_inputs()
    ex = SeedReplayExtractor(claims=claims, timeline=timeline)  # type: ignore[arg-type]
    seed_e1 = load_timeline()[0]
    assert asyncio.run(ex.extract_claims(seed_e1, [])) == [], "no seed fallback in a generated run"


@pytest.mark.case("GEN-REPLAY-EXTRACTOR")
def test_the_extractor_without_arguments_still_replays_the_seed() -> None:
    ex = SeedReplayExtractor()
    e3 = next(e for e in load_timeline() if e.id == "E3")
    got = asyncio.run(ex.extract_claims(e3, []))
    assert got == load_claims()["E3"], "default behaviour for the seed must not change"
