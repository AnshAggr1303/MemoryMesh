"""Task 7.5: GET /memory/graph, /explain and /episodes honour scope=user&user_id (PLAN#scoping)."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from auth_helpers import Writer
from fastapi.testclient import TestClient
from flow import rows

from app.clock import FixedClock
from app.config import get_settings
from app.main import create_app
from factories import claim, utc
from fakes import HashEmbedder, ScriptedExtractor

Run = Callable[..., Any]
U = {"scope": "user", "user_id": "u1"}


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


class World:
    """One workspace holding a workspace fact Fw, u1's fact Fu and u2's facts Fv and Fv2.
    Fv2 DEPENDS_ON Fw, and u2's episode is also wired in as a source and a decision of Fw."""

    c: TestClient
    ep: dict[str, str]
    fact: dict[str, str]


@pytest.fixture
def world(use_fakes: None, clean_graph: None, run_db: Run) -> Iterator[World]:
    script: dict[str, list[Any]] = {}
    app = create_app(
        extractor=ScriptedExtractor(script),
        embed=HashEmbedder(),
        clock=FixedClock(utc(2026, 4, 1)),
    )
    with TestClient(app) as c:  # the autouse default key is sent by the client itself
        w = Writer(c, script)
        key = None
        ep = {
            "W": str(w.add(key, [claim("3.12.4")])["episode_id"]),
            "U": str(w.add(key, [claim("3.10")], day=5, source_type="ops_chat", **U)["episode_id"]),
            "V": str(
                w.add(
                    key, [claim("3.9")], day=6, source_type="ops_chat", scope="user", user_id="u2"
                )["episode_id"]
            ),
            "V2": str(
                w.add(
                    key,
                    [claim("foo", predicate="verified_compatible")],
                    day=7,
                    source_type="ops_chat",
                    scope="user",
                    user_id="u2",
                )["episode_id"]
            ),
        }

        async def wire(driver: Any) -> dict[str, str]:
            got = await rows(driver, "MATCH (f:Fact) RETURN f.id AS id, f.value_norm AS v")
            fact = {r["v"]: r["id"] for r in got}
            await rows(
                driver,
                "MATCH (a:Fact {id:$fv2}), (b:Fact {id:$fw}) CREATE (a)-[:DEPENDS_ON]->(b)",
                fv2=fact["foo"],
                fw=fact["3.12.4"],
            )
            await rows(
                driver,
                "MATCH (f:Fact {id:$fw}), (e:Episode {id:$v}) CREATE (f)-[:FROM_SOURCE]->(e)",
                fw=fact["3.12.4"],
                v=ep["V"],
            )
            await rows(
                driver,
                "MATCH (d:Decision)-[:FROM_EPISODE]->(:Episode {id:$v}), (f:Fact {id:$fw}) "
                "CREATE (d)-[:AFFECTED]->(f)",
                v=ep["V"],
                fw=fact["3.12.4"],
            )
            return fact

        world = World()
        world.c, world.ep = c, ep
        world.fact = run_db(wire)
        yield world


def ids_of(w: World, *names: str) -> set[str]:
    return {w.fact[n] for n in names}


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_graph_scope_user_returns_workspace_and_own_facts_never_another_users(
    world: World,
) -> None:
    r = world.c.get("/memory/graph", params=U)
    assert r.status_code == 200, r.text
    assert {f["id"] for f in r.json()["facts"]} == ids_of(world, "3.12.4", "3.10"), (
        "u1 gets the workspace fact and its own, never u2's"
    )


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_graph_scope_user_edges_never_touch_another_users_facts(world: World) -> None:
    edges = world.c.get("/memory/graph", params=U).json()["edges"]
    hidden = ids_of(world, "3.9", "foo")
    leaked = [e for e in edges if e["from"] in hidden or e["to"] in hidden]
    assert leaked == [], "no edge may expose u2's facts (the DEPENDS_ON into Fw included)"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_graph_default_scope_returns_only_workspace_facts(world: World) -> None:
    facts = world.c.get("/memory/graph").json()["facts"]
    assert {f["id"] for f in facts} == ids_of(world, "3.12.4"), "default scope is workspace"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
@pytest.mark.parametrize("path", ["/memory/graph", "/memory/episodes"])
def test_scope_user_without_a_user_id_is_rejected(world: World, path: str) -> None:
    r = world.c.get(path, params={"scope": "user"})
    assert r.status_code in (400, 422), "scope=user needs a user_id"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_explain_scope_user_without_a_user_id_is_rejected(world: World) -> None:
    r = world.c.get("/memory/explain", params={"fact_id": world.fact["3.12.4"], "scope": "user"})
    assert r.status_code in (400, 422), "scope=user needs a user_id"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_episodes_scope_user_returns_workspace_and_own_episodes_only(world: World) -> None:
    got = {e["id"] for e in world.c.get("/memory/episodes", params=U).json()}
    assert got == {world.ep["W"], world.ep["U"]}, "u1: workspace episodes plus its own"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_episodes_default_scope_returns_only_workspace_episodes(world: World) -> None:
    got = {e["id"] for e in world.c.get("/memory/episodes").json()}
    assert got == {world.ep["W"]}, "default scope hides every user-scope episode"


def explain(w: World, name: str, **params: str) -> Any:
    return w.c.get("/memory/explain", params={"fact_id": w.fact[name], **params})


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_explain_of_a_user_fact_is_404_in_the_default_scope(world: World) -> None:
    assert explain(world, "3.10").status_code == 404, "a user fact is hidden from workspace reads"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_explain_of_own_user_fact_works_with_scope_user(world: World) -> None:
    assert explain(world, "3.10", **U).status_code == 200, "u1 may explain its own fact"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
def test_explain_of_another_users_fact_is_404(world: World) -> None:
    assert explain(world, "3.9", **U).status_code == 404, "u1 must not explain u2's fact"


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
@pytest.mark.parametrize("params", [{}, U], ids=["workspace", "scope-user"])
def test_explain_of_a_workspace_fact_hides_another_users_dependents(
    world: World, params: dict[str, str]
) -> None:
    r = explain(world, "3.12.4", **params)
    assert r.status_code == 200, r.text
    assert world.fact["foo"] not in {f["id"] for f in r.json()["dependents"]}, (
        "u2's dependent fact must not be listed"
    )


@pytest.mark.integration
@pytest.mark.case("AUTH-SCOPE-USER-READS")
@pytest.mark.parametrize("params", [{}, U], ids=["workspace", "scope-user"])
def test_explain_of_a_workspace_fact_hides_another_users_sources_and_decisions(
    world: World, params: dict[str, str]
) -> None:
    body = explain(world, "3.12.4", **params).json()
    assert world.ep["V"] not in {s["id"] for s in body["sources"]}, "u2's episode is not a source"
    assert world.ep["V"] not in {d["episode_id"] for d in body["decisions"]}, (
        "u2's decisions must not be listed"
    )
    assert world.ep["W"] in {s["id"] for s in body["sources"]}, "the workspace source stays"
