"""Task 4.3: the fair "RAG with dates" baseline and its tie to MemoryMesh (spec 1.7).

Only the memory layer may differ between the two systems. Everything is offline: a fake answer
client, the hash embedder, and a fake API in place of POST /memory/search.
"""

import re
from datetime import UTC, datetime
from typing import Any

import evalpath  # noqa: F401
import pytest
from baseline_rag import BaselineRunner  # type: ignore[import-not-found]
from config import EvalConfig  # type: ignore[import-not-found]
from eval_helpers import NOW, cosine_order, episodes, eval_config, question, reply
from memorymesh_runner import MemoryMeshRunner  # type: ignore[import-not-found]

from app.config import THRESHOLDS, Settings
from app.llm.prompts import ANSWER_SYSTEM, build_answer_prompt, build_answer_user
from factories import episode, scored, utc
from fakes import FakeJsonClient, HashEmbedder

FACT_LINE = re.compile(r"^\[F\d+\] ", re.MULTILINE)


class _Resp:
    status_code = 200
    text = ""

    def __init__(self, body: dict[str, Any]) -> None:
        self._body = body

    def json(self) -> dict[str, Any]:
        return self._body


class FakeApi:
    """Records POST /memory/search requests; answers with a canned SearchResult."""

    def __init__(self, value: str | None = "3.12.4", caveats: list[str] | None = None) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.value, self.caveats = value, caveats or []

    def post(self, url: str, json: dict[str, Any] | None = None, **kw: Any) -> _Resp:
        self.requests.append((url, json or {}))
        return _Resp(
            {
                "parsed": {
                    "entities": [],
                    "predicate": None,
                    "intent": "value",
                    "as_of": None,
                    "context": None,
                },  # fmt: skip
                "as_of": NOW.isoformat(),
                "facts": [],
                "answer": {
                    "answer_value": self.value,
                    "answer_text": "text [F1]",
                    "citations": ["fact-1"],
                    "caveats": self.caveats,
                },
            }
        )


def _baseline(cfg: Any, eps: list[Any], client: Any = None, embed: Any = None) -> Any:
    return BaselineRunner(
        cfg, client or FakeJsonClient(reply()), embed or HashEmbedder(), episodes=eps
    )


def _prompt(client: FakeJsonClient, call: int = 0) -> str:
    return client.calls[call][1]


def _facts_block(prompt: str) -> str:
    m = re.search(r"(?s)FACTS\n(.*?)\n\nRules:", prompt)
    assert m, "the prompt has no FACTS block"
    return m.group(1)


# ---------- EVAL-FAIR-BASELINE-SHARED-CONFIG ----------


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
def test_both_runners_hold_the_very_same_config_object() -> None:
    cfg = eval_config()
    assert _baseline(cfg, episodes(2)).config is cfg
    assert MemoryMeshRunner(cfg, FakeApi()).config is cfg, "a copy of the config could drift"


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
def test_baseline_uses_the_client_and_embedder_objects_it_was_given() -> None:
    client, embed = FakeJsonClient(reply()), HashEmbedder()
    runner = BaselineRunner(eval_config(), client, embed, episodes=episodes(2))
    assert runner.client is client and runner.embedder is embed, (
        "same client/embedder as MemoryMesh"
    )


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
async def test_mutating_config_top_k_changes_what_the_baseline_retrieves() -> None:
    cfg, client = eval_config(), FakeJsonClient(reply())
    runner = _baseline(cfg, episodes(10), client)
    await runner.ask(question())
    cfg.top_k = 3
    await runner.ask(question())
    shown = [len(FACT_LINE.findall(_prompt(client, i))) for i in (0, 1)]
    assert shown == [8, 3], "the baseline must read top_k from the shared config on every ask"


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
def test_mutating_config_top_k_changes_the_memorymesh_search_top_k() -> None:
    cfg, api = eval_config(), FakeApi()
    runner = MemoryMeshRunner(cfg, api)
    import asyncio

    asyncio.run(runner.ask(question()))
    cfg.top_k = 3
    asyncio.run(runner.ask(question()))
    assert [body["top_k"] for _, body in api.requests] == [8, 3]


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
async def test_the_system_prompt_sent_to_the_model_comes_from_the_config() -> None:
    cfg, client = eval_config(), FakeJsonClient(reply())
    cfg.system_prompt = "CUSTOM SYSTEM PROMPT"
    await _baseline(cfg, episodes(2), client).ask(question())
    assert client.calls[0][0] == "CUSTOM SYSTEM PROMPT"


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
async def test_the_prompt_builder_comes_from_the_config_and_gets_question_date_and_block() -> None:
    seen: list[tuple[str, datetime, str]] = []

    def build(q: str, as_of: datetime, block: str) -> str:
        seen.append((q, as_of, block))
        return "BUILT|" + q

    cfg, client = eval_config(), FakeJsonClient(reply())
    cfg.build_prompt = build
    runner = _baseline(cfg, episodes(2), client)
    await runner.ask(question(text="Q-current"))
    await runner.ask(question(text="Q-asof", as_of="2026-02-17"))
    assert [c[1] for c in client.calls] == ["BUILT|Q-current", "BUILT|Q-asof"]
    assert [s[1] for s in seen] == [cfg.now, utc(2026, 2, 17)], (
        "a current question is asked as of config.now, an as-of question as of its date"
    )
    assert "[F1]" in seen[0][2], "the builder receives the rendered FACTS block"


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
def test_default_config_uses_the_apps_own_answer_prompts_and_the_fixed_now() -> None:
    cfg = eval_config()
    assert cfg.system_prompt is ANSWER_SYSTEM
    assert cfg.build_prompt is build_answer_prompt
    assert cfg.top_k == 8 and cfg.now == datetime(2026, 4, 1, tzinfo=UTC)


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
def test_config_from_settings_takes_models_and_temperature_from_the_app() -> None:
    s = Settings(llm_model="m-llm", embed_model="m-embed", gemini_api_key=None)
    cfg = EvalConfig.from_settings(s)
    assert (cfg.llm_model, cfg.embed_model) == ("m-llm", "m-embed")
    assert cfg.temperature == THRESHOLDS.LLM_TEMPERATURE == 0.0


# ---------- EVAL-BASELINE-SAME-PROMPT ----------


def _without_facts(prompt: str) -> str:
    return re.sub(r"(?s)(?<=FACTS\n).*?(?=\n\nRules:)", "<FACTS>", prompt)


@pytest.mark.case("EVAL-BASELINE-SAME-PROMPT")
@pytest.mark.parametrize(
    ("q", "as_of"),
    [
        (question(text="What Python version does payments-api run in prod?"), NOW),
        (
            question(
                "q3",
                "as-of",
                "3.11",
                text="What Python did payments-api prod run on 17 Feb 2026?",
                as_of="2026-02-17",
            ),
            utc(2026, 2, 17),
        ),
    ],
)
async def test_baseline_and_memorymesh_prompts_differ_only_in_the_facts_block(
    q: dict[str, Any], as_of: datetime
) -> None:
    client = FakeJsonClient(reply())
    await _baseline(eval_config(), episodes(3), client).ask(q)
    mm_prompt = build_answer_user(q["question"], as_of, [scored()])  # what MemoryMesh sends
    baseline_prompt = _prompt(client)
    assert _without_facts(baseline_prompt) == _without_facts(mm_prompt), (
        "template, question and as-of date must be identical; only the FACTS block may differ"
    )
    assert _facts_block(baseline_prompt) != _facts_block(mm_prompt), "the context is the difference"


@pytest.mark.case("EVAL-BASELINE-SAME-PROMPT")
async def test_baseline_and_memorymesh_use_the_same_system_prompt_and_schema() -> None:
    from app.llm.prompts import answer_schema

    client = FakeJsonClient(reply())
    await _baseline(eval_config(), episodes(2), client).ask(question())
    system, _, schema = client.calls[0]
    assert system == ANSWER_SYSTEM, "the answer system prompt is the one MemoryMesh sends"
    assert schema == answer_schema(), "the same JSON schema (answer_value, citations, caveats)"


# ---------- EVAL-BASELINE-RETRIEVAL ----------

PY_EPISODES = [
    episode(id="E1", text="payments-api runs Python 3.10 in prod.", source_name="payments-runbook",
            source_type="runbook", occurred_at=utc(2026, 1, 5), trust=0.9, content_hash="h1"),
    episode(id="E3", text="Upgraded payments-api prod to Python 3.12 today.", source_name="deploy-bot",  # noqa: E501
            source_type="deploy_log", occurred_at=utc(2026, 3, 2), trust=0.95, content_hash="h3"),
    episode(id="E5", text="payments-api staging runs Python 3.13.", source_name="deploy-bot",
            source_type="deploy_log", occurred_at=utc(2026, 3, 5), trust=0.95, content_hash="h5"),
]  # fmt: skip
Q_PY = "What Python does payments-api run in prod?"


@pytest.mark.case("EVAL-BASELINE-RETRIEVAL")
async def test_baseline_shows_the_top_k_episodes_by_cosine_best_first() -> None:
    eps = PY_EPISODES + episodes(7)
    cfg, client = eval_config(), FakeJsonClient(reply(citations=["F1", "F2", "F3"]))
    cfg.top_k = 3
    out = await _baseline(cfg, eps, client).ask(question(text=Q_PY))
    want = (await cosine_order({e.id: e.text for e in eps}, Q_PY))[:3]
    assert set(want) == {"E1", "E3", "E5"}, "test setup: the Python episodes are the closest"
    assert out.citations == want, "F1..F3 are the three nearest episodes, nearest first"
    texts = _facts_block(_prompt(client))
    assert all(f'"{e.text}"' in texts for e in PY_EPISODES) and "lunch menu" not in texts


@pytest.mark.case("EVAL-BASELINE-RETRIEVAL")
async def test_each_episode_is_shown_with_source_type_trust_and_date_then_its_text() -> None:
    client = FakeJsonClient(reply())
    cfg = eval_config()
    cfg.top_k = 1
    await _baseline(cfg, PY_EPISODES, client).ask(question(text="Python 3.10 in prod payments-api"))
    assert _facts_block(_prompt(client)) == (
        "[F1] payments-runbook · runbook · trust 0.90 · 2026-01-05\n"
        '     "payments-api runs Python 3.10 in prod."'
    )


@pytest.mark.case("EVAL-BASELINE-RETRIEVAL")
async def test_baseline_does_no_time_filtering_for_an_as_of_question() -> None:
    client = FakeJsonClient(reply())
    q = question("q12", "as-of", "3.10", text=Q_PY, as_of="2026-01-10")
    await _baseline(eval_config(), PY_EPISODES, client).ask(q)
    block = _facts_block(_prompt(client))
    assert "2026-03-02" in block and "2026-03-05" in block, (
        "episodes after the asked date must still be shown: the LLM has to reason about time"
    )


@pytest.mark.case("EVAL-BASELINE-RETRIEVAL")
async def test_baseline_has_no_conflict_logic_old_and_new_values_are_both_shown() -> None:
    client = FakeJsonClient(reply())
    await _baseline(eval_config(), PY_EPISODES, client).ask(question(text=Q_PY))
    block = _facts_block(_prompt(client))
    assert "Python 3.10" in block and "Python 3.12" in block, "nothing is superseded or dropped"


@pytest.mark.case("EVAL-BASELINE-RETRIEVAL")
async def test_outcome_has_the_model_value_no_caveats_and_cited_episode_ids() -> None:
    client = FakeJsonClient(reply("3.12", citations=["F2", "F9"], caveats=["model caveat"]))
    cfg = eval_config()
    cfg.top_k = 3
    out = await _baseline(cfg, PY_EPISODES, client).ask(question(text=Q_PY))
    order = await cosine_order({e.id: e.text for e in PY_EPISODES}, Q_PY)
    assert out.value == "3.12"
    assert out.caveats == [], (
        "the baseline has no caveat logic: nothing is claimed beyond the value"
    )
    assert out.citations == [order[1]], (
        "F2 maps to the 2nd shown episode; the unshown F9 is dropped"
    )


@pytest.mark.case("EVAL-BASELINE-RETRIEVAL")
async def test_each_episode_is_embedded_once_and_each_question_once() -> None:
    emb = HashEmbedder()
    runner = _baseline(eval_config(), PY_EPISODES, embed=emb)
    await runner.ask(question("a", text="first question about python"))
    await runner.ask(question("b", text="second question about postgres"))
    for e in PY_EPISODES:
        assert emb.calls.count(e.text) == 1, "episode vectors are computed once and reused"
    assert emb.calls.count("first question about python") == 1
    assert len(emb.calls) == len(PY_EPISODES) + 2


@pytest.mark.case("EVAL-BASELINE-RETRIEVAL")
def test_baseline_defaults_to_the_seed_episodes() -> None:
    runner = BaselineRunner(eval_config(), FakeJsonClient(reply()), HashEmbedder())
    from app.seed import load_timeline

    assert [e.id for e in runner.episodes] == [e.id for e in load_timeline()]


# ---------- MemoryMeshRunner request and outcome ----------


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
async def test_memorymesh_runner_posts_the_question_with_its_date_and_the_shared_top_k() -> None:
    api = FakeApi()
    runner = MemoryMeshRunner(eval_config(), api)
    await runner.ask(question("q3", "as-of", "3.11", text="Q3 text", as_of="2026-02-17"))
    await runner.ask(question("q1", text="Q1 text"))
    (url3, b3), (url1, b1) = api.requests
    assert url3 == url1 == "/memory/search"
    assert (b3["query"], b3["top_k"]) == ("Q3 text", 8)
    assert datetime.fromisoformat(b3["as_of"]) == utc(2026, 2, 17)
    assert b1.get("as_of") is None, "a current question is asked at the app's clock (the eval now)"


@pytest.mark.case("EVAL-FAIR-BASELINE-SHARED-CONFIG")
async def test_memorymesh_runner_returns_the_answer_value_caveats_and_fact_citations() -> None:
    api = FakeApi("foo", ["may be outdated: payments-api runs_python 3.12.4 (current)"])
    out = await MemoryMeshRunner(eval_config(), api).ask(question())
    assert out.value == "foo"
    assert out.caveats == ["may be outdated: payments-api runs_python 3.12.4 (current)"]
    assert out.citations == ["fact-1"]
