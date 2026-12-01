import pytest

from app.graph.db import SCHEMA_FILE, _statements


@pytest.mark.case("DB-SCHEMA-FILE-IDEMPOTENT-STATEMENTS")
def test_every_schema_statement_is_idempotent() -> None:
    stmts = _statements(SCHEMA_FILE.read_text())
    assert len(stmts) == 15  # 7 constraints + 3 indexes + 2 fulltext + 3 vector, per spec 2C
    assert all("IF NOT EXISTS" in s for s in stmts)
