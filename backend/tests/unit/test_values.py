import pytest

from app.models import Relation
from app.write.values import normalise, relation, rule_relation
from factories import predicate
from fakes import FakeJudge


@pytest.mark.case("VAL-VERSION-NORMALISE")
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Python 3.12.4", "3.12.4"), ("v3.12", "3.12"), ("3.12", "3.12")],
)
def test_version_normalise_strips_words_and_leading_v(raw: str, expected: str):
    assert normalise(raw, "version") == expected, "version keeps only the dotted number"


@pytest.mark.case("VAL-VERSION-REFINES")
async def test_longer_version_refines_without_calling_judge():
    judge = FakeJudge()
    rel, verdict = await relation("3.12.4", "3.12", predicate(), judge)
    assert rel == Relation.refines, "new parts start with all old parts -> refines"
    assert verdict is None, "no verdict when rules decide"
    assert judge.calls == 0, "versions never need the LLM"


@pytest.mark.case("VAL-VERSION-REFINES")
def test_rule_relation_version_refines_is_pure():
    assert rule_relation("3.12", "3.12.4", "version") == Relation.refines


@pytest.mark.case("VAL-VERSION-GENERALIZES")
async def test_shorter_version_generalizes_without_calling_judge():
    judge = FakeJudge()
    rel, verdict = await relation("3.12", "3.12.4", predicate(), judge)
    assert rel == Relation.generalizes, "old parts start with all new parts -> generalizes"
    assert verdict is None
    assert judge.calls == 0, "versions never need the LLM"


@pytest.mark.case("VAL-VERSION-GENERALIZES")
def test_rule_relation_version_generalizes_is_pure():
    assert rule_relation("3.12.4", "3.12", "version") == Relation.generalizes


@pytest.mark.case("VAL-NUMBER-DIFFERENT")
async def test_unequal_numbers_are_different_without_calling_judge():
    judge = FakeJudge()
    rel, verdict = await relation("16", "15", predicate(value_type="number"), judge)
    assert rel == Relation.different, "unequal numbers are different"
    assert verdict is None
    assert judge.calls == 0, "numbers never need the LLM"


@pytest.mark.case("VAL-STRING-NEEDS-JUDGE")
async def test_unequal_strings_call_the_judge_exactly_once():
    verdict_in = {"relation": "same", "confidence": 0.92, "reason": "PG16 is shorthand"}
    judge = FakeJudge(verdict_in)
    rel, verdict = await relation("PG16", "Postgres 16", predicate(value_type="string"), judge)
    assert judge.calls == 1, "string values the rules can't tell apart go to the judge once"
    assert rel == Relation.same
    assert verdict == verdict_in, "raw verdict is returned so it can be stored on the Decision"


@pytest.mark.case("VAL-STRING-NEEDS-JUDGE")
def test_rule_relation_returns_none_for_unequal_strings():
    assert rule_relation("postgres 16", "pg16", "string") is None, "None means 'ask the judge'"


@pytest.mark.case("VAL-JUDGE-EXCEPTION-UNCLEAR")
async def test_judge_exception_becomes_unclear():
    judge = FakeJudge(exc=TimeoutError("slow"))
    rel, verdict = await relation("PG16", "Postgres 16", predicate(value_type="string"), judge)
    assert (rel, verdict) == (Relation.unclear, None), "a failure must never overwrite a fact"
    assert judge.calls == 1


@pytest.mark.case("VAL-NUMBER-NORMALISE")
def test_number_normalise_drops_trailing_zero():
    assert normalise("15.0", "number") == normalise("15", "number") == "15"


@pytest.mark.case("VAL-BOOL-NORMALISE")
def test_bool_normalise_maps_yes_no_true_false():
    got = [normalise(v, "bool") for v in ("yes", "No", "TRUE", "false")]
    assert got == ["true", "false", "true", "false"]


@pytest.mark.case("VAL-NUMBER-NONFINITE")
@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "1e400"])
def test_non_finite_numbers_do_not_crash_normalise(raw: str):
    assert normalise(raw, "number") == raw, "kept as text, not turned into a number"
