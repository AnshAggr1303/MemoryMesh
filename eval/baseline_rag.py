"""RAG with dates (spec 1.7): the baseline is given everything MemoryMesh has except the memory.

Same episodes, same embedder, same model and answer prompt template; only the context block
differs: the top-k episodes by cosine, each with its date and trust, with no time filtering and
no conflict logic. The LLM has to reason about time itself, which is what the eval measures.
"""

import math
from datetime import UTC, datetime
from typing import Any

import config as _config  # noqa: F401  (puts backend on sys.path)
from scoring import Outcome

from app.llm.prompts import answer_schema
from app.seed import load_timeline


def _cosine(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


def _asked_as_of(question: dict[str, Any], now: datetime) -> datetime:
    if question.get("as_of"):
        return datetime.fromisoformat(str(question["as_of"])).replace(tzinfo=UTC)
    return now


class BaselineRunner:
    def __init__(self, config: Any, client: Any, embedder: Any, episodes: list[Any] | None = None):
        # The very object MemoryMesh embeds with, so the comparison stays fair.
        self.config, self.client, self.embedder = config, client, embedder
        self.episodes = episodes if episodes is not None else load_timeline()
        self._vectors: dict[str, list[float]] = {}
        self.last_snippets: list[Any] = []  # episodes the latest ask put in the prompt

    async def _episode_vector(self, episode: Any) -> list[float]:
        if episode.id not in self._vectors:  # once per episode, then reused
            self._vectors[episode.id] = await self.embedder.embed_document(episode.text)
        return self._vectors[episode.id]

    async def ask(self, question: dict[str, Any]) -> Outcome:
        cfg = self.config  # read on every ask: the config is shared and may change
        qvec = await self.embedder.embed_query(question["question"])
        scored = []
        for ep in self.episodes:
            scored.append((_cosine(qvec, await self._episode_vector(ep)), ep))
        top = [ep for _, ep in sorted(scored, key=lambda t: -t[0])[: cfg.top_k]]
        self.last_snippets = top
        block = "\n".join(
            f"[F{i}] {e.source_name} · {e.source_type} · trust {e.trust:.2f} · "
            f'{e.occurred_at:%Y-%m-%d}\n     "{e.text}"'
            for i, e in enumerate(top, start=1)
        )
        prompt = cfg.build_prompt(question["question"], _asked_as_of(question, cfg.now), block)
        raw = await self.client.generate_json(cfg.system_prompt, prompt, answer_schema())
        value = raw.get("answer_value") if isinstance(raw, dict) else None
        cited = raw.get("citations") if isinstance(raw, dict) else None
        citations: list[str] = []
        for c in cited if isinstance(cited, list) else []:
            n = int(c[1:]) if isinstance(c, str) and c[:1] == "F" and c[1:].isdigit() else 0
            if 1 <= n <= len(top) and top[n - 1].id not in citations:
                citations.append(top[n - 1].id)
        return Outcome(
            value=value if isinstance(value, str) else None, caveats=[], citations=citations
        )
