"""Task 7.5: API keys pick the workspace (docs/PLAN.md#auth). Fakes only, real Neo4j."""

import asyncio
import logging
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from auth_helpers import Writer, key, set_keys
from events_helpers import read_sse
from fastapi.testclient import TestClient
from flow import rows

from app.clock import FixedClock
from app.config import get_settings
from app.events import EventHub
from app.main import create_app
from factories import claim, utc
from fakes import HashEmbedder, ScriptedExtractor

NOW = utc(2026, 4, 1)
Run = Callable[..., Any]


@pytest.fixture
def use_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("USE_FAKES", "1")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


class Multi:
    def __init__(self, c: TestClient, w: Writer) -> None:
        self.c, self.w = c, w

    def graph(self, k: str, **params: str) -> dict[str, Any]:
        r = self.c.get("/memory/graph", params=params, headers=key(k))
        assert r.status_code == 200, r.text
        out: dict[str, Any] = r.json()
        return out


@pytest.fixture
def multi(use_fakes: None, clean_graph: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[Multi]:
    set_keys(monkeypatch)  # keyA:A, keyB:B, keyC:C
    script: dict[str, list[Any]] = {}
    app = create_app(
        extractor=ScriptedExtractor(script), embed=HashEmbedder(), clock=FixedClock(NOW)
    )
    with TestClient(app) as c:
        c.headers.pop("X-API-Key")  # every call names its key
        yield Multi(c, Writer(c, script))


# ---------- open health, key picks workspace ----------
@pytest.mark.integration
@pytest.mark.case("AUTH-HEALTH-OPEN")
def test_health_needs_no_key(use_fakes: None) -> None:
    with TestClient(create_app()) as c:
        c.headers.pop("X-API-Key")
        r = c.get("/admin/health")
    assert r.status_code == 200, "/admin/health is the one open route"


@pytest.mark.integration
@pytest.mark.case("AUTH-HEALTH-OPEN")
def test_health_is_open_even_when_no_keys_are_configured(
    use_fakes: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_keys(monkeypatch, "")
    with TestClient(create_app()) as c:
        c.headers.pop("X-API-Key")
        r = c.get("/admin/health")
    assert r.status_code == 200, "health stays open without keys (monitoring needs it)"


@pytest.mark.integration
@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
def test_a_body_workspace_id_is_ignored_and_the_data_lands_in_the_keys_workspace(
    multi: Multi, run_db: Run
) -> None:
    multi.w.add("keyA", [claim("3.12.4")], workspace_id="B")

    async def go(driver: Any) -> dict[str, Any]:
        return {
            "ep": await rows(driver, "MATCH (e:Episode) RETURN e.workspace_id AS ws"),
            "fact": await rows(driver, "MATCH (f:Fact) RETURN f.workspace_id AS ws"),
            "ent": await rows(driver, "MATCH (e:Entity) RETURN e.workspace_id AS ws"),
        }

    got = run_db(go)
    assert got == {"ep": [{"ws": "A"}], "fact": [{"ws": "A"}], "ent": [{"ws": "A"}]}, (
        "the key decides the workspace; a body claiming workspace B must not move the write"
    )


@pytest.mark.integration
@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
def test_a_query_workspace_id_is_ignored_on_writes_and_reads(multi: Multi) -> None:
    multi.w.add("keyA", [claim("3.12.4")])
    multi.w.add("keyB", [claim("3.10")], query="&workspace_id=A")
    a = [f["value"] for f in multi.graph("keyA", workspace_id="B")["facts"]]
    b = [f["value"] for f in multi.graph("keyB", workspace_id="A")["facts"]]
    assert len(a) == 1 and len(b) == 1 and a != b, "each key reads and writes its own workspace"


@pytest.mark.integration
@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
def test_each_key_reads_only_its_own_workspace(multi: Multi) -> None:
    multi.w.add("keyA", [claim("3.12.4")])
    multi.w.add("keyB", [claim("3.10")])
    a = {f["value"] for f in multi.graph("keyA")["facts"]}
    b = {f["value"] for f in multi.graph("keyB")["facts"]}
    c = multi.graph("keyC")["facts"]
    assert (len(a), len(b), c) == (1, 1, []), "each workspace holds only its own facts"
    assert a != b, "A and B wrote different values"


@pytest.mark.integration
@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
def test_search_runs_in_the_keys_workspace(multi: Multi) -> None:
    multi.w.add("keyA", [claim("3.12.4")])
    multi.w.add("keyB", [claim("3.10")])
    q = {"query": "What Python version does payments-api run in prod?", "answer": False}
    ra = multi.c.post("/memory/search", json=q, headers=key("keyA")).json()
    rb = multi.c.post("/memory/search", json=q, headers=key("keyB")).json()
    assert {f["fact"]["value_norm"] for f in ra["facts"]} == {"3.12.4"}, "A sees only A"
    assert {f["fact"]["value_norm"] for f in rb["facts"]} == {"3.10"}, "B sees only B"


@pytest.mark.integration
@pytest.mark.case("AUTH-WRONG-KEY-401")
def test_a_key_with_a_trailing_space_is_refused(multi: Multi) -> None:
    r = multi.c.post("/memory/search", json={"query": "x"}, headers=key("keyA "))
    assert r.status_code == 401, "keys match exactly; no trimming or prefix match"


# ---------- the key never reaches a log ----------
@pytest.mark.integration
@pytest.mark.case("AUTH-KEY-NOT-LOGGED")
def test_a_valid_key_never_appears_in_any_log_or_response(
    multi: Multi, caplog: pytest.LogCaptureFixture
) -> None:
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "app", "neo4j"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    multi.w.add("keyA", [claim("3.12.4")])
    r = multi.c.get("/memory/graph", headers=key("keyA"))
    bad = multi.c.get("/memory/graph", headers=key("keyA-but-wrong"))
    assert r.status_code == 200 and bad.status_code == 401
    assert "keyA" not in r.text + bad.text, "no response body echoes a key"
    assert "keyA" not in caplog.text, "the key value must never be logged"
    assert "keyA-but-wrong" not in caplog.text, "a rejected key must never be logged"


# ---------- SSE workspace / user filter ----------
def _episode_ids(frames: list[dict[str, Any]]) -> set[str]:
    return {
        f["json"]["payload"]["episode_id"] for f in frames if "episode_id" in f["json"]["payload"]
    }


def _stream(app: Any, k: str, user_id: str | None = None) -> list[dict[str, Any]]:
    query = f"user_id={user_id}" if user_id else ""
    _, frames, _ = asyncio.run(
        read_sse(app, n=10_000, headers={**key(k), "Last-Event-ID": "0"}, query=query, timeout=0.6)
    )
    return frames


@pytest.fixture
def written(multi: Multi) -> dict[str, str]:
    """A workspace episode and a user-scope episode (user u1) in A; one episode in B."""
    ids = {
        "A": str(multi.w.add("keyA", [claim("3.12.4")])["episode_id"]),
        "A_u1": str(
            multi.w.add(
                "keyA", [claim("3.10")], day=5, source_type="ops_chat", scope="user", user_id="u1"
            )["episode_id"]
        ),
        "B": str(multi.w.add("keyB", [claim("3.9")], day=6)["episode_id"]),
    }
    return ids


@pytest.mark.integration
@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_the_a_stream_gets_a_writes_events_and_none_of_bs(
    multi: Multi, written: dict[str, str]
) -> None:
    got = _episode_ids(_stream(multi.c.app, "keyA"))
    assert written["A"] in got, "A's stream must get A's write events"
    assert written["B"] not in got, "A's stream must not get B's events"


@pytest.mark.integration
@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_the_b_stream_gets_only_bs_events(multi: Multi, written: dict[str, str]) -> None:
    got = _episode_ids(_stream(multi.c.app, "keyB"))
    assert got == {written["B"]}, "B's stream carries B's events only"


@pytest.mark.integration
@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_a_workspace_with_no_writes_streams_nothing(multi: Multi, written: dict[str, str]) -> None:
    assert _stream(multi.c.app, "keyC") == [], "C wrote nothing and must see nothing"


@pytest.mark.integration
@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_a_user_scope_event_reaches_that_user_only(multi: Multi, written: dict[str, str]) -> None:
    app = multi.c.app
    assert written["A_u1"] in _episode_ids(_stream(app, "keyA", "u1")), "u1 sees u1's own events"
    assert written["A_u1"] not in _episode_ids(_stream(app, "keyA", "u2")), "another user: no"
    assert written["A_u1"] not in _episode_ids(_stream(app, "keyA")), "a user-less stream: no"
    assert written["A"] in _episode_ids(_stream(app, "keyA", "u2")), "workspace events: everyone"


@pytest.mark.integration
@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_the_same_user_id_in_another_workspace_does_not_see_the_event(
    multi: Multi, written: dict[str, str]
) -> None:
    got = _episode_ids(_stream(multi.c.app, "keyB", "u1"))
    assert written["A_u1"] not in got, "the user filter never crosses workspaces"


# ---------- hub level ----------
async def _collect(h: EventHub, **kw: Any) -> list[Any]:
    out = []
    agen = h.stream(keepalive_s=0.05, **kw)
    async for ev in agen:
        if ev is None:
            break
        out.append(ev)
    await agen.aclose()
    return out


def _hub() -> EventHub:
    return EventHub(FixedClock(NOW))


@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_hub_replay_yields_only_the_streams_workspace() -> None:
    h = _hub()
    h.publish("fact.upserted", {"n": 1}, workspace_id="A")
    h.publish("fact.upserted", {"n": 2}, workspace_id="B")
    h.publish_all([("fact.upserted", {"n": 3})], workspace_id="A")
    got = asyncio.run(_collect(h, last_seq=0, workspace_id="A"))
    assert [e.payload["n"] for e in got] == [1, 3], "replay is filtered by workspace"


@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_hub_events_without_a_workspace_belong_to_the_default_workspace() -> None:
    h = _hub()
    h.publish("fact.upserted", {"n": 1})
    assert [e.payload["n"] for e in asyncio.run(_collect(h, last_seq=0))] == [1]
    assert asyncio.run(_collect(h, last_seq=0, workspace_id="A")) == []


@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_hub_live_events_are_filtered_by_workspace() -> None:
    async def go() -> list[Any]:
        h = _hub()
        task = asyncio.ensure_future(_collect(h, workspace_id="A"))
        await asyncio.sleep(0.01)
        h.publish("fact.upserted", {"n": 1}, workspace_id="B")
        h.publish("fact.upserted", {"n": 2}, workspace_id="A")
        return await task

    assert [e.payload["n"] for e in asyncio.run(go())] == [2], "live follow must filter too"


@pytest.mark.case("AUTH-SSE-WORKSPACE-FILTER")
def test_hub_user_event_is_yielded_only_to_that_user() -> None:
    h = _hub()
    h.publish("fact.upserted", {"n": 1}, workspace_id="A", user_id="u1")
    h.publish("fact.upserted", {"n": 2}, workspace_id="A")

    def seen(**kw: Any) -> list[int]:
        return [e.payload["n"] for e in asyncio.run(_collect(h, last_seq=0, **kw))]

    assert seen(workspace_id="A", user_id="u1") == [1, 2], "the owner gets both"
    assert seen(workspace_id="A", user_id="u2") == [2], "another user gets workspace events only"
    assert seen(workspace_id="A") == [2], "a user-less stream gets workspace events only"
    assert seen(workspace_id="B", user_id="u1") == [], "the same user id in B sees nothing of A"


# ---------- DELETE /memory/users/{id} ----------
@pytest.fixture
def user_of_a(multi: Multi) -> Multi:
    multi.w.add("keyA", [claim("3.12.4")])
    multi.w.add("keyA", [claim("3.10")], day=5, source_type="ops_chat", scope="user", user_id="u1")
    return multi


async def _user_state(driver: Any) -> dict[str, int]:
    f = await rows(driver, "MATCH (f:Fact {scope:'user', user_id:'u1'}) RETURN count(f) AS n")
    e = await rows(driver, "MATCH (e:Episode {user_id:'u1'}) RETURN count(e) AS n")
    return {"facts": f[0]["n"], "episodes": e[0]["n"]}


@pytest.mark.integration
@pytest.mark.case("AUTH-DELETE-USER-KEY-SCOPED")
def test_delete_user_without_a_key_is_401_and_deletes_nothing(
    user_of_a: Multi, run_db: Run
) -> None:
    r = user_of_a.c.delete("/memory/users/u1")
    assert r.status_code == 401, "forgetting a user needs a key"
    assert run_db(_user_state) == {"facts": 1, "episodes": 1}, "nothing may be deleted on a 401"


@pytest.mark.integration
@pytest.mark.case("AUTH-DELETE-USER-KEY-SCOPED")
def test_delete_user_with_another_workspaces_key_deletes_nothing_of_a(
    user_of_a: Multi, run_db: Run
) -> None:
    r = user_of_a.c.delete("/memory/users/u1", headers=key("keyB"))
    assert r.status_code == 200, r.text
    assert r.json() == {"facts": 0, "episodes": 0}, "B's key finds nothing of A's user"
    assert run_db(_user_state) == {"facts": 1, "episodes": 1}, "A's user data is untouched"


@pytest.mark.integration
@pytest.mark.case("AUTH-DELETE-USER-KEY-SCOPED")
def test_delete_user_with_the_owning_workspaces_key_deletes_the_user(
    user_of_a: Multi, run_db: Run
) -> None:
    r = user_of_a.c.delete("/memory/users/u1", headers=key("keyA"))
    assert r.status_code == 200, r.text
    assert r.json() == {"facts": 1, "episodes": 1}, "A's key deletes A's user"
    assert run_db(_user_state) == {"facts": 0, "episodes": 0}
