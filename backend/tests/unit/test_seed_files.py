"""Seed files (task 1.4): the 11 seed episodes, recorded claims and expected golden results."""

import pytest

from app.models import DecisionType
from app.registry import load_registry
from factories import utc
from fakes import FakeExtractor
from seed_files import load_claims, load_expected, load_timeline

REPLAY_ORDER = ["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E9", "E10", "E11", "E8"]
JAN5, JAN20, FEB15, FEB20 = utc(2026, 1, 5), utc(2026, 1, 20), utc(2026, 2, 15), utc(2026, 2, 20)
MAR2, MAR5, MAR10, MAR20 = utc(2026, 3, 2), utc(2026, 3, 5), utc(2026, 3, 10), utc(2026, 3, 20)

# Spec 3.1 decisions: episode -> (decision types, rule ids)
EXPECTED_DECISIONS = {
    "E1": (["NEW"], ["R0"]),
    "E2": (["NEW"], ["R0"]),
    "E3": (["SUPERSEDE"], ["R11"]),
    "E4": (["DUPLICATE"], ["R3"]),
    "E5": (["COEXIST"], ["R1"]),
    "E6": (["REJECT"], ["R6"]),
    "E7": (["REFINE"], ["R8"]),
    "E9": (["NEW"], ["R0"]),
    "E10": (["DISPUTE"], ["R10"]),
    "E11": (["DUPLICATE", "RESOLVE"], ["R3", "R13"]),
    "E8": (["BACKFILL"], ["R12"]),
}

# Spec 3.1 final-facts table: (key, context, value, valid_from, valid_to, status, confidence)
PA = "payments-api/"
EXPECTED_FACTS = [
    (PA + "runs_python", "prod", "3.10", JAN5, FEB15, "historical", 0.90),
    (PA + "runs_python", "prod", "3.11", FEB15, FEB20, "historical", 0.80),
    (PA + "runs_python", "prod", "3.10", FEB20, MAR2, "historical", 0.90),  # split copy
    (PA + "runs_python", "prod", "3.12", MAR2, None, "refined", 0.995),
    (PA + "runs_python", "prod", "3.12.4", MAR2, None, "current", 0.9995),
    (PA + "runs_python", "prod", "3.10", MAR10, None, "rejected", 0.50),  # intern
    (PA + "runs_python", "staging", "3.13", MAR5, None, "current", 0.95),
    (PA + "verified_compatible", "prod", "foo", JAN20, None, "current", 0.40),
    (PA + "runs_postgres", "prod", "15", MAR20, None, "rejected", 0.85),
    (PA + "runs_postgres", "prod", "16", MAR20, None, "current", 0.995),
]


def ref(value: str, valid_from: object) -> dict[str, object]:
    return {"value": value, "valid_from": valid_from}


ORIG_310, SPLIT_310, INTERN_310 = ref("3.10", JAN5), ref("3.10", FEB20), ref("3.10", MAR10)
V311, V312, V3124 = ref("3.11", FEB15), ref("3.12", MAR2), ref("3.12.4", MAR2)


def _fact_row(f: dict) -> tuple:
    return (
        f["key"], f["context"], str(f["value"]), f["valid_from"], f["valid_to"], f["status"],
        pytest.approx(f["confidence"], abs=0.005),
    )  # fmt: skip


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_timeline_has_11_episodes_in_replay_order() -> None:
    ids = [e.id for e in load_timeline()]
    assert ids == REPLAY_ORDER, "episodes must be in occurred_at order (E8 arrives last)"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_timeline_is_sorted_by_occurred_at() -> None:
    times = [e.occurred_at for e in load_timeline()]
    assert times == sorted(times), "replay order is occurred_at ascending"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_episode_trust_comes_from_registry_source_type() -> None:
    reg = load_registry()
    for e in load_timeline():
        assert e.trust == pytest.approx(reg.trust_for(e.source_type), abs=0.005), e.id


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_intern_episode_e6_has_trust_050() -> None:
    e6 = {e.id: e for e in load_timeline()}["E6"]
    assert (e6.source_type, e6.source_name) == ("intern_slack", "priya (intern)")
    assert e6.trust == pytest.approx(0.50, abs=0.005)


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_episodes_have_unique_nonempty_hashes_and_ingest_equals_occurred() -> None:
    eps = load_timeline()
    assert all(e.content_hash for e in eps), "content_hash must be non-empty"
    assert len({e.content_hash for e in eps}) == 11, "content_hash must be unique"
    assert all(e.ingested_at == e.occurred_at for e in eps)


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_every_episode_has_claims() -> None:
    claims = load_claims()
    assert set(claims) == set(REPLAY_ORDER)
    assert all(len(v) >= 1 for v in claims.values()), "each episode needs at least one claim"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_claim_evidence_is_a_substring_of_episode_text() -> None:
    claims = load_claims()
    for e in load_timeline():
        for c in claims[e.id]:
            assert c.evidence in e.text, f"{e.id}: evidence must be an exact span"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_claim_predicates_exist_in_registry() -> None:
    preds = load_registry().predicates
    for ep_id, cs in load_claims().items():
        for c in cs:
            assert c.predicate in preds, f"{ep_id}: unknown predicate {c.predicate}"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_golden_claims_record_extraction_confidence_1() -> None:
    for ep_id, cs in load_claims().items():
        for c in cs:
            assert c.extraction_confidence == 1.0, f"{ep_id}: golden records 1.0 (spec 2E)"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_e2_claim_depends_on_original_python_310() -> None:
    deps = [d for c in load_claims()["E2"] for d in c.depends_on]
    assert [(d.predicate, d.value) for d in deps] == [("runs_python", "3.10")]
    assert deps[0].entity == "payments-api"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_e8_claim_is_stated_311_prod_feb15_to_feb20() -> None:
    (c,) = load_claims()["E8"]
    assert (c.object, c.context, c.time_basis.value) == ("3.11", "prod", "stated")
    assert (c.valid_from, c.valid_to) == (FEB15, FEB20)


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_has_a_decision_entry_for_every_episode() -> None:
    assert set(load_expected()["decisions"]) == set(REPLAY_ORDER)


@pytest.mark.case("SEED-FILES-LOAD")
@pytest.mark.parametrize("ep_id", REPLAY_ORDER)
def test_seed_files_expected_decision_matches_spec_3_1(ep_id: str) -> None:
    got = load_expected()["decisions"][ep_id]
    types, rules = EXPECTED_DECISIONS[ep_id]
    assert [DecisionType(t).value for t in got["types"]] == types, f"{ep_id} decision types"
    assert got["rules"] == rules, f"{ep_id} rule ids"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_final_facts_match_spec_3_1_table() -> None:
    got = [_fact_row(f) for f in load_expected()["final_facts"]]
    assert len(got) == 10, "spec 3.1 lists exactly 10 final facts"
    for row in EXPECTED_FACTS:
        assert row in got, f"missing or wrong final fact: {row}"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_foo_fact_needs_review_at_040() -> None:
    (foo,) = [f for f in load_expected()["final_facts"] if str(f["value"]) == "foo"]
    assert foo["needs_review"] is True
    assert foo["confidence"] == pytest.approx(0.40, abs=0.005)


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_only_foo_needs_review() -> None:
    flagged = [f["value"] for f in load_expected()["final_facts"] if f.get("needs_review")]
    assert flagged == ["foo"]


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_supersedes_chain_orders_four_python_facts() -> None:
    chain = load_expected()["edges"]["supersedes_chain"]
    assert chain == [ORIG_310, V311, SPLIT_310, V3124], "3.10 <- 3.11 <- 3.10' <- 3.12.4"


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_single_refines_edge_3124_to_312() -> None:
    assert load_expected()["edges"]["refines"] == [{"from": V3124, "to": V312}]


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_intern_310_rejected_by_312() -> None:
    assert load_expected()["edges"]["rejected_by"] == [{"from": INTERN_310, "to": V312}]


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_split_copy_310_split_from_original() -> None:
    assert load_expected()["edges"]["split_from"] == [{"from": SPLIT_310, "to": ORIG_310}]


@pytest.mark.case("SEED-FILES-LOAD")
def test_seed_files_expected_foo_depends_on_original_310() -> None:
    foo = ref("foo", JAN20)
    assert load_expected()["edges"]["depends_on"] == [{"from": foo, "to": ORIG_310}]


@pytest.mark.case("SEED-FAKE-EXTRACTOR-REPLAYS")
async def test_seed_files_fake_extractor_e6_returns_intern_prod_310_claim() -> None:
    e6 = {e.id: e for e in load_timeline()}["E6"]
    claims = await FakeExtractor().extract_claims(e6, [])
    assert len(claims) == 1, "E6 yields exactly one claim"
    c = claims[0]
    assert (c.subject, c.predicate, c.object, c.context) == (
        "payments-api", "runs_python", "3.10", "prod",
    )  # fmt: skip
    assert c.time_basis.value == "implicit"
    assert c.valid_from == MAR10


@pytest.mark.case("SEED-FAKE-EXTRACTOR-REPLAYS")
async def test_seed_files_fake_extractor_unknown_episode_raises_keyerror() -> None:
    e6 = {e.id: e for e in load_timeline()}["E6"]
    with pytest.raises(KeyError):
        await FakeExtractor().extract_claims(e6.model_copy(update={"id": "E99"}), [])


@pytest.mark.case("SEED-FAKE-EXTRACTOR-REPLAYS")
async def test_seed_files_fake_extractor_returns_a_copy_not_the_recording() -> None:
    e6 = {e.id: e for e in load_timeline()}["E6"]
    fake = FakeExtractor()
    first = await fake.extract_claims(e6, [])
    first[0].object = "9.99"  # a deep copy: editing a claim must not change the recording
    first.clear()
    again = await fake.extract_claims(e6, [])
    assert len(again) == 1, "mutating the result must not leak"
    assert again[0].object == "3.10", "the recorded claim itself must be untouched"
