"""Task 4.4: planted dependency episodes and the dependency questions built from them."""

import re
from datetime import date, timedelta
from typing import Any

import evalpath  # noqa: F401
import pytest
import yaml
from evalpath import EVAL_DIR
from gen_helpers import START, World, d, default_world, world

SEEDS = [1337, 7, 42]
WINDOW_END = START + timedelta(days=180)
PY = "runs_python"


def _deps(w: World) -> list[str]:
    ids = w.ids("dependency")
    assert ids, "no dependency episodes planted"  # never let a loop pass over nothing
    return ids


def _py_key(svc: str) -> str:
    return f"{svc}/{PY}/prod"


def _truth_value_at(w: World, key: str, day: date) -> str | None:
    for r in w.truth[key]:
        if d(r["valid_from"]) <= day and (r["valid_to"] is None or day < d(r["valid_to"])):
            return str(r["value"])
    return None


def _py_bases(w: World, svc: str) -> list[str]:
    return sorted((i for i in w.ids("base") if w.key_of(i) == _py_key(svc)), key=w.order)


def _later_python_change(w: World, svc: str, day: date) -> bool:
    return any(d(r["valid_from"]) > day for r in w.truth[_py_key(svc)])


def _questions(w: World, category: str) -> list[dict[str, Any]]:
    return [q for q in w.questions if q["category"] == category]


@pytest.mark.case("GEN-DEPENDENCY-EPISODES")
@pytest.mark.parametrize("seed", SEEDS)
def test_dependency_episodes_are_labelled_new_r0_and_state_the_seed_text_shape(seed: int) -> None:
    w = world(seed)
    deps = _deps(w)
    assert deps, "no dependency episodes planted"
    for i in deps:
        lab = w.labels[i]
        assert lab == {"planted": "dependency", "types": ["NEW"], "rules": ["R0"]}, i
        c = w.claim_of(i)
        assert c["predicate"] == "verified_compatible" and c["context"] == "prod", i
        assert c["extraction_confidence"] == 1.0
        py = w.claims[i][0]["depends_on"][0]["value"]
        want = f"{c['object']} verified on {c['subject']} prod; relies on Python {py}."
        assert w.by_id[i]["text"] == want, f"{i}: episode text template"


@pytest.mark.case("GEN-DEPENDENCY-EPISODES")
@pytest.mark.parametrize("seed", SEEDS)
def test_a_dependency_claim_carries_one_depends_on_with_the_python_value_current_that_day(
    seed: int,
) -> None:
    w = world(seed)
    for i in _deps(w):
        c = w.claim_of(i)
        assert len(w.claims[i]) == 1, f"{i}: one claim per dependency episode"
        assert c["evidence"] in w.by_id[i]["text"]
        assert set(c["depends_on"][0]) == {"entity", "predicate", "value"}
        assert len(c["depends_on"]) == 1
        dep = c["depends_on"][0]
        day = d(w.by_id[i]["occurred_at"])
        assert dep["entity"] == c["subject"] and dep["predicate"] == PY
        assert isinstance(dep["value"], str)
        assert dep["value"] == _truth_value_at(w, _py_key(c["subject"]), day), (
            f"{i}: depends_on must name the Python value current on the verification day"
        )


@pytest.mark.case("GEN-DEPENDENCY-EPISODES")
def test_library_names_are_slugs_drawn_from_a_list_with_several_entries() -> None:
    w = default_world()
    libs = {w.claim_of(i)["object"] for i in _deps(w)}
    assert all(re.fullmatch(r"[a-z][a-z0-9-]*", x) for x in libs), sorted(libs)
    assert len(libs) >= 3, "the library is drawn from a fixed list, not one constant"


@pytest.mark.case("GEN-DEPENDENCY-EPISODES")
@pytest.mark.parametrize("seed", SEEDS)
def test_dependency_is_placed_14_to_18_days_after_a_non_refined_python_change_with_room(
    seed: int,
) -> None:
    w = world(seed)
    for i in _deps(w):
        svc, day = w.claim_of(i)["subject"], d(w.by_id[i]["occurred_at"])
        bases = [b for b in _py_bases(w, svc) if d(w.by_id[b]["occurred_at"]) < day]
        assert bases, f"{i}: no python change before the verification"
        base = bases[-1]
        base_day = d(w.by_id[base]["occurred_at"])
        assert 14 <= (day - base_day).days <= 18, f"{i}: {(day - base_day).days} days after"
        refined = [
            r
            for r in w.ids("refinement")
            if w.key_of(r) == _py_key(svc)
            and 0 < (d(w.by_id[r]["occurred_at"]) - base_day).days <= 8
        ]
        assert not refined, f"{i}: the python change was refined, so the base is not a single fact"
        later = [d(w.by_id[b]["occurred_at"]) for b in _py_bases(w, svc)
                 if d(w.by_id[b]["occurred_at"]) > base_day]  # fmt: skip
        room_end = min(later) if later else WINDOW_END
        assert (room_end - base_day).days >= 20, f"{i}: less than 20 days of room after the change"


@pytest.mark.case("GEN-DEPENDENCY-EPISODES")
def test_about_sixty_percent_of_services_get_at_most_one_dependency_each() -> None:
    w = default_world()
    subjects = [w.claim_of(i)["subject"] for i in _deps(w)]
    assert len(subjects) == len(set(subjects)), "one dependency episode per service"
    share = len(subjects) / 20
    assert 0.40 <= share <= 0.75, f"{share:.0%} of services; the spec says about 60%"


@pytest.mark.case("GEN-DEPENDENCY-EPISODES")
@pytest.mark.parametrize("seed", SEEDS)
def test_truth_has_one_open_interval_for_each_dependency_from_the_verification_day(
    seed: int,
) -> None:
    w = world(seed)
    keys = {k for k in w.truth if "/verified_compatible/" in k}
    assert keys == {w.key_of(i) for i in _deps(w)}, "a truth key per dependency, and no others"
    for i in _deps(w):
        c = w.claim_of(i)
        key = f"{c['subject']}/verified_compatible/prod"
        rows = w.truth[key]
        assert len(rows) == 1, f"{key}: one interval"
        assert str(rows[0]["value"]) == c["object"]
        assert d(rows[0]["valid_from"]) == d(w.by_id[i]["occurred_at"]) == d(c["valid_from"])
        assert rows[0]["valid_to"] is None


@pytest.mark.case("GEN-DEPENDENCY-EPISODES")
def test_the_dependency_plant_never_changes_with_the_question_count() -> None:
    a = world(1337, 20, 180, 40)
    b = world(1337, 20, 180, 12)
    assert [(i, a.claims[i]) for i in _deps(a)] == [(i, b.claims[i]) for i in _deps(b)]


# ---- GEN-DEPENDENCY-CAVEAT-EXPECTATION / GEN-DEPENDENCY-QUESTIONS ----------------------------


def _dep_current(w: World) -> list[dict[str, Any]]:
    return [q for q in _questions(w, "dependency") if q["type"] == "current"]


def _dep_of(w: World, q: dict[str, Any]) -> str:
    svc = q["key"].split("/")[0]
    return next(i for i in _deps(w) if w.claim_of(i)["subject"] == svc)


@pytest.mark.case("GEN-DEPENDENCY-CAVEAT-EXPECTATION")
@pytest.mark.parametrize("seed", SEEDS)
def test_a_current_dependency_question_expects_needs_review_exactly_when_python_changes_later(
    seed: int,
) -> None:
    w = world(seed)
    asked = _dep_current(w)
    assert asked, "no current dependency questions"
    for q in asked:
        day = d(w.by_id[_dep_of(w, q)]["occurred_at"])
        later = _later_python_change(w, q["key"].split("/")[0], day)
        assert ("expected_caveat" in q) == later, (
            f"{q['id']}: needs_review iff the python key changes after the verification day"
        )
        if later:
            assert q["expected_caveat"] == "needs_review"


@pytest.mark.case("GEN-DEPENDENCY-CAVEAT-EXPECTATION")
def test_the_default_world_asks_both_a_flagged_and_an_unflagged_dependency() -> None:
    w = default_world()
    flags = {"expected_caveat" in q for q in _dep_current(w)}
    assert flags == {True, False}, "both outcomes must be exercised, or the rule is untested"


# ---- EVAL-DEP-PHRASING-SCORABLE / EVAL-DEP-SAME-FOR-BOTH (task 7.2) ----------------------------


@pytest.mark.case("EVAL-DEP-PHRASING-SCORABLE")
@pytest.mark.parametrize("seed", SEEDS)
def test_a_dependency_question_asks_for_the_library_not_a_yes_or_no(seed: int) -> None:
    qs = _questions(world(seed), "dependency")
    assert qs, "no dependency questions"
    for q in qs:
        text = q["question"].lower()
        assert text.startswith(("which ", "what ")), f"{q['id']}: must ask for a name"
        assert "library" in text, f"{q['id']}: say what kind of name is wanted"


@pytest.mark.case("EVAL-DEP-PHRASING-SCORABLE")
@pytest.mark.parametrize("seed", SEEDS)
def test_the_scorer_marks_the_library_correct_and_a_yes_or_no_wrong(seed: int) -> None:
    from scoring import Outcome, load_truth, score

    w = world(seed)
    truth = load_truth(w.dir / "truth.yaml")
    qs = _questions(w, "dependency")
    assert qs, "no dependency questions"
    for q in qs:
        caveats = ["may be outdated"] if q.get("expected_caveat") else []
        got = score(q, Outcome(value=q["expected_value"], caveats=caveats), truth)
        assert got.passed, f"{q['id']}: {q['question']} -> {q['expected_value']} scored wrong"
        if q["expected_value"] is not None:
            assert not score(q, Outcome(value="yes"), truth).passed


@pytest.mark.case("EVAL-DEP-SAME-FOR-BOTH")
def test_both_systems_get_the_same_dependency_question_and_the_same_scorer() -> None:
    from eval_helpers import answering, eval_config
    from harness import TrackingClient, run_eval
    from scoring import load_truth

    from fakes import FakeJsonClient

    w = default_world()
    qs = _questions(w, "dependency")
    assert qs, "no dependency questions"
    seen: dict[str, list[str]] = {"mm": [], "base": []}
    systems = {"mm": answering(None), "base": answering(None)}
    for name, runner in systems.items():
        inner = runner.fn

        async def fn(q: dict[str, Any], n: int, name: str = name, inner: Any = inner) -> Any:
            seen[name].append(q["question"])
            return await inner(q, n)

        runner.fn = fn
    run_eval(
        eval_config(), qs, systems, TrackingClient(FakeJsonClient(None)),
        truth=load_truth(w.dir / "truth.yaml"),
    )  # fmt: skip
    assert seen["mm"] == seen["base"] == [q["question"] for q in qs]


@pytest.mark.case("GEN-DEPENDENCY-CAVEAT-EXPECTATION")
def test_only_current_dependency_questions_carry_a_caveat_expectation() -> None:
    w = default_world()
    assert any("expected_caveat" in q for q in w.questions), "no caveat expectations at all"
    for q in w.questions:
        if "expected_caveat" in q:
            assert q["category"] == "dependency" and q["type"] == "current", q["id"]


@pytest.mark.case("GEN-DEPENDENCY-QUESTIONS")
@pytest.mark.parametrize("seed", SEEDS)
def test_a_current_dependency_question_asks_if_the_library_is_still_verified(seed: int) -> None:
    w = world(seed)
    assert _dep_current(w), "no current dependency questions"
    for q in _dep_current(w):
        c = w.claim_of(_dep_of(w, q))
        svc = q["key"].split("/")[0]
        assert q["key"] == f"{svc}/verified_compatible/prod"
        assert q["expected_value"] == c["object"]
        assert q["question"] == f"Which library is currently verified on {svc} prod?"
        assert c["object"] not in q["question"], "the answer must not be in the question"
        assert "as_of" not in q


@pytest.mark.case("GEN-DEPENDENCY-QUESTIONS")
@pytest.mark.parametrize("seed", SEEDS)
def test_an_as_of_dependency_question_is_null_before_and_the_library_after_verification(
    seed: int,
) -> None:
    w = world(seed)
    asked = [q for q in _questions(w, "dependency") if q["type"] == "as_of"]
    _deps(w)
    assert asked, "no as-of dependency questions"
    for q in asked:
        day = d(w.by_id[_dep_of(w, q)]["occurred_at"])
        at = d(q["as_of"])
        assert abs((at - day).days) > 1, f"{q['id']}: as_of within 1 day of the verification day"
        assert q["key"].endswith("/verified_compatible/prod")
        assert q["key"].split("/")[0] in q["question"]
        if at < day:
            assert q["expected_value"] is None, f"{q['id']}: nothing verified yet"
        else:
            assert q["expected_value"] == w.claim_of(_dep_of(w, q))["object"]
        assert "expected_caveat" not in q


@pytest.mark.case("GEN-DEPENDENCY-QUESTIONS")
def test_the_default_world_has_current_and_both_kinds_of_as_of_dependency_questions() -> None:
    w = default_world()
    qs = _questions(w, "dependency")
    kinds = {q["type"] for q in qs}
    assert kinds == {"current", "as_of"}
    before = [q for q in qs if q["type"] == "as_of" and q["expected_value"] is None]
    after = [q for q in qs if q["type"] == "as_of" and q["expected_value"] is not None]
    assert before and after, "as-of questions both before and after the verification day"


@pytest.mark.case("GEN-DEPENDENCY-QUESTIONS")
def test_question_templates_file_has_sections_for_the_new_categories() -> None:
    tpl = yaml.safe_load((EVAL_DIR / "templates" / "questions.yaml").read_text())
    for cat in ("current", "as-of", "context", "conflict", "backfill", "dependency"):
        assert cat in tpl and tpl[cat], f"questions.yaml has no templates for {cat}"
