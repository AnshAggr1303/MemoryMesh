"""Task 7.4 guard: every data query is workspace-scoped and only graph/repo.py talks to Neo4j."""

import ast
from pathlib import Path
from typing import Any

import pytest

APP = Path(__file__).resolve().parents[2] / "app"
ALLOWED = {APP / "graph" / "repo.py", APP / "graph" / "db.py"}
NOT_A_DRIVER = {"asyncio", "anyio", "subprocess", "uvicorn"}  # `.run(` on these is not Cypher


def _all_queries() -> dict[str, str]:
    from app.graph import queries

    found: dict[str, str] = {}
    for name, value in vars(queries).items():
        if name.startswith("_"):
            continue
        if isinstance(value, str) and name.isupper():
            found[name] = value
        elif isinstance(value, dict) and name.isupper():
            for k, v in value.items():
                if isinstance(v, str):
                    found[f"{name}[{k}]"] = v
    found["propagate_query(3)"] = queries.propagate_query(3)
    found["EXPAND_DEPENDS % 2"] = queries.EXPAND_DEPENDS % 2
    return found


def _receiver(node: ast.expr) -> str:
    return node.id if isinstance(node, ast.Name) else getattr(node, "attr", "")


def _offending_calls() -> list[str]:
    bad: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        if path in ALLOWED:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            attr = node.func.attr
            if attr == "execute_query" or (
                attr == "run" and _receiver(node.func.value) not in NOT_A_DRIVER
            ):
                bad.append(f"{path.relative_to(APP)}:{node.lineno} .{attr}(")
    return bad


@pytest.mark.case("SCOPE-QUERY-FILTER-ENFORCED")
def test_every_cypher_query_filters_on_workspace_id() -> None:
    missing = [n for n, q in _all_queries().items() if "$workspace_id" not in q]
    assert not missing, f"queries without $workspace_id leak across workspaces: {missing}"


@pytest.mark.case("SCOPE-QUERY-FILTER-ENFORCED")
def test_the_guard_actually_sees_the_queries() -> None:
    assert len(_all_queries()) > 30, "guard collected too few queries to be meaningful"


@pytest.mark.case("SCOPE-QUERY-FILTER-ENFORCED")
def test_only_repo_and_db_modules_call_the_driver_directly() -> None:
    assert _offending_calls() == [], "data queries must go through app.graph.repo"


class _StubDriver:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def execute_query(self, query: str, **params: Any) -> tuple[list[Any], Any, Any]:
        self.calls.append((query, params))
        return [], None, None


class _StubTx:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def run(self, query: str, **params: Any) -> Any:
        self.calls.append((query, params))
        return object()


@pytest.mark.case("SCOPE-QUERY-FILTER-ENFORCED")
@pytest.mark.parametrize("ws", ["", None])
async def test_repo_execute_refuses_empty_workspace_id(ws: Any) -> None:
    from app.graph import repo

    d = _StubDriver()
    with pytest.raises(ValueError):
        await repo.execute(d, "MATCH (n {workspace_id:$workspace_id}) RETURN n", ws)
    assert d.calls == [], "no query may reach the driver without a workspace_id"


@pytest.mark.case("SCOPE-QUERY-FILTER-ENFORCED")
@pytest.mark.parametrize("ws", ["", None])
async def test_repo_run_refuses_empty_workspace_id(ws: Any) -> None:
    from app.graph import repo

    tx = _StubTx()
    with pytest.raises(ValueError):
        await repo.run(tx, "MATCH (n {workspace_id:$workspace_id}) RETURN n", ws)
    assert tx.calls == [], "no query may reach the transaction without a workspace_id"


@pytest.mark.case("SCOPE-QUERY-FILTER-ENFORCED")
async def test_repo_execute_and_run_inject_workspace_id_param() -> None:
    from app.graph import repo

    d, tx = _StubDriver(), _StubTx()
    await repo.execute(d, "RETURN $workspace_id, $x", "acme", x=1)
    await repo.run(tx, "RETURN $workspace_id, $x", "acme", x=2)
    assert d.calls[0][1] == {"workspace_id": "acme", "x": 1}, "execute must inject workspace_id"
    assert tx.calls[0][1] == {"workspace_id": "acme", "x": 2}, "run must inject workspace_id"
