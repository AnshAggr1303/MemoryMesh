"""Task 4.4: labels come from what was planted and the rule table, never from the engine."""

import ast
import re
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401
import pytest
from gen_helpers import KINDS, default_world

EXPECTED = {
    "corroboration": (["DUPLICATE"], ["R3"]),
    "stale_low_trust": (["REJECT"], ["R6"]),
    "late_correction": (["BACKFILL"], ["R12"]),
    "refinement": (["REFINE"], ["R8"]),
    "staging": (["COEXIST"], ["R1"]),
    "dependency": (["NEW"], ["R0"]),
}
BASE = [(["NEW"], ["R0"]), (["SUPERSEDE"], ["R11"])]
DISPUTE = (["DISPUTE"], ["R10"])
RESOLVED = (["DUPLICATE", "RESOLVE"], ["R3", "R13"])


def _pair(label: dict[str, Any]) -> tuple[list[str], list[str]]:
    return label["types"], label["rules"]


@pytest.mark.case("GEN-LABELS-FROM-PLANT")
def test_a_planted_low_trust_stale_claim_is_labelled_reject_r6() -> None:
    w = default_world()
    stale = w.ids("stale_low_trust")
    assert stale, "no stale plants to label"
    for i in stale:
        assert _pair(w.labels[i]) == (["REJECT"], ["R6"]), f"{i}: stale plant must be REJECT/R6"


@pytest.mark.case("GEN-LABELS-FROM-PLANT")
def test_the_generator_never_imports_the_engine() -> None:
    import generate  # type: ignore[import-not-found]

    tree = ast.parse(Path(generate.__file__).read_text())
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            imported.append(mod)
            imported += [f"{mod}.{a.name}" for a in node.names]
    bad = [m for m in imported if m.startswith("app.write.engine") or m.endswith(".engine")]
    assert not bad, f"labels must come from the plant, not the engine: {bad}"


@pytest.mark.case("GEN-LABEL-RULES")
def test_every_episode_has_a_label_with_a_known_planted_kind() -> None:
    w = default_world()
    assert set(w.labels) == set(w.by_id), "one label per episode"
    for i, lab in w.labels.items():
        assert set(lab) == {"planted", "types", "rules"}, i
        assert lab["planted"] in KINDS, f"{i}: unknown kind {lab['planted']}"
        assert len(lab["types"]) == len(lab["rules"]) >= 1
    assert {lab["planted"] for lab in w.labels.values()} == set(KINDS), "all eight kinds planted"


@pytest.mark.case("GEN-LABEL-RULES")
@pytest.mark.parametrize("kind", sorted(EXPECTED))
def test_each_planted_kind_gets_its_types_and_rules(kind: str) -> None:
    w = default_world()
    ids = w.ids(kind)
    assert ids, f"no {kind} plants"
    want = EXPECTED[kind]
    for i in ids:
        assert _pair(w.labels[i]) == want, f"{i} ({kind}): expected {want}"


def _rejected_values(w: Any, key: str, before: Any) -> set[str]:
    """Values the engine holds as rejected facts on the key before `before`: a stale plant
    (REJECT R6) or the losing side of a same-day dispute (R13: the loser becomes rejected)."""
    stale = {
        w.claim_of(i)["object"]
        for i in w.ids("stale_low_trust")
        if w.key_of(i) == key and w.order(i) < before
    }
    losers = {
        w.claim_of(i)["object"]
        for i in w.ids("same_day_contradiction")
        if w.labels[i]["rules"] == ["R10"] and w.key_of(i) == key and w.order(i) < before
    }
    return stale | losers


@pytest.mark.case("GEN-LABEL-RULES")
def test_base_episodes_are_new_for_the_first_fact_of_a_key_and_supersede_for_a_change() -> None:
    w = default_world()
    seen: set[str] = set()
    for i in w.ids("base"):  # labels are in episode order
        if _pair(w.labels[i]) == (["REVIVE"], ["R5"]):
            continue  # a revival is checked by GEN-LABEL-REVIVAL
        want = BASE[1] if w.key_of(i) in seen else BASE[0]
        assert _pair(w.labels[i]) == want, f"{i}: first fact of a key is NEW R0, a change R11"
        seen.add(w.key_of(i))


@pytest.mark.case("GEN-LABEL-REVIVAL")
def test_a_change_back_to_a_rejected_value_is_labelled_revive_and_only_then() -> None:
    w = default_world()
    revivals = [i for i in w.ids("base") if _pair(w.labels[i]) == (["REVIVE"], ["R5"])]
    assert revivals, "the default world should contain a revival to label"
    for i in w.ids("base"):
        rejected = _rejected_values(w, w.key_of(i), w.order(i))
        back_to_rejected = w.claim_of(i)["object"] in rejected
        is_first = not [
            b for b in w.ids("base") if w.key_of(b) == w.key_of(i) and w.order(b) < w.order(i)
        ]
        labelled = _pair(w.labels[i]) == (["REVIVE"], ["R5"])
        assert labelled == (back_to_rejected and not is_first), (
            f"{i}: revive label must match 'goes back to a rejected value'"
        )


@pytest.mark.case("GEN-SAME-DAY-STAYS-DISPUTED")
def test_the_two_sides_of_a_same_day_dispute_are_within_resolve_gap_until_the_corroboration() -> (
    None
):
    from app.config import THRESHOLDS
    from app.registry import load_registry

    w = default_world()
    trust = load_registry().trust
    disputes = [i for i in w.ids("same_day_contradiction") if w.labels[i]["rules"] == ["R10"]]
    assert disputes
    for dis in disputes:
        key = w.key_of(dis)
        winner_src = max(
            (b for b in w.ids("base") if w.key_of(b) == key and w.order(b) < w.order(dis)),
            key=w.order,
        )
        t_win, t_lose = (
            trust[w.by_id[winner_src]["source_type"]],
            trust[w.by_id[dis]["source_type"]],
        )
        assert abs(t_win - t_lose) < THRESHOLDS.RESOLVE_GAP, (
            f"{dis}: R13 would settle the dispute at once (gap {abs(t_win - t_lose):.2f})"
        )
        corroborator = next(
            r for r in w.ids("same_day_contradiction")
            if w.labels[r]["rules"] == ["R3", "R13"]
            and w.key_of(r) == key
            and w.order(r) > w.order(dis)
        )  # fmt: skip
        t_cor = trust[w.by_id[corroborator]["source_type"]]
        boosted = 1 - (1 - t_win) * (1 - t_cor)
        assert boosted - t_lose >= THRESHOLDS.RESOLVE_GAP - THRESHOLDS.GAP_EPS, (
            f"{dis}: the corroboration does not lift the winner {THRESHOLDS.RESOLVE_GAP} above"
        )


@pytest.mark.case("GEN-LABEL-RULES")
def test_same_day_contradiction_is_a_dispute_then_a_duplicate_with_resolve() -> None:
    w = default_world()
    ids = w.ids("same_day_contradiction")
    pairs = [_pair(w.labels[i]) for i in ids]
    assert set(map(str, pairs)) == {str(DISPUTE), str(RESOLVED)}, pairs
    disputes = [i for i in ids if _pair(w.labels[i]) == DISPUTE]
    resolved = [i for i in ids if _pair(w.labels[i]) == RESOLVED]
    assert len(disputes) == len(resolved), "every dispute is resolved by one later episode"
    for dis in disputes:
        assert any(w.key_of(r) == w.key_of(dis) and w.order(r) > w.order(dis) for r in resolved), (
            f"{dis}: no later DUPLICATE+RESOLVE episode for the same key"
        )


@pytest.mark.case("GEN-LABEL-RULES")
def test_a_corroboration_comes_from_a_different_source_and_repeats_the_current_value() -> None:
    w = default_world()
    for i in w.ids("corroboration"):
        before = [
            b for b in w.ids("base") if w.key_of(b) == w.key_of(i) and w.order(b) < w.order(i)
        ]
        current = max(before, key=w.order)
        assert w.claim_of(i)["object"] == w.claim_of(current)["object"]
        assert w.by_id[i]["source_name"] != w.by_id[current]["source_name"], "independent source"


@pytest.mark.case("GEN-LABEL-RULES")
def test_a_late_correction_arrives_after_the_interval_it_describes() -> None:
    w = default_world()
    for i in w.ids("late_correction"):
        valid_from = w.claim_of(i)["valid_from"]
        assert str(valid_from)[:10] < str(w.by_id[i]["occurred_at"])[:10], (
            f"{i}: BACKFILL needs a claim about an earlier interval"
        )


@pytest.mark.case("GEN-LABEL-RULES")
def test_a_refinement_adds_a_patch_level_to_the_current_value() -> None:
    w = default_world()
    for i in w.ids("refinement"):
        key = w.key_of(i)
        before = [b for b in w.ids("base") if w.key_of(b) == key and w.order(b) < w.order(i)]
        current = w.claim_of(max(before, key=w.order))["object"]
        assert re.fullmatch(re.escape(current) + r"\.\d+", w.claim_of(i)["object"]), (
            f"{i}: {w.claim_of(i)['object']} does not refine {current}"
        )


@pytest.mark.case("GEN-LABEL-RULES")
def test_a_staging_plant_is_a_staging_claim_for_a_key_that_already_has_a_prod_fact() -> None:
    w = default_world()
    for i in w.ids("staging"):
        c = w.claim_of(i)
        assert c["context"] == "staging"
        prod = [
            b for b in w.ids("base")
            if w.key_of(b) == f"{c['subject']}/{c['predicate']}/prod" and w.order(b) <= w.order(i)
        ]  # fmt: skip
        assert prod, f"{i}: COEXIST needs an existing prod fact for the same key"


@pytest.mark.case("GEN-LABEL-RULES")
def test_a_base_change_never_moves_to_a_refinement_of_the_previous_value() -> None:
    w = default_world()
    by_key: dict[str, list[str]] = {}
    for i in w.ids("base"):
        by_key.setdefault(w.key_of(i), []).append(w.claim_of(i)["object"])
    assert by_key
    for key, values in by_key.items():
        for old, new in zip(values, values[1:], strict=False):
            assert not new.startswith(old + ".") and not old.startswith(new + "."), (
                f"{key}: {old} -> {new} is a refinement, not a change"
            )
