"""Task 7.5: the spec must show the per-workspace entity constraint the schema already has."""

from pathlib import Path

import pytest

SPEC = (Path(__file__).resolve().parents[3] / "docs" / "spec.md").read_text()


@pytest.mark.case("AUTH-SPEC-ENTITY-CONSTRAINT")
def test_spec_declares_entity_names_unique_per_workspace() -> None:
    assert "(e.workspace_id, e.name_norm) IS UNIQUE" in SPEC, "spec must match schema.cypher"


@pytest.mark.case("AUTH-SPEC-ENTITY-CONSTRAINT")
def test_spec_no_longer_declares_a_global_entity_name_constraint() -> None:
    assert "REQUIRE e.name_norm IS UNIQUE" not in SPEC, "global uniqueness breaks two workspaces"
