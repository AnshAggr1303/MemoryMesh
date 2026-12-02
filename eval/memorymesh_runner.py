"""MemoryMesh under test: the real POST /memory/search of the app, nothing re-implemented."""

from typing import Any

import config as _config  # noqa: F401  (puts backend on sys.path)
from scoring import Outcome


class MemoryMeshRunner:
    def __init__(self, config: Any, api: Any):
        self.config, self.api = config, api

    async def ask(self, question: dict[str, Any]) -> Outcome:
        body: dict[str, Any] = {"query": question["question"], "top_k": self.config.top_k}
        if question.get("as_of"):
            body["as_of"] = f"{question['as_of']}T00:00:00+00:00"
        response = self.api.post("/memory/search", json=body)
        if response.status_code != 200:
            raise RuntimeError(f"search failed: {response.status_code} {response.text}")
        answer = response.json().get("answer") or {}
        return Outcome(
            value=answer.get("answer_value"),
            caveats=list(answer.get("caveats") or []),
            citations=list(answer.get("citations") or []),
        )
