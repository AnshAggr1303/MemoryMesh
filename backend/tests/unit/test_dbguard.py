"""Fixtures that wipe the graph must refuse a non-local database (task 2.4 review)."""

import pytest
from dbguard import require_wipeable_db


@pytest.mark.case("TEST-DB-WIPE-GUARD")
@pytest.mark.parametrize(
    "uri",
    ["bolt://localhost:7687", "bolt://127.0.0.1:7687", "neo4j://[::1]:7687", "bolt://LOCALHOST"],
)
def test_local_databases_may_be_wiped(uri: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEO4J_ALLOW_WIPE", raising=False)
    require_wipeable_db(uri)  # no exception


@pytest.mark.case("TEST-DB-WIPE-GUARD")
@pytest.mark.parametrize(
    "uri",
    ["neo4j+s://abc123.databases.neo4j.io", "bolt://db.internal:7687", "bolt://localhost.evil.io"],
)
def test_remote_databases_are_refused(uri: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEO4J_ALLOW_WIPE", raising=False)
    with pytest.raises(pytest.fail.Exception, match="NEO4J_ALLOW_WIPE"):
        require_wipeable_db(uri)


@pytest.mark.case("TEST-DB-WIPE-GUARD")
def test_explicit_opt_in_allows_a_remote_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_ALLOW_WIPE", "1")
    require_wipeable_db("bolt://ci-neo4j.internal:7687")
