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
from app.read.guard import no_information
from app.write.extract import JsonClient
from app.write.resolve import normalise_name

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
    asked_entities: list[str] | None = None,
    unknown_entities: list[str] | None = None,
) -> Answer:
    if unknown_entities:  # never answer from another service
        return Answer(
            answer_value=None,
            answer_text=no_information(unknown_entities),
            citations=[],
            caveats=[],
        )
    if asked_entities:
        asked = {normalise_name(e) for e in asked_entities}
        facts = [s for s in facts if normalise_name(s.entity_name) in asked]
        if not facts:
            return Answer(
                answer_value=None,
                answer_text=no_information(asked_entities),
                citations=[],
                caveats=[],
            )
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

    if not context_named:
        value, text = _apply_context_rule(ordered, cited, value, text)
    caveats = _caveats(ordered, cited, caveats, reasons or {})
    return Answer(
        answer_value=value,
        answer_text=text,
        citations=[ordered[i].fact.id for i in cited],
        caveats=caveats,
    )


def _key(s: ScoredFact) -> tuple[str, str]:
    return (s.fact.entity_id, s.fact.predicate)


def _named(text: str, word: str) -> bool:
    """The context shows up as a word ('dev' is not inside 'development')."""
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.I) is not None


def _apply_context_rule(
    ordered: list[ScoredFact], cited: list[int], value: str | None, text: str
) -> tuple[str | None, str]:
    """No context named: for one key cited in several contexts, the prod/global value leads and
    every other context is labelled separately. Only facts of that same key are ever touched."""
    groups: dict[tuple[str, str], list[int]] = {}
    for i in cited:
        groups.setdefault(_key(ordered[i]), []).append(i)
    multi = [k for k, idx in groups.items() if len({ordered[i].fact.context for i in idx}) > 1]
    for key in multi:
        lead = [i for i in groups[key] if _lead(ordered[i])]
        if not lead:
            # Only non-lead contexts were cited: bring in this key's own prod/global fact.
            found = next((i for i, s in enumerate(ordered) if _key(s) == key and _lead(s)), None)
            if found is not None:
                cited.append(found)
                lead = [found]
        # One cited key means one value to enforce; a null answer or several keys is left alone.
        if lead and len(groups) == 1 and value is not None:
            if not any(_same(value, ordered[i]) for i in lead):
                value = ordered[lead[0]].fact.value
        for i in groups[key]:
            f = ordered[i].fact
            if not _lead(ordered[i]) and not _named(text, f.context):
                text += f" Other contexts: {f.context}: {f.value} [F{i + 1}]."
    return value, text


_OUTDATED = "may be outdated"


def _caveats(
    ordered: list[ScoredFact], cited: list[int], model: list[str], reasons: dict[str, str]
) -> list[str]:
    """The model's caveats, corrected: flags are decided by the facts, never by the wording."""
    used = [ordered[i] for i in cited]
    caveats = list(model)
    review = [s for s in used if _needs_review(s)]
    if not review:
        caveats = [c for c in caveats if _OUTDATED not in c.lower()]  # nothing to be outdated
    elif any(
        s.fact.id in reasons and reasons[s.fact.id].lower() not in " ".join(caveats).lower()
        for s in review
    ):
        # The model rarely knows which dependency changed; the graph does.
        caveats = [c for c in caveats if _OUTDATED not in c.lower()]
    disputed = [s for s in used if _disputed(s)]
    for s in disputed:
        value = s.fact.value.lower()
        # One disputed fact: any "disputed" caveat covers it. Several: each must be named.
        covered = any(
            "disputed" in c.lower() and (len(disputed) == 1 or value in c.lower()) for c in caveats
        )
        if not covered:
            caveats.append(
                f"Disputed: {s.fact.value} and its rival values are both recorded; "
                "this one is not settled"
            )
    for s in review:
        reason = reasons.get(s.fact.id)
        if reason is None:
            if not any(_OUTDATED in c.lower() for c in caveats):
                caveats.append(f"{_OUTDATED}: a fact it depends on changed")
        elif reason.lower() not in " ".join(caveats).lower():
            caveats.append(f"{_OUTDATED}: {reason}")
    return caveats
