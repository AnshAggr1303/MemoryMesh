"""One config object shared by both systems under test (spec 1.7).

MemoryMesh and the baseline are handed the very same EvalConfig, and read their model settings,
retrieval depth, prompts and "today" from it on every question, so a change here changes both.
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "backend", ROOT / "backend" / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from app.config import THRESHOLDS, Settings  # noqa: E402
from app.llm.prompts import ANSWER_SYSTEM, build_answer_prompt  # noqa: E402

EVAL_NOW = datetime(2026, 4, 1, tzinfo=UTC)  # a fixed "today": reruns must build identical prompts


@dataclass
class EvalConfig:
    llm_model: str
    embed_model: str
    temperature: float
    top_k: int = 8  # facts for MemoryMesh, episodes for the baseline (spec 1.7)
    now: datetime = EVAL_NOW
    system_prompt: str = ANSWER_SYSTEM
    build_prompt: Callable[..., str] = field(default=build_answer_prompt)

    @classmethod
    def from_settings(cls, settings: Settings) -> "EvalConfig":
        return cls(
            llm_model=settings.llm_model,
            embed_model=settings.embed_model,
            temperature=THRESHOLDS.LLM_TEMPERATURE,
        )
