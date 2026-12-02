"""Task 4.4: the rendered episodes and claims of the default 20 services x 180 days world."""

import re
from typing import Any

import evalpath  # noqa: F401
import pytest
from gen_helpers import START, d, default_world

from app.registry import load_registry

ENV_WORDS = {
    "prod", "production", "dev", "development", "stage", "staging", "test", "qa", "canary", "live",
}  # fmt: skip
TIME_BASES = {"stated", "relative", "implicit"}


@pytest.mark.case("GEN-EVIDENCE-IS-IN-TEXT")
def test_every_claim_evidence_is_an_exact_substring_of_its_episode_text() -> None:
    w = default_world()
    assert w.episodes, "the world has episodes"
    for ep in w.episodes:
        claims = w.claims[ep["id"]]
        assert claims, f"{ep['id']} has no hand-checked claim"
        for c in claims:
            assert c["evidence"] in ep["text"], f"{ep['id']}: evidence is not in the text"


@pytest.mark.case("GEN-EVIDENCE-IS-IN-TEXT")
def test_claims_and_episodes_have_the_seed_shape_and_ids() -> None:
    w = default_world()
    ids = [e["id"] for e in w.episodes]
    assert ids == [f"G{i:04d}" for i in range(1, len(ids) + 1)], "ids G0001.. in file order"
    assert set(w.claims) == set(ids)
    for ep in w.episodes:
        assert set(ep) == {"id", "occurred_at", "source_name", "source_type", "text"}
        for c in w.claims[ep["id"]]:
            assert c["extraction_confidence"] == 1.0, "trust alone must drive the decision"
            assert c["time_basis"] in TIME_BASES
            assert {"subject", "predicate", "object", "context", "valid_from", "evidence"} <= set(c)
            assert isinstance(c["object"], str), "versions are quoted so 3.10 stays 3.10"


@pytest.mark.case("GEN-EVIDENCE-IS-IN-TEXT")
def test_relative_time_only_appears_on_the_day_it_is_true() -> None:
    w = default_world()
    n_relative = 0
    for ep in w.episodes:
        for c in w.claims[ep["id"]]:
            if c["time_basis"] == "relative":
                n_relative += 1
                assert "today" in ep["text"].lower()
            if c["time_basis"] in ("relative", "implicit"):
                assert d(c["valid_from"]) == d(ep["occurred_at"]), (
                    f"{ep['id']}: {c['time_basis']} time must be the episode's own day"
                )
        if re.search(r"\btoday\b", ep["text"].lower()):
            assert all(d(c["valid_from"]) == d(ep["occurred_at"]) for c in w.claims[ep["id"]]), (
                f"{ep['id']} says 'today' on a different day"
            )
    assert n_relative > 0, "the world should exercise relative time"
    bases = {c["time_basis"] for cs in w.claims.values() for c in cs}
    assert bases == TIME_BASES, "stated, relative and implicit are all rendered"


@pytest.mark.case("GEN-LABEL-RULES")
def test_episodes_are_in_replay_order_and_inside_the_window() -> None:
    w = default_world()
    days = [d(e["occurred_at"]) for e in w.episodes]
    assert days == sorted(days), "episodes are listed by occurred_at, so replay order is file order"
    assert days[0] >= START and (days[-1] - START).days <= 180 + 7


@pytest.mark.case("GEN-SOURCE-TYPES-IN-REGISTRY")
def test_every_source_type_is_a_key_of_the_registry_trust_table() -> None:
    w = default_world()
    trust = load_registry().trust
    used = {e["source_type"] for e in w.episodes}
    assert used <= set(trust), f"unknown source types: {sorted(used - set(trust))}"
    assert len(used) >= 3, "several source types are used, or the trust gap is untestable"


@pytest.mark.case("GEN-NAMES-NO-ENVIRONMENT-WORDS")
def test_service_names_contain_no_environment_word_and_are_twenty_distinct_names() -> None:
    w = default_world()
    names = {k.split("/")[0] for k in w.truth}
    names |= {c["subject"] for cs in w.claims.values() for c in cs}
    assert len(names) == 20, "20 services were asked for"
    for name in names:
        words = re.split(r"[^a-z0-9]+", name.lower())
        bad = [w_ for w_ in words if w_ in ENV_WORDS]  # whole words: "products" is fine
        assert not bad, f"service name {name!r} contains environment word(s) {bad}"


def _expected_count(kind: str) -> int:
    w = default_world()
    if kind == "same_day_contradiction":
        return sum(w.labels[i]["rules"] == ["R10"] for i in w.ids(kind))  # one plant = one DISPUTE
    return len(w.ids(kind))


def _changes() -> int:
    w = default_world()
    return sum(w.labels[i]["rules"] == ["R11"] for i in w.ids("base"))


@pytest.mark.case("GEN-PLANT-RATES")
def test_the_world_has_enough_changes_for_the_rates_to_mean_something() -> None:
    assert _changes() >= 40, "fewer than 40 changes in 20 services x 180 days: no rate is testable"


@pytest.mark.case("GEN-PLANT-RATES")
@pytest.mark.parametrize(
    "kind,p",
    [
        ("corroboration", 0.30),
        ("stale_low_trust", 0.15),
        ("late_correction", 0.10),
        ("same_day_contradiction", 0.05),
        ("refinement", 0.10),
    ],
)
def test_planted_extras_are_within_three_standard_deviations_of_the_spec_fraction(
    kind: str, p: float
) -> None:
    # Tolerance: 3 binomial sigmas of the share over N changes (+1/N for rounding). A generator
    # that plants each extra independently stays inside this with 99.7% odds; an exact-count one
    # is far inside. Anything wider would let a wrong fraction (say 10% for 15%) pass.
    n = _changes()
    tol = 3 * (p * (1 - p) / n) ** 0.5 + 1 / n
    share = _expected_count(kind) / n
    assert abs(share - p) <= tol, f"{kind}: {share:.3f} of {n} changes, spec {p} +- {tol:.3f}"


@pytest.mark.case("GEN-PLANT-RATES")
def test_staging_values_exist_for_some_services_but_not_all() -> None:
    w = default_world()
    staging_services = {w.key_of(i).split("/")[0] for i in w.ids("staging")}
    all_services = {k.split("/")[0] for k in w.truth}
    assert staging_services, "no staging claims were planted"
    assert staging_services < all_services, "staging values only for some services"


def _stale_plants(w: Any) -> list[str]:
    return list(w.ids("stale_low_trust"))


@pytest.mark.case("GEN-STALE-PLANT-TRUST-GAP")
def test_every_stale_plant_is_weaker_than_the_fact_it_contradicts_by_at_least_reject_gap() -> None:
    from app.config import THRESHOLDS

    w = default_world()
    trust = load_registry().trust
    plants = _stale_plants(w)
    assert plants, "no stale_low_trust plants in the default world"
    for pid in plants:
        key = w.key_of(pid)
        # The existing fact is the latest base claim for the key before the plant.
        existing = max(
            (i for i in w.ids("base") if w.key_of(i) == key and w.order(i) < w.order(pid)),
            key=w.order,
            default=None,
        )
        assert existing is not None, f"{pid}: no earlier base fact for {key}"
        gap = trust[w.by_id[existing]["source_type"]] - trust[w.by_id[pid]["source_type"]]
        assert gap >= THRESHOLDS.REJECT_GAP - THRESHOLDS.GAP_EPS, (
            f"{pid}: trust gap {gap:.2f} < REJECT_GAP {THRESHOLDS.REJECT_GAP}; R6 would not fire"
        )


@pytest.mark.case("GEN-STALE-PLANT-TRUST-GAP")
def test_a_stale_plant_repeats_an_older_value_after_the_change() -> None:
    w = default_world()
    for pid in _stale_plants(w):
        key = w.key_of(pid)
        base = sorted((i for i in w.ids("base") if w.key_of(i) == key), key=w.order)
        before = [i for i in base if w.order(i) < w.order(pid)]
        current = w.claim_of(before[-1])["object"]
        older = {w.claim_of(i)["object"] for i in before[:-1]}
        assert w.claim_of(pid)["object"] in older - {current}, (
            f"{pid}: a stale claim must restate an older value, not the current one"
        )
