"""Task 7.4: the seed replayed with default scope settings is unchanged (docs/PLAN.md#scoping)."""

from collections.abc import Iterator

import pytest
from test_seed_replay import Replay, replay_seed
from test_seed_replay import test_final_facts_match_spec_table as _golden_final_facts
from test_seed_replay import (
    test_replay_decisions_match_expected_rules_per_seed_episode as _golden_decisions,
)


@pytest.fixture(scope="module")
def replayed(neo4j_conn: dict[str, str]) -> Iterator[Replay]:
    yield replay_seed(neo4j_conn)


@pytest.mark.integration
@pytest.mark.case("SCOPE-DEFAULTS-UNCHANGED")
def test_default_replay_leaves_every_fact_in_default_workspace_scope(replayed: Replay) -> None:
    got = {(f.get("workspace_id"), f.get("scope"), f.get("user_id")) for f in replayed.facts}
    assert len(replayed.facts) == 10, "seed replay must still produce 10 facts"
    assert got == {("default", "workspace", "")}, "defaults: workspace scope, no user"


@pytest.mark.integration
@pytest.mark.case("SCOPE-DEFAULTS-UNCHANGED")
def test_default_replay_still_matches_the_golden_final_facts(replayed: Replay) -> None:
    _golden_final_facts(replayed)


@pytest.mark.integration
@pytest.mark.case("SCOPE-DEFAULTS-UNCHANGED")
def test_default_replay_still_matches_the_golden_decisions(replayed: Replay) -> None:
    _golden_decisions(replayed)
