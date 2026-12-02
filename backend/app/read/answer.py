"""Facts -> a cited answer (spec 2F). The model words it; Python decides what may be claimed.

Citations are checked against the facts shown, flags can't be lost to a lazy answer, and with
no context named the prod/global value leads. If the model fails, a plain answer is built from
the top fact, so the demo still works.
"""

import logging
import re
from datetime import datetime
from typing import Any

from app.llm.prompts import ANSWER_SYSTEM, answer_schema, build_answer_user
from app.models import Answer, ScoredFact
from app.write.extract import JsonClient

log = logging.getLogger("app.read.answer")
CONTEXT_LEAD = ("prod", "global")
NO_FACT_TEXT = "No recorded fact answers this question."
_CITATION = re.compile(r"F(\d+)")


def _lead(s: ScoredFact) -> bool:
    return s.fact.context in CONTEXT_LEAD


def order_for_answer(facts: list[ScoredFact], context_named: bool) -> list[ScoredFact]:
    """With no context named, prod/global facts come first; rank order holds inside each group."""
    if context_named:
        return list(facts)
    return [s for s in facts if _lead(s)] + [s for s in facts if not _lead(s)]


def _disputed(s: ScoredFact) -> bool:
    return s.fact.status.value == "disputed" or "disputed" in s.flags


def _needs_review(s: ScoredFact) -> bool:
    return s.fact.needs_review or "needs_review" in s.flags


def _parse(raw: Any, n_facts: int) -> tuple[str | None, str, list[int], list[str]] | None:
    """(value, text, cited 0-based indexes, caveats), or None when the answer can't be trusted."""
    if not isinstance(raw, dict):
        return None
    value, text = raw.get("answer_value"), raw.get("answer_text")
    if not (value is None or isinstance(value, str)) or not isinstance(text, str):
        return None
    cited: list[int] = []
    raw_citations = raw.get("citations")
    for c in raw_citations if isinstance(raw_citations, list) else []:
        m = _CITATION.fullmatch(c) if isinstance(c, str) else None
        if m and 1 <= int(m[1]) <= n_facts and int(m[1]) - 1 not in cited:
            cited.append(int(m[1]) - 1)  # a citation to a fact that wasn't shown is dropped
    if not cited:
        return None  # an answer that cites nothing real is not grounded
    raw_caveats = raw.get("caveats")
    caveats = (
        [c for c in raw_caveats if isinstance(c, str)] if isinstance(raw_caveats, list) else []
    )
    return value, text, cited, caveats


def _fallback(ordered: list[ScoredFact]) -> tuple[str | None, str, list[int], list[str]]:
    top = ordered[0]
    f = top.fact
    text = f"{top.entity_name} {f.predicate} = {f.value} ({f.context}) [F1]"
    return f.value, text, [0], []


def _same(a: str | None, f: ScoredFact) -> bool:
    return a is not None and a.strip().lower() in (f.fact.value.lower(), f.fact.value_norm.lower())


async def answer(
    question: str,
    as_of: datetime,
    facts: list[ScoredFact],
    client: JsonClient | None,
    *,
    context_named: bool = False,
    reasons: dict[str, str] | None = None,
) -> Answer:
    if not facts:
        return Answer(answer_value=None, answer_text=NO_FACT_TEXT, citations=[], caveats=[])
    ordered = order_for_answer(facts, context_named)
    raw: Any = None
    if client is not None:
        try:
            raw = await client.generate_json(
                ANSWER_SYSTEM, build_answer_user(question, as_of, ordered), answer_schema()
            )
        except Exception as exc:  # the model failing must not take the answer down with it
            log.warning("answer model failed, answering from the top fact: %s", exc)
    value, text, cited, caveats = _parse(raw, len(ordered)) or _fallback(ordered)

    # With no context named and several contexts cited, the prod/global value leads and the
    # others are labelled separately.
    if not context_named and len({ordered[i].fact.context for i in cited}) > 1:
        lead_cited = [i for i in cited if _lead(ordered[i])]
        if not lead_cited:
            lead_cited = [next((i for i, s in enumerate(ordered) if _lead(s)), -1)]
            if lead_cited[0] >= 0:
                cited.append(lead_cited[0])
            else:
                lead_cited = []
        if lead_cited and not any(_same(value, ordered[i]) for i in lead_cited):
            value = ordered[lead_cited[0]].fact.value
        for i in cited:
            f = ordered[i].fact
            if not _lead(ordered[i]) and f.context.lower() not in text.lower():
                text += f" Other contexts: {f.context}: {f.value} [F{i + 1}]."

    for i in cited:
        s = ordered[i]
        if _disputed(s) and not any("disputed" in c.lower() for c in caveats):
            caveats.append(
                f"Disputed: {s.fact.value} and its rival values are both recorded; "
                "this one is not settled"
            )
        if _needs_review(s) and not any("may be outdated" in c.lower() for c in caveats):
            why = (reasons or {}).get(s.fact.id, "a fact it depends on changed")
            caveats.append(f"may be outdated: {why}")
    return Answer(
        answer_value=value,
        answer_text=text,
        citations=[ordered[i].fact.id for i in cited],
        caveats=caveats,
    )
