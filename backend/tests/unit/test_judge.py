"""Task 3.3: the value judge (spec 2D): confidence gate, cache and LLM prompt. No network."""

from typing import Any

import pytest

from app.models import Relation
from app.write.values import relation
from factories import predicate
from fakes import FakeJudge

STR = {"value_type": "string"}


# The spec 2D schema, written out here on purpose: the test must not import it from the code.
SPEC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "relation": {
            "type": "string",
            "enum": ["same", "refines", "generalizes", "different", "compatible"],
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string", "maxLength": 200},
    },
    "required": ["relation", "confidence", "reason"],
}


class FakeJsonClient:
    """Records what LLMJudge sends and returns a canned dict."""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((system, user, schema))
        return self.answer


@pytest.mark.case("VAL-JUDGE-LOW-CONF-UNCLEAR")
async def test_judge_saying_same_with_confidence_0_6_is_unclear() -> None:
    verdict = {"relation": "same", "confidence": 0.6, "reason": "not sure"}
    rel, raw = await relation("PG16", "Postgres 16", predicate(**STR), FakeJudge(verdict))
    assert rel == Relation.unclear, "confidence 0.6 < JUDGE_MIN_CONF 0.70 must become unclear (R7)"
    assert raw == verdict, "the raw verdict is still returned so the UI can show it"


@pytest.mark.case("VAL-JUDGE-CACHED")
async def test_same_triple_judged_twice_calls_the_inner_judge_once() -> None:
    from app.write.values import CachingJudge

    inner = FakeJudge()
    judge = CachingJudge(inner)
    p = predicate(**STR)
    first = await judge(p, "Postgres 16", "PG16")
    second = await judge(p, "Postgres 16", "PG16")
    assert inner.calls == 1, "the same (predicate, old, new) must not cost a second LLM call"
    assert first == second == inner.verdict, "a cache hit returns the inner raw verdict"


@pytest.mark.case("VAL-JUDGE-FAILURE-NOT-CACHED")
async def test_judge_that_raises_is_not_cached_and_is_asked_again() -> None:
    from app.write.values import CachingJudge

    inner = FakeJudge(exc=TimeoutError("slow"))
    judge = CachingJudge(inner)
    p = predicate(**STR)
    with pytest.raises(TimeoutError):
        await judge(p, "Postgres 16", "PG16")
    inner.exc = None
    verdict = await judge(p, "Postgres 16", "PG16")
    assert inner.calls == 2, "a failed call must not be cached: the next call asks again"
    assert verdict == inner.verdict


@pytest.mark.case("VAL-JUDGE-CACHE-KEY-DIRECTED")
async def test_reversed_old_and_new_are_different_cache_keys() -> None:
    from app.write.values import CachingJudge

    inner = FakeJudge()
    judge = CachingJudge(inner)
    p = predicate(**STR)
    await judge(p, "Postgres 16", "PG16")
    await judge(p, "PG16", "Postgres 16")
    assert inner.calls == 2, "refines/generalizes are directional: (old, new) != (new, old)"


@pytest.mark.case("VAL-JUDGE-CACHE-KEY-DIRECTED")
async def test_cache_key_uses_normalised_values() -> None:
    from app.write.values import CachingJudge

    inner = FakeJudge()
    judge = CachingJudge(inner)
    p = predicate(**STR)
    await judge(p, "Postgres 16", "pg16")
    await judge(p, "  POSTGRES   16", "PG16 ")
    assert inner.calls == 1, "'PG16 ' and 'pg16' normalise equal, so they share one cache entry"


@pytest.mark.case("VAL-JUDGE-CACHE-KEY-DIRECTED")
async def test_cache_key_includes_the_predicate_name() -> None:
    from app.write.values import CachingJudge

    inner = FakeJudge()
    judge = CachingJudge(inner)
    await judge(predicate("owner_team", **STR), "a", "b")
    await judge(predicate("deployed_region", **STR), "a", "b")
    assert inner.calls == 2, "the same values under another predicate are a different question"


@pytest.mark.case("VAL-JUDGE-LLM-PROMPT")
async def test_llm_judge_builds_the_spec_prompt_from_the_predicate() -> None:
    from app.llm.judge import LLMJudge

    client = FakeJsonClient({"relation": "same", "confidence": 0.9, "reason": "r"})
    p = predicate("owner_team", description="Team that owns the service", **STR)
    await LLMJudge(client)(p, "Platform", "Platform Team")
    system, user, _ = client.calls[0]
    assert "do not decide which one is true" in system, "system prompt must be the spec 2D one"
    assert "Answer with JSON only" in system
    assert "Property: owner_team — Team that owns the service (value type: string)" in user
    assert 'Existing value: "Platform"' in user, "old is the existing value"
    assert 'New value: "Platform Team"' in user, "new is the new value"
    for rel in ("same", "refines", "generalizes", "different", "compatible"):
        assert f"- {rel}:" in user, f"the relation {rel} must be offered to the model"
    assert "If you are not sure, give a low confidence" in user


@pytest.mark.case("VAL-JUDGE-LLM-PROMPT")
async def test_llm_judge_prompt_builders_match_what_the_client_receives() -> None:
    from app.llm.judge import LLMJudge
    from app.llm.prompts import VALUE_RELATION_SYSTEM, build_judge_user

    client = FakeJsonClient({"relation": "same", "confidence": 0.9, "reason": "r"})
    p = predicate("owner_team", **STR)
    await LLMJudge(client)(p, "a", "b")
    system, user, _ = client.calls[0]
    assert (system, user) == (VALUE_RELATION_SYSTEM, build_judge_user(p, "a", "b"))


@pytest.mark.case("VAL-JUDGE-LLM-PROMPT")
async def test_llm_judge_passes_the_spec_schema() -> None:
    from app.llm.judge import LLMJudge

    client = FakeJsonClient({"relation": "same", "confidence": 0.9, "reason": "r"})
    await LLMJudge(client)(predicate(**STR), "a", "b")
    assert client.calls[0][2] == SPEC_SCHEMA, "schema must match spec 2D exactly"


@pytest.mark.case("VAL-JUDGE-LLM-PROMPT")
def test_judge_schema_is_the_spec_schema() -> None:
    from app.llm.prompts import judge_schema

    assert judge_schema() == SPEC_SCHEMA, "enum of 5 relations, confidence 0..1, reason <= 200"


@pytest.mark.case("VAL-JUDGE-LLM-PROMPT")
async def test_llm_judge_returns_the_models_dict_untouched() -> None:
    from app.llm.judge import LLMJudge

    answer = {"relation": "refines", "confidence": 0.77, "reason": "eu-west-1 is in EU", "x": 1}
    got = await LLMJudge(FakeJsonClient(answer))(predicate(**STR), "EU", "eu-west-1")
    assert got == answer, "LLMJudge must not filter or validate: relation() does that"
