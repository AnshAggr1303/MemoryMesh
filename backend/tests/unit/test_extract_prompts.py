"""Extraction prompt and schema are built from the registry (spec 2E). Pure."""

import pytest

from app.llm.prompts import EXTRACT_SYSTEM, build_extract_user, extract_schema
from app.registry import Registry, load_registry
from factories import episode, predicate, utc

REG = load_registry()


def with_extra(name: str = "uses_cache") -> Registry:
    extra = predicate(name=name, description="Cache the service uses", value_type="string")
    return Registry(
        predicates={**REG.predicates, name: extra}, contexts=[*REG.contexts, "qa"], trust=REG.trust
    )


def user(reg: Registry = REG, entities: list[str] | None = None) -> str:
    e = episode(
        text="payments-api runs Python 3.10 in prod.",
        source_name="payments-runbook",
        source_type="runbook",
        occurred_at=utc(2026, 1, 5),
    )
    return build_extract_user(e, ["payments-api"] if entities is None else entities, reg)


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_system_prompt_states_the_no_invention_and_evidence_rules() -> None:
    assert "Only use the predicates listed" in EXTRACT_SYSTEM
    assert "evidence" in EXTRACT_SYSTEM


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_user_prompt_carries_episode_header_and_text_in_triple_quotes() -> None:
    u = user()
    assert "payments-runbook" in u and "runbook" in u and "2026-01-05" in u
    assert '"""payments-api runs Python 3.10 in prod."""' in u


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_user_prompt_has_one_formatted_line_per_registry_predicate() -> None:
    u = user()
    assert "- runs_python (single, version): Python version the service runs" in u
    for p in REG.predicates.values():
        assert f"- {p.name} ({p.cardinality}, {p.value_type}): {p.description}" in u


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_user_prompt_lists_contexts_known_entities_and_rules() -> None:
    u = user(entities=["payments-api", "billing-core"])
    assert "payments-api" in u and "billing-core" in u
    for ctx in REG.contexts:
        assert ctx in u
    assert "Time rules" in u and "Dependencies" in u
    assert "0.7" in u, "the hedging rule (confidence < 0.7) must be in the prompt"


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_extra_registry_predicate_and_context_show_up_in_the_prompt() -> None:
    u = user(with_extra())
    assert "- uses_cache (single, string): Cache the service uses" in u
    assert "qa" in u


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_schema_enums_equal_the_registry() -> None:
    s = extract_schema(REG)
    item = s["properties"]["claims"]["items"]
    assert s["type"] == "object" and s["required"] == ["claims"]
    assert s["properties"]["claims"]["type"] == "array"
    assert item["properties"]["predicate"]["enum"] == list(REG.predicates)
    assert item["properties"]["context"]["enum"] == REG.contexts


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_schema_item_fields_and_required_list_match_spec() -> None:
    item = extract_schema(REG)["properties"]["claims"]["items"]
    assert set(item["required"]) == {
        "subject", "predicate", "object", "context", "time_basis",
        "precision", "extraction_confidence", "evidence",
    }  # fmt: skip
    props = item["properties"]
    assert props["time_basis"]["enum"] == ["stated", "relative", "implicit"]
    assert props["precision"]["enum"] == ["day", "week", "month", "year"]
    assert set(props) >= {"valid_from", "valid_to", "depends_on"}


@pytest.mark.case("EXT-PROMPT-USES-REGISTRY")
def test_extra_registry_predicate_shows_up_in_the_schema() -> None:
    item = extract_schema(with_extra())["properties"]["claims"]["items"]["properties"]
    assert "uses_cache" in item["predicate"]["enum"]
    assert "qa" in item["context"]["enum"]


@pytest.mark.case("EXT-SAMPLING-REPORT")
def test_prompt_fingerprint_is_8_hex_chars_stable_and_registry_sensitive() -> None:
    import re

    from app.llm.prompts import prompt_fingerprint

    fp = prompt_fingerprint(REG)
    assert re.fullmatch(r"[0-9a-f]{8}", fp)
    assert prompt_fingerprint(REG) == fp, "same registry must give the same fingerprint"
    assert prompt_fingerprint(with_extra()) != fp, "a registry-driven schema change must change it"
