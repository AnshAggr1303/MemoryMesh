"""Shared pytest setup. Task 1.1 extends this with fixtures (Neo4j session, fakes)."""

import pytest


def pytest_configure(config: pytest.Config) -> None:
    # Registered so --strict-markers accepts them.
    config.addinivalue_line(
        "markers", "case(id): links a test to a named case in tests/cases.yaml"
    )
    config.addinivalue_line(
        "markers", "integration: needs a running Neo4j (make test-int)"
    )
