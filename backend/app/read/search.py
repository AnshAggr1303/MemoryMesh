"""Question -> ranked facts (spec 2F): parse, three lists, fuse, expand, filter, rank."""

import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from neo4j import AsyncDriver

from app.config import DEFAULT_WORKSPACE, THRESHOLDS, Thresholds
from app.graph import lookup, queries, repo
from app.graph.convert import as_utc, to_native
from app.models import EpisodeRef, Fact, ParsedQuery, SearchQuery, SearchResult
from app.read import guard
from app.read.parse import parse_query
from app.read.rank import Candidate, drop_shadowed_globals, fuse, rank
from app.registry import Registry
from app.write.extract import JsonClient
from app.write.resolve import cosine, is_same_entity, normalise_name

log = logging.getLogger("app.read.search")
Embed = Callable[[str], Awaitable[list[float]]]


def _lucene(question: str) -> str | None:
    """Only word characters survive, so '?', ':' or quotes in a question can't break the query."""
    terms = re.findall(r"\w+", question.lower())
    return " OR ".join(dict.fromkeys(terms)) or None


async def _ids(driver: AsyncDriver, query: str, ws: str, **params: Any) -> list[str]:
    records = await repo.execute(driver, query, ws, **params)
    return [r["id"] for r in records]


async def _index_ids(
    driver: AsyncDriver, query: str, ws: str, cfg: Thresholds, **params: Any
) -> list[str]:
    records = await lookup.widened(driver, query, ws, cfg.RETRIEVE_K, cfg, **params)
    return [r["id"] for r in records][: cfg.RETRIEVE_K]


async def search(
    driver: AsyncDriver,
    registry: Registry,
    q: SearchQuery,
    now: datetime,
    embed: Embed | None = None,
    embed_query: Embed | None = None,
    client: JsonClient | None = None,
    cfg: Thresholds = THRESHOLDS,
    workspace_id: str = DEFAULT_WORKSPACE,
) -> SearchResult:
    ws = workspace_id
    names = await repo.execute(driver, queries.ENTITY_NAMES, ws)
    parsed = await parse_query(q, client, [r["name"] for r in names], registry, now)
    # Explicit request fields beat the parser's guesses (the UI slider sends as_of).
    # A naive datetime would not compare with Neo4j's zoned ones: treat it as UTC.
    as_of = as_utc(q.as_of or parsed.as_of or now)
    known_at = as_utc(q.known_at) if q.known_at else None
    context = q.context or parsed.context
    parsed = ParsedQuery(**{**parsed.model_dump(), "as_of": as_of, "context": context})

    lists: dict[str, list[str]] = {}
    question_embed = embed_query or embed  # questions use the query prompt, names the document one
    if question_embed is not None:
        try:
            qvec = await question_embed(q.query)
            lists["vector"] = await _index_ids(driver, queries.VECTOR_FACTS, ws, cfg, qvec=qvec)
        except Exception as exc:  # no vector hits is a weaker search, not a failed one
            log.warning("vector retrieval skipped: %s", exc)
    if (text := _lucene(q.query)) is not None:
        lists["text"] = await _index_ids(driver, queries.TEXT_FACTS, ws, cfg, q=text)
    if parsed.entities:
        lists["entity"] = await _ids(
            driver,
            queries.ENTITY_FACTS,
            ws,
            names=[normalise_name(e) for e in parsed.entities],
            predicate=parsed.predicate,
        )
    elif parsed.predicate is not None:
        lists["entity"] = await _ids(
            driver, queries.PREDICATE_FACTS, ws, predicate=parsed.predicate
        )
    r = fuse(lists)

    direct = list(r)
    expanded: list[str] = []
    if direct:
        expanded = [
            i
            for i in await _ids(driver, queries.EXPAND_DEPENDS % cfg.EXPAND_HOPS, ws, ids=direct)
            if i not in r
        ]

    statuses = ["current", "historical", "disputed"] + (["stale"] if q.include_stale else [])
    cands: list[Candidate] = []
    if direct or expanded:
        records = await repo.execute(
            driver,
            queries.AS_OF_FILTER,
            ws,
            read_scope=q.scope,
            user_id=q.user_id,
            session_id=q.session_id,
            ids=direct + expanded,
            statuses=statuses,
            as_of=as_of,
            context=context,
            known_at=known_at,
        )
        for row in records:
            cands.append(
                Candidate(
                    fact=Fact(**to_native(row["fact"])),
                    entity_name=row["entity"],
                    sources=[EpisodeRef(**to_native(s)) for s in row["sources"]],
                )
            )
    cands = drop_shadowed_globals(cands, context)
    ranked = rank(cands, r, as_of, registry.predicates, cfg)[: q.top_k]
    aliases = await repo.execute(driver, queries.ENTITY_ALIASES, ws)
    known = [r["name"] for r in names] + [r["alias"] for r in aliases]
    unknown = await _unknown(driver, q.query, known, embed, cfg, ws)
    return SearchResult(
        parsed=parsed, as_of=as_of, facts=ranked, answer=None, unknown_entities=unknown
    )


async def _unknown(
    driver: AsyncDriver,
    question: str,
    known: list[str],
    embed: Embed | None,
    cfg: Thresholds,
    ws: str,
) -> list[str]:
    """Names asked about that match no entity, by name or by embedding (typos still resolve)."""
    out = []
    for name in guard.unmatched(guard.asked_names(question), known):
        if embed is not None:
            try:
                vec = await embed(name)
                near = await lookup.widened(
                    driver, queries.NEAREST_ENTITIES, ws, 3, cfg, embedding=vec
                )
                if any(
                    r["embedding"] is not None
                    and len(r["embedding"]) == len(vec)
                    and is_same_entity(name, str(r["name_norm"]), cosine(vec, r["embedding"]), cfg)
                    for r in near
                ):
                    continue
            except Exception as exc:  # no embedding check: fall back to the name match alone
                log.warning("entity guard embedding check skipped: %s", exc)
        out.append(name)
    return out
