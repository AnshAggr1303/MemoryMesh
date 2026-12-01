"""The real value judge: asks the model how two string values relate (spec 2D)."""

from typing import Any

from app.llm.prompts import VALUE_RELATION_SYSTEM, build_judge_user, judge_schema
from app.models import Predicate
from app.write.extract import JsonClient


class LLMJudge:
    """Returns the model's raw verdict; relation() decides what a doubtful one means."""

    def __init__(self, client: JsonClient) -> None:
        self._client = client

    async def __call__(self, predicate: Predicate, old: str, new: str) -> dict[str, Any]:
        return await self._client.generate_json(
            VALUE_RELATION_SYSTEM, build_judge_user(predicate, old, new), judge_schema()
        )
