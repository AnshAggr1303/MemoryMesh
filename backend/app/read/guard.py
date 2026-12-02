"""Entity guard (spec 2F): pure helpers so a question never gets another service's value."""

import re

from app.write.resolve import normalise_name

# Service names are slugs ("billing-api"); starting with a letter keeps ISO dates out.
_SLUG = re.compile(r"(?<![\w-])[a-z][a-z0-9]*(?:-[a-z0-9]+)+(?![\w-])")


def asked_names(question: str) -> list[str]:
    """Slug-like names in the question, lowercased, de-duplicated, in order."""
    return list(dict.fromkeys(_SLUG.findall(question.lower())))


def unmatched(names: list[str], known: list[str]) -> list[str]:
    """Names that no known entity matches by normalised name."""
    known_norm = {normalise_name(k) for k in known}
    return [n for n in names if normalise_name(n) not in known_norm]


def no_information(entities: list[str]) -> str:
    return f"There is no information about {', '.join(entities)}."
