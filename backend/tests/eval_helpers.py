"""Small builders and fakes for the eval tests (task 4.3). Import after `evalpath`.

Kept apart from factories.py so the other tests never import the eval modules.
"""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import evalpath  # noqa: F401  (side effect: <repo>/eval on sys.path)
import yaml
from evalpath import QUESTIONS_FILE

from factories import episode, utc
from fakes import HashEmbedder

OK, BAD, WARN = "✅", "❌", "⚠️"
CATEGORIES = ["current", "as-of", "context", "conflict", "dependency"]
NOW = utc(2026, 4, 1)
PY_PROD = "payments-api/runs_python/prod"


def seed_questions() -> list[dict[str, Any]]:
    loaded: list[dict[str, Any]] = yaml.safe_load(QUESTIONS_FILE.read_text())["questions"]
    return loaded


def question(
    qid: str = "q1",
    category: str = "current",
    expected_value: str | None = "3.12.4",
    key: str = PY_PROD,
    text: str = "What Python version does payments-api run in prod?",
    as_of: str | None = None,
    **kw: Any,
) -> dict[str, Any]:
    q: dict[str, Any] = {
        "id": qid,
        "type": "as_of" if as_of else "current",
        "category": category,
        "question": text,
        "expected_value": expected_value,
        "key": key,
    }
    if as_of:
        q["as_of"] = as_of
    return {**q, **kw}


def eval_config(**kw: Any) -> Any:
    from config import EvalConfig

    return EvalConfig(llm_model="test-llm", embed_model="test-embed", temperature=0.0, **kw)


def reply(
    value: str | None = "3.12.4",
    citations: list[str] | None = None,
    caveats: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "answer_value": value,
        "answer_text": f"answer {value} [F1]",
        "citations": ["F1"] if citations is None else citations,
        "caveats": caveats or [],
    }


def episodes(n: int, start_day: int = 1) -> list[Any]:
    """n distinct episodes, unrelated to Python, one per day from 2026-03-<start_day>."""
    return [
        episode(
            id=f"x{i}",
            text=f"lunch menu number {i} pasta salad dessert",
            source_name=f"cafeteria-{i}",
            source_type="chat",
            occurred_at=utc(2026, 3, start_day + i),
            content_hash=f"h{i}",
        )
        for i in range(n)
    ]


async def cosine_order(texts: dict[str, str], query: str) -> list[str]:
    """Ids by cosine to the query under the offline embedder (vectors are unit length)."""
    emb = HashEmbedder()
    q = await emb(query)
    scored = []
    for k, t in texts.items():
        v = await emb(t)
        scored.append((sum(a * b for a, b in zip(q, v, strict=True)), k))
    return [k for _, k in sorted(scored, reverse=True)]


class CountingTransport:
    """A Transport (app.llm.client) that answers offline and counts every call.

    Answer prompts get the value of the first fact line ("[F1] ... = 3.12.4 · ...") when there is
    one, else null; parser prompts get an empty parse. `fail_on` makes calls whose text contains
    it fail with a non-retryable error (the client turns that into an LLMError at once).
    """

    def __init__(self, fail_on: str | None = None) -> None:
        self.generate_calls = 0
        self.embed_calls = 0
        self.fail_on = fail_on
        self._emb = HashEmbedder()

    @property
    def calls(self) -> int:
        return self.generate_calls + self.embed_calls

    async def generate(
        self, *, model: str, system: str, user: str, schema: dict[str, Any], temperature: float
    ) -> str:
        self.generate_calls += 1
        if self.fail_on and self.fail_on in user:
            raise RuntimeError("transport down for this question")
        props = schema.get("properties", {})
        if "intent" in props:
            return json.dumps(
                {
                    "entities": [],
                    "predicate": None,
                    "intent": "value",
                    "as_of": None,
                    "context": None,
                }
            )
        value = None
        for line in user.splitlines():
            if line.startswith("[F1] ") and " = " in line:
                value = line.split(" = ", 1)[1].split(" · ", 1)[0]
        return json.dumps(reply(value))

    async def embed(self, *, model: str, text: str, dim: int) -> list[float]:
        self.embed_calls += 1
        if self.fail_on and self.fail_on in text:
            raise RuntimeError("transport down for this question")
        return await self._emb(text)


class CallRunner:
    """A system under test: `fn(question, attempt_number)` decides the outcome or raises."""

    def __init__(self, fn: Callable[[dict[str, Any], int], Awaitable[Any]]) -> None:
        self.fn = fn
        self.attempts: dict[str, int] = {}
        self.order: list[str] = []

    async def ask(self, q: dict[str, Any]) -> Any:
        n = self.attempts[q["id"]] = self.attempts.get(q["id"], 0) + 1
        self.order.append(q["id"])
        return await self.fn(q, n)


def answering(value: str | None) -> CallRunner:
    from scoring import Outcome

    async def fn(q: dict[str, Any], n: int) -> Any:
        return Outcome(value=value)

    return CallRunner(fn)
