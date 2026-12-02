"""Question -> ParsedQuery (spec 2F): the LLM guesses, Python validates, a regex backs it up.

The demo must work when the parser call fails, so every path ends in a usable ParsedQuery.
"""

import calendar
import logging
import re
from datetime import UTC, datetime
from typing import Any

from app.llm.prompts import PARSE_QUERY_SYSTEM, build_parse_user, parse_schema
from app.models import ParsedQuery, SearchQuery
from app.registry import Registry
from app.write.extract import JsonClient
from app.write.resolve import normalise_name

log = logging.getLogger("app.read.parse")
_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DAY_FIRST = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_RE})\b\.?,?\s+(\d{{4}})\b", re.I
)
_MONTH_FIRST = re.compile(
    rf"\b({_MONTH_RE})\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I
)
_MONTH_ONLY = re.compile(
    rf"\b(?:in|during|of|since|by)\s+({_MONTH_RE})\b(?:,?\s+(\d{{4}})\b)?", re.I
)
# A hyphen next to the word means an entity name ("dev-portal"), not an environment.
_NOT_NAME = r"(?<![\w-]){}(?![\w-])"
_CONTEXTS = (
    ("prod", _NOT_NAME.format("(?:prod|production)")),
    ("staging", _NOT_NAME.format("staging")),
    ("dev", _NOT_NAME.format("dev")),
)
_WHY = re.compile(r"\bwhy\b|how do you know|\bsources?\b", re.I)
_HISTORY = re.compile(r"history|how (?:did|has|have) .*chang|all versions|over time", re.I)


def _day(year: int, month: int, day: int) -> datetime | None:
    try:
        return datetime(year, month, day, tzinfo=UTC)
    except ValueError:
        return None


def _as_of(question: str, today: datetime) -> datetime | None:
    if m := _ISO.search(question):
        return _day(int(m[1]), int(m[2]), int(m[3]))
    if m := _DAY_FIRST.search(question):
        return _day(int(m[3]), _MONTHS[m[2].lower()], int(m[1]))
    if m := _MONTH_FIRST.search(question):
        return _day(int(m[3]), _MONTHS[m[1].lower()], int(m[2]))
    if m := _MONTH_ONLY.search(question):
        month = _MONTHS[m[1].lower()]
        if m[2]:  # a stated year is part of the date: never guess another one
            return _day(int(m[2]), month, 15)
        fifteenth = _day(today.year, month, 15)
        # The latest 15th that is not in the future: "in February" asked in December is this year.
        return fifteenth if fifteenth and fifteenth <= today else _day(today.year - 1, month, 15)
    return None


def _predicate(question: str, registry: Registry) -> str | None:
    words = set(re.findall(r"[a-z0-9]+", question.lower()))
    scores = {name: sum(part in words for part in name.split("_")) for name in registry.predicates}
    best = max(scores.values(), default=0)
    top = [n for n, s in scores.items() if s == best]
    return top[0] if best and len(top) == 1 else None  # a tie is a guess: better none


def fallback_parse(
    question: str, known_entities: list[str], registry: Registry, today: datetime
) -> ParsedQuery:
    lowered = question.lower()
    entities = [e for e in known_entities if e.lower() in lowered]
    context = next(
        (c for c, pattern in _CONTEXTS if c in registry.contexts and re.search(pattern, lowered)),
        None,
    )
    intent = "why" if _WHY.search(question) else "history" if _HISTORY.search(question) else "value"
    return ParsedQuery(
        entities=entities,
        predicate=_predicate(question, registry),
        intent=intent,  # type: ignore[arg-type]
        as_of=_as_of(question, today),
        context=context,
    )


def _from_llm(
    answer: Any, question: str, known: list[str], registry: Registry, today: datetime
) -> ParsedQuery:
    """Keep only what Python can verify; a field that fails falls back to the regex's guess."""
    if not isinstance(answer, dict):
        raise ValueError("parser answer is not an object")
    fallback = fallback_parse(question, known, registry, today)
    by_norm = {normalise_name(e): e for e in known}
    raw_entities = answer.get("entities")
    entities = [
        by_norm[normalise_name(e)]
        for e in (raw_entities if isinstance(raw_entities, list) else [])
        if isinstance(e, str) and normalise_name(e) in by_norm
    ]
    predicate = answer.get("predicate")
    context = answer.get("context")
    as_of = fallback.as_of
    if isinstance(answer.get("as_of"), str):
        try:
            as_of = datetime.strptime(answer["as_of"], "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError:
            pass
    intent = answer.get("intent")
    return ParsedQuery(
        entities=entities,
        predicate=predicate if predicate in registry.predicates else None,
        intent=intent if intent in ("value", "history", "why") else "value",
        as_of=as_of,
        context=context if context in registry.contexts else None,
    )


async def parse_query(
    q: SearchQuery,
    client: JsonClient | None,
    known_entities: list[str],
    registry: Registry,
    today: datetime,
) -> ParsedQuery:
    if client is not None:
        try:
            answer = await client.generate_json(
                PARSE_QUERY_SYSTEM,
                build_parse_user(q.query, today, known_entities, registry),
                parse_schema(registry),
            )
            return _from_llm(answer, q.query, known_entities, registry, today)
        except Exception as exc:  # any parser failure must leave the search working
            log.warning("query parser failed, using the regex fallback: %s", exc)
    return fallback_parse(q.query, known_entities, registry, today)
