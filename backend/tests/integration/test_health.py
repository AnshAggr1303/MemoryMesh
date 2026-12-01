"""Task 1.1: /admin/health reports Neo4j and the three vector indexes."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.mark.integration
@pytest.mark.case("API-HEALTH")
def test_health_reports_neo4j_ok_and_three_vector_indexes() -> None:
    with TestClient(create_app()) as client:
        resp = client.get("/admin/health")
    assert resp.status_code == 200
    assert resp.json() == {"neo4j": "ok", "vector_indexes": 3}
