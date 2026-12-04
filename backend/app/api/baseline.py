"""POST /baseline/ask: the eval's "RAG with dates" answer, for the Compare button (spec 4.3)."""

import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import require_key
from app.config import get_settings

# eval/ is not part of the app package; the baseline is reused, not copied, so the two cannot drift.
_EVAL = str(Path(__file__).resolve().parents[3] / "eval")
if _EVAL not in sys.path:
    sys.path.insert(0, _EVAL)

from baseline_rag import BaselineRunner  # type: ignore[import-not-found]  # noqa: E402
from config import EvalConfig  # type: ignore[import-not-found]  # noqa: E402

router = APIRouter(prefix="/baseline", dependencies=[Depends(require_key)])


@lru_cache(maxsize=1)
def shared_config() -> Any:
    """The one EvalConfig, built the way the eval harness builds it."""
    return EvalConfig.from_settings(get_settings())


class _Embedder:
    """Adapts the app's two embed callables to the object the baseline expects."""

    def __init__(self, document: Any, query: Any) -> None:
        self.embed_document, self.embed_query = document, query


class AskIn(BaseModel):
    query: str


@router.post("/ask")
async def ask(body: AskIn, request: Request) -> dict[str, Any]:
    state = request.app.state
    if state.llm is None or state.embed is None or state.embed_query is None:
        raise HTTPException(503, "Baseline needs an LLM client and an embedder")
    runner = BaselineRunner(shared_config(), state.llm, _Embedder(state.embed, state.embed_query))
    try:
        outcome = await runner.ask({"question": body.query})
    except Exception as exc:  # the provider failed; the console shows a message, not a trace
        raise HTTPException(502, "Baseline failed: the model provider returned an error") from exc
    return {
        "answer_value": outcome.value,
        "citations": outcome.citations,
        "snippets": [
            {
                "id": e.id,
                "source_name": e.source_name,
                "source_type": e.source_type,
                "trust": e.trust,
                "occurred_at": e.occurred_at.isoformat(),
                "text": e.text,
            }
            for e in runner.last_snippets
        ],
    }
