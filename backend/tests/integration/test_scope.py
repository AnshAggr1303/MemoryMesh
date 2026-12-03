"""Task 7.4: workspace / user / session scoping (docs/PLAN.md#scoping). Fakes only, real Neo4j."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from flow import rows

from app.clock import FixedClock
from app.config import get_settings
from app.main import create_app
from app.models import Claim, EpisodeIn, SearchQuery
from app.read.search import search
from app.registry import load_registry
from app.write.ingest import ingest
from app.write.worker import Worker
from factories import claim, utc
from fakes import FakeJudge, HashEmbedder, ScriptedExtractor

NOW = utc(2026, 4, 1)
REG = load_registry()
QUESTION = "What Python version does payments-api run in prod?"
WIDE_QUESTION = "What does payments-api run in prod?"
Run = Callable[..., Any]


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


# ---------- library level: two workspaces ----------
class Lib:
    """ingest + Worker with an explicit workspace_id; episodes are told apart by their text."""

    def __init__(self, driver: Any, script: dict[str, list[Claim]]) -> None:
        self.driver = driver
        self.script = script
        self.clock = FixedClock(NOW)
        self.worker = Worker(
            driver, REG, ScriptedExtractor(script), FakeJudge(), embed=HashEmbedder()
        )

    async def add(self, ws: str, text: str, claims: list[Claim], day: int = 1) -> tuple[str, bool]:
        self.script[text] = claims
        ep_in = EpisodeIn(
            text=text, source_name="runbook-1", source_type="runbook", occurred_at=utc(2026, 3, day)
        )
        ep, created = await ingest(self.driver, ep_in, self.clock, REG, workspace_id=ws)
        if created:
            self.worker.submit(ep.id, ws)
            await self.worker.drain()
        return ep.id, created

    async def ask(self, ws: str) -> Any:
        q = SearchQuery(query=QUESTION, answer=False)
        return await search(self.driver, REG, q, NOW, embed=HashEmbedder(), workspace_id=ws)


async def _two_workspaces(driver: Any) -> tuple[Lib, dict[str, str]]:
    lib = Lib(driver, {})
    await lib.worker.start()
    ids = {
        "A": (await lib.add("A", "A runbook says python", [claim("3.12.4")]))[0],
        "B": (await lib.add("B", "B runbook says python", [claim("3.10")]))[0],
    }
    return lib, ids


@pytest.mark.integration
@pytest.mark.case("SCOPE-ISOLATION")
def test_asking_in_workspace_a_returns_only_a_facts_and_episodes(
    clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> tuple[Any, Any, dict[str, str]]:
        lib, ids = await _two_workspaces(driver)
        try:
            return await lib.ask("A"), await lib.ask("B"), ids
        finally:
            await lib.worker.stop()

    res_a, res_b, ids = run_db(go)
    assert {f.fact.value_norm for f in res_a.facts} == {"3.12.4"}, "A must see only A's fact"
    assert {s.id for f in res_a.facts for s in f.sources} == {ids["A"]}, "A sees only A's episodes"
    assert {f.fact.value_norm for f in res_b.facts} == {"3.10"}, "B must see only B's fact"
    assert {s.id for f in res_b.facts for s in f.sources} == {ids["B"]}, "B sees only B's episodes"


@pytest.mark.integration
@pytest.mark.case("SCOPE-ISOLATION")
def test_same_text_source_and_time_in_two_workspaces_are_two_episodes(
    clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> tuple[Any, Any]:
        lib = Lib(driver, {})
        await lib.worker.start()
        try:
            a = await lib.add("A", "identical text", [claim("3.12.4")])
            b = await lib.add("B", "identical text", [claim("3.12.4")])
            return a, b
        finally:
            await lib.worker.stop()

    (id_a, created_a), (id_b, created_b) = run_db(go)
    assert created_a and created_b, "content hash must include the workspace"
    assert id_a != id_b, "the same content in two workspaces is two episodes"


@pytest.mark.integration
@pytest.mark.case("SCOPE-ISOLATION")
def test_same_entity_name_in_two_workspaces_is_two_entity_nodes(
    clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> tuple[Any, Any]:
        lib, _ = await _two_workspaces(driver)
        await lib.worker.stop()
        ents = await rows(
            driver,
            "MATCH (e:Entity {name:'payments-api'}) RETURN e.workspace_id AS ws ORDER BY ws",
        )
        facts = await rows(driver, "MATCH (f:Fact) RETURN f.workspace_id AS ws ORDER BY ws")
        return ents, facts

    ents, facts = run_db(go)
    assert [e["ws"] for e in ents] == ["A", "B"], "entities are per workspace"
    assert [f["ws"] for f in facts] == ["A", "B"], "each fact carries its workspace_id"


@pytest.mark.integration
@pytest.mark.case("SCOPE-ISOLATION")
def test_a_claim_in_workspace_b_does_not_supersede_workspace_a_fact(
    clean_graph: None, run_db: Run
) -> None:
    async def go(driver: Any) -> list[dict[str, Any]]:
        lib, _ = await _two_workspaces(driver)
        await lib.worker.stop()
        return await rows(driver, "MATCH (f:Fact) RETURN f.workspace_id AS ws, f.status AS st")

    got = {r["ws"]: r["st"] for r in run_db(go)}
    assert got == {"A": "current", "B": "current"}, "conflicts never cross workspaces"


# ---------- API level: user scope, session scope, delete ----------
class Api:
    def __init__(self, c: TestClient, script: dict[str, list[Claim]]) -> None:
        self.c, self.script, self.n = c, script, 0

    def add(
        self,
        claims: list[Claim],
        *,
        day: int,
        source_type: str = "runbook",
        **scope_fields: Any,
    ) -> dict[str, Any]:
        self.n += 1
        text = f"scoped episode {self.n}"
        self.script[text] = claims
        body = {
            "text": text,
            "source_name": f"{source_type}-{self.n}",
            "source_type": source_type,
            "occurred_at": utc(2026, 3, day).isoformat(),
            **scope_fields,
        }
        r = self.c.post("/memory/add?wait=true", json=body)
        assert r.status_code == 200, r.text
        out: dict[str, Any] = r.json()
        assert out["status"] == "done", out
        return out

    def ask(self, query: str = QUESTION, **fields: Any) -> list[dict[str, Any]]:
        r = self.c.post("/memory/search", json={"query": query, "answer": False, **fields})
        assert r.status_code == 200, r.text
        facts: list[dict[str, Any]] = r.json()["facts"]
        return facts


@pytest.fixture
def api(use_fakes: None, clean_graph: None) -> Iterator[Api]:
    script: dict[str, list[Claim]] = {}
    app = create_app(
        extractor=ScriptedExtractor(script), embed=HashEmbedder(), clock=FixedClock(NOW)
    )
    with TestClient(app) as c:
        yield Api(c, script)


def _by_value(facts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f["fact"]["value_norm"]: f["fact"] for f in facts}


@pytest.fixture
def mixed(api: Api) -> Api:
    """Workspace fact python=3.12.4 plus user u1's own python=3.10 claim."""
    api.add([claim("3.12.4")], day=1)
    api.add([claim("3.10")], day=10, source_type="ops_chat", scope="user", user_id="u1")
    return api


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-NO-OVERRIDE-WORKSPACE")
def test_user_claim_leaves_the_workspace_fact_current_and_open(mixed: Api, run_db: Run) -> None:
    async def go(driver: Any) -> list[dict[str, Any]]:
        return await rows(
            driver,
            "MATCH (f:Fact {scope:'workspace'}) RETURN f.value_norm AS v, f.status AS st, "
            "f.valid_to AS vt",
        )

    got = run_db(go)
    assert [(r["v"], r["st"], r["vt"]) for r in got] == [("3.12.4", "current", None)], (
        "a user claim must not supersede or close the workspace fact"
    )


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-NO-OVERRIDE-WORKSPACE")
def test_user_claim_is_stored_as_a_current_user_scope_fact(mixed: Api, run_db: Run) -> None:
    async def go(driver: Any) -> list[dict[str, Any]]:
        return await rows(
            driver,
            "MATCH (f:Fact {scope:'user'}) RETURN f.value_norm AS v, f.status AS st, "
            "f.user_id AS u, f.workspace_id AS ws",
        )

    got = run_db(go)
    assert got == [{"v": "3.10", "st": "current", "u": "u1", "ws": "default"}], (
        "the user claim becomes a user-scope fact owned by u1"
    )


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-NO-OVERRIDE-WORKSPACE")
def test_no_conflict_or_supersede_edge_links_user_and_workspace_facts(
    mixed: Api, run_db: Run
) -> None:
    async def go(driver: Any) -> list[dict[str, Any]]:
        return await rows(driver, "MATCH (:Fact)-[r]-(:Fact) RETURN DISTINCT type(r) AS t")

    assert run_db(go) == [], "no SUPERSEDES/REJECTED_BY/CONFLICTS_WITH across scopes"


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-SEES-WORKSPACE")
def test_scope_user_returns_workspace_and_own_user_fact_each_labelled(mixed: Api) -> None:
    facts = _by_value(mixed.ask(scope="user", user_id="u1"))
    assert set(facts) == {"3.12.4", "3.10"}, "scope=user returns workspace and user facts"
    assert facts["3.12.4"]["scope"] == "workspace", "workspace fact labelled workspace"
    assert facts["3.10"]["scope"] == "user", "user fact labelled user"


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-SEES-WORKSPACE")
def test_scope_user_defaults_apply_when_scope_is_omitted(mixed: Api) -> None:
    facts = _by_value(mixed.ask(user_id="u1"))
    assert set(facts) == {"3.12.4", "3.10"}, "the default scope is user"


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-SEES-WORKSPACE")
def test_another_users_facts_are_never_returned(mixed: Api) -> None:
    facts = _by_value(mixed.ask(scope="user", user_id="u2"))
    assert set(facts) == {"3.12.4"}, "u2 sees the workspace fact but not u1's"


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-SEES-WORKSPACE")
def test_scope_user_without_user_id_returns_workspace_facts_only(mixed: Api) -> None:
    assert set(_by_value(mixed.ask(scope="user"))) == {"3.12.4"}, "no user_id: no user facts"


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-SEES-WORKSPACE")
def test_scope_workspace_returns_only_workspace_facts(mixed: Api) -> None:
    facts = _by_value(mixed.ask(scope="workspace", user_id="u1"))
    assert set(facts) == {"3.12.4"}, "scope=workspace hides user-scope facts"


@pytest.mark.integration
@pytest.mark.case("SCOPE-USER-SEES-WORKSPACE")
def test_user_scope_episode_without_user_id_is_rejected(api: Api) -> None:
    body = {"text": "x", "source_name": "s", "source_type": "runbook", "scope": "user"}
    assert api.c.post("/memory/add", json=body).status_code == 422, "scope=user needs a user_id"


@pytest.mark.integration
@pytest.mark.case("SCOPE-SESSION-FILTER")
def test_scope_session_returns_only_facts_learned_in_that_session(api: Api) -> None:
    api.add([claim("3.12.4")], day=1, session_id="S1")
    api.add([claim("16", predicate="runs_postgres")], day=2, session_id="S2")
    s1 = {f["fact"]["predicate"] for f in api.ask(WIDE_QUESTION, scope="session", session_id="S1")}
    s2 = {f["fact"]["predicate"] for f in api.ask(WIDE_QUESTION, scope="session", session_id="S2")}
    assert s1 == {"runs_python"}, "S1 asks must only return facts with provenance in S1"
    assert s2 == {"runs_postgres"}, "S2 asks must only return facts with provenance in S2"


@pytest.mark.integration
@pytest.mark.case("SCOPE-SESSION-FILTER")
def test_without_session_scope_both_sessions_facts_are_visible(api: Api) -> None:
    api.add([claim("3.12.4")], day=1, session_id="S1")
    api.add([claim("16", predicate="runs_postgres")], day=2, session_id="S2")
    got = {f["fact"]["predicate"] for f in api.ask(WIDE_QUESTION, scope="workspace")}
    assert got == {"runs_python", "runs_postgres"}, "the session filter is what narrows"


@pytest.mark.integration
@pytest.mark.case("SCOPE-DELETE-USER")
def test_delete_user_removes_user_facts_episodes_and_decisions(api: Api, run_db: Run) -> None:
    w1 = api.add([claim("3.12.4")], day=1)["episode_id"]
    u1 = api.add([claim("3.10")], day=5, source_type="ops_chat", scope="user", user_id="u1")
    u2 = api.add([claim("3.12.4")], day=6, source_type="ops_chat", user_id="u1")  # corroborates
    other = api.add(
        [claim("16", predicate="runs_postgres")],
        day=7,
        source_type="ops_chat",
        scope="user",
        user_id="u2",
    )
    gone = {u1["episode_id"], u2["episode_id"]}

    async def sources(driver: Any) -> list[str]:
        got = await rows(
            driver,
            "MATCH (:Fact {scope:'workspace', predicate:'runs_python'})"
            "-[:FROM_SOURCE]->(e:Episode) RETURN e.id AS id",
        )
        return sorted(r["id"] for r in got)

    assert run_db(sources) == sorted([w1, u2["episode_id"]]), "setup: U corroborated the fact"

    r = api.c.delete("/memory/users/u1")
    assert r.status_code == 200, r.text
    assert r.json() == {"facts": 1, "episodes": 2}, "delete reports what it removed"

    async def after(driver: Any) -> dict[str, Any]:
        return {
            "user_facts": await rows(driver, "MATCH (f:Fact {user_id:'u1'}) RETURN f.id AS id"),
            "episodes": await rows(driver, "MATCH (e:Episode) RETURN e.id AS id, e.user_id AS u"),
            "decisions": await rows(driver, "MATCH (d:Decision) RETURN d.episode_id AS ep"),
            "facts": await rows(
                driver, "MATCH (f:Fact) RETURN f.predicate AS p, f.scope AS s, f.status AS st"
            ),
            "sources": await sources(driver),
        }

    state = run_db(after)
    assert state["user_facts"] == [], "u1's user-scope facts are gone"
    assert {e["id"] for e in state["episodes"]} == {w1, other["episode_id"]}, (
        "every episode of u1 is gone; others stay"
    )
    assert gone.isdisjoint({d["ep"] for d in state["decisions"]}), "their Decisions are gone"
    assert {(f["p"], f["s"]) for f in state["facts"]} == {
        ("runs_python", "workspace"),
        ("runs_postgres", "user"),
    }, "the corroborated workspace fact and u2's fact stay"
    assert state["sources"] == [w1], "the workspace fact keeps its other source only"
