import pytest

from app.registry import load_registry


@pytest.mark.case("REG-LOADS-SEED-REGISTRY")
def test_seed_registry_matches_spec_2e():
    reg = load_registry()
    assert set(reg.predicates) == {
        "runs_python",
        "runs_postgres",
        "owner_team",
        "verified_compatible",
        "deployed_region",
    }
    assert reg.predicates["runs_python"].half_life_days == 90
    assert reg.predicates["owner_team"].half_life_days == 180
    assert reg.predicates["verified_compatible"].cardinality == "multi"
    assert reg.predicates["verified_compatible"].half_life_days is None
    assert reg.contexts == ["global", "prod", "staging", "dev"]
    assert reg.trust_for("intern_slack") == 0.50
    assert reg.trust_for("deploy_log") == 0.95
