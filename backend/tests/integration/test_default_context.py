"""Task 7.7: an unqualified claim supersedes the prod fact instead of coexisting (spec 3.2)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from flow import Flow, Run, new_script, rows

from app.main import create_app
from app.models import Claim
from factories import claim, utc


def unqualified(obj: str, **kw: Any) -> Claim:
    """A claim that does not set context: it must rely on the Claim default."""
    return Claim(
        subject="payments-api",
        predicate="runs_python",
        object=obj,
        extraction_confidence=1.0,
        evidence="evidence span",
        **kw,
    )


@pytest.mark.integration
@pytest.mark.case("CTX-UNQUALIFIED-SUPERSEDES-PROD")
def test_unqualified_python_move_supersedes_the_prod_fact(clean_graph: None, run_db: Run) -> None:
    ext, script = new_script()
    with TestClient(create_app(extractor=ext)) as c:
        flow = Flow(c, script)
        flow.add("deploy_log", utc(2026, 3, 2), [claim("3.12.4", context="prod")])
        out = flow.add(
            "ops_chat", utc(2026, 3, 10), [unqualified("3.13", valid_from=utc(2026, 3, 10))]
        )

    assert [d["type"] for d in out["decisions"]] == ["SUPERSEDE"], (
        "unqualified claim must supersede prod 3.12.4, not coexist"
    )

    async def go(driver: Any) -> list[dict[str, Any]]:
        return await rows(
            driver,
            "MATCH (f:Fact {predicate:'runs_python'}) "
            "RETURN f.value_norm AS v, f.context AS ctx, f.status AS st",
        )

    got = {r["v"]: (r["ctx"], r["st"]) for r in run_db(go)}
    assert got["3.13"] == ("prod", "current"), "new fact stored in prod, current"
    assert got["3.12.4"][0] == "prod" and got["3.12.4"][1] != "current", "old prod fact closed"
