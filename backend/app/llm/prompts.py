"""Prompts and output schemas for the LLM (spec 2E). Built from the registry, never hard-coded.

Changing any text here changes the cache key of every recorded answer in seed/llm_cache.jsonl,
so re-record (scripts/compare_extraction.py) after editing.
"""

import hashlib
import json
from typing import Any

from app.models import Episode, Predicate
from app.registry import Registry

EXTRACT_SYSTEM = """\
You extract facts about software services from one message for a memory system.
Only use the predicates listed. If the message states no such fact, return an empty list.
Never invent facts, versions or dates. Copy the exact words that support each fact into "evidence".
"""

_USER_TEMPLATE = '''\
Message (from {source_name}, a {source_type}, sent {sent}):
"""{text}"""

Known entities (reuse these names when they match): {known_entities}
Predicates:
{predicate_lines}
Contexts: {contexts}. Use "global" unless the message names an environment.

Time rules:
- If the message states a date, use it. precision = day, month or year as written.
- If it uses a relative time ("today", "last week", "two months ago"), resolve it against
  the sent date {sent}. time_basis = "relative".
- If it states no time, set valid_from = null and time_basis = "implicit".
- Set valid_to only if the message states when the fact stopped being true.

Dependencies:
- Add depends_on only when the message says one fact relies on another
  ("verified on 3.10", "works because", "requires"). Refer to the other fact by entity,
  predicate and value. Never infer a dependency that is not stated.
- Example: "bar-lib passes on billing-worker staging; it needs Postgres 15" is ONE claim:
  subject billing-worker, predicate verified_compatible, object bar-lib, context staging,
  with depends_on (entity billing-worker, predicate runs_postgres, value 15).
  The clause "it needs Postgres 15" only says what that fact relies on, so it is not a fact
  of its own: do NOT also return a claim that billing-worker runs_postgres 15.

Report extraction_confidence < 0.7 if the message is hedged ("I think", "pretty sure", "maybe").
'''


def build_extract_user(ep: Episode, known_entities: list[str], registry: Registry) -> str:
    lines = "\n".join(
        f"- {p.name} ({p.cardinality}, {p.value_type}): {p.description}"
        for p in registry.predicates.values()
    )
    return _USER_TEMPLATE.format(
        source_name=ep.source_name,
        source_type=ep.source_type,
        sent=f"{ep.occurred_at:%Y-%m-%d}",
        text=ep.text,
        known_entities=", ".join(known_entities) if known_entities else "(none yet)",
        predicate_lines=lines,
        contexts=", ".join(registry.contexts),
    )


def extract_schema(registry: Registry) -> dict[str, Any]:
    """The JSON Schema the model must answer with; enums come from the registry."""
    claim: dict[str, Any] = {
        "type": "object",
        "properties": {
            "subject": {"type": "string"},
            "predicate": {"type": "string", "enum": list(registry.predicates)},
            "object": {"type": "string"},
            "context": {"type": "string", "enum": list(registry.contexts)},
            "valid_from": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
            "valid_to": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
            "time_basis": {"type": "string", "enum": ["stated", "relative", "implicit"]},
            "precision": {"type": "string", "enum": ["day", "week", "month", "year"]},
            "extraction_confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "depends_on": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "entity": {"type": "string"},
                        "predicate": {"type": "string"},
                        "value": {"type": ["string", "null"]},
                    },
                    "required": ["entity", "predicate"],
                },
            },
            "evidence": {"type": "string"},
        },
        "required": [
            "subject",
            "predicate",
            "object",
            "context",
            "time_basis",
            "precision",
            "extraction_confidence",
            "evidence",
        ],
    }
    return {
        "type": "object",
        "properties": {"claims": {"type": "array", "items": claim}},
        "required": ["claims"],
    }


def prompt_fingerprint(registry: Registry) -> str:
    """Short id of everything that decides the model's request: it changes whenever the system
    prompt, the user template or the registry-driven schema does (and so does every cache key)."""
    material = (
        EXTRACT_SYSTEM + _USER_TEMPLATE + json.dumps(extract_schema(registry), sort_keys=True)
    )
    return hashlib.sha256(material.encode()).hexdigest()[:8]


VALUE_RELATION_SYSTEM = """\
You compare two values of the same property of the same thing and say how they relate.
You do not decide which one is true. Answer with JSON only.
"""

# The spec's Entity line is left out on purpose: the judge's cache key has no entity (spec 2D).
_JUDGE_USER_TEMPLATE = """\
Property: {predicate} — {description} (value type: {value_type})
Existing value: "{old}"
New value: "{new}"

Pick exactly one relation:
- same: both values mean the same thing ("PG16" vs "Postgres 16")
- refines: the new value is a more specific form of the existing one ("EU" -> "eu-west-1")
- generalizes: the new value is a less specific form of the existing one
- different: both cannot be true of this property at the same time
- compatible: both can be true at the same time (they are not alternatives)
If you are not sure, give a low confidence instead of guessing.
"""


def build_judge_user(predicate: Predicate, old: str, new: str) -> str:
    return _JUDGE_USER_TEMPLATE.format(
        predicate=predicate.name,
        description=predicate.description,
        value_type=predicate.value_type,
        old=old,
        new=new,
    )


def judge_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "relation": {
                "type": "string",
                "enum": ["same", "refines", "generalizes", "different", "compatible"],
            },
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string", "maxLength": 200},
        },
        "required": ["relation", "confidence", "reason"],
    }
