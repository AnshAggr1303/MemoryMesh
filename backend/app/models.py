"""Every Pydantic model (spec 2B). Datetimes are timezone-aware UTC."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.config import DEFAULT_CONTEXT, DEFAULT_WORKSPACE


class TimeBasis(StrEnum):
    stated = "stated"
    relative = "relative"
    implicit = "implicit"


class Precision(StrEnum):
    day = "day"
    week = "week"
    month = "month"
    year = "year"


class FactStatus(StrEnum):
    current = "current"
    historical = "historical"
    disputed = "disputed"
    rejected = "rejected"
    refined = "refined"
    stale = "stale"


class DecisionType(StrEnum):
    NEW = "NEW"
    COEXIST = "COEXIST"
    DUPLICATE = "DUPLICATE"
    REVIVE = "REVIVE"
    REJECT = "REJECT"
    REFINE = "REFINE"
    DISPUTE = "DISPUTE"
    SUPERSEDE = "SUPERSEDE"
    BACKFILL = "BACKFILL"
    RESOLVE = "RESOLVE"


class Relation(StrEnum):
    same = "same"
    refines = "refines"
    generalizes = "generalizes"
    different = "different"
    compatible = "compatible"
    unclear = "unclear"


class Predicate(BaseModel):
    name: str
    description: str  # shown to the extractor
    cardinality: Literal["single", "multi"]
    value_type: Literal["version", "string", "number", "bool"]
    half_life_days: float | None = None  # None = never decays


class EpisodeIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    source_name: str
    source_type: str  # key into the trust table
    occurred_at: datetime | None = None  # default: now
    user_id: str | None = None
    session_id: str | None = None
    agent_id: str | None = None
    scope: Literal["workspace", "user"] = "workspace"  # where the facts it yields live

    @model_validator(mode="after")
    def _user_scope_needs_user(self) -> "EpisodeIn":
        if self.scope == "user" and not self.user_id:
            raise ValueError("scope=user needs a user_id")
        return self


class Episode(EpisodeIn):
    id: str
    workspace_id: str = DEFAULT_WORKSPACE
    occurred_at: datetime
    ingested_at: datetime
    trust: float
    content_hash: str
    status: Literal["pending", "processing", "done", "failed"] = "pending"


class DependencyRef(BaseModel):
    entity: str
    predicate: str
    value: str | None = None


class Claim(BaseModel):
    subject: str
    predicate: str
    object: str
    context: str = DEFAULT_CONTEXT
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    time_basis: TimeBasis = TimeBasis.implicit
    precision: Precision = Precision.day
    extraction_confidence: float = Field(ge=0, le=1)
    depends_on: list[DependencyRef] = []
    evidence: str  # exact span from the episode text


class Fact(BaseModel):
    id: str
    entity_id: str
    predicate: str
    value: str  # as written: "Python 3.12.4"
    value_norm: str  # normalised: "3.12.4"
    context: str
    valid_from: datetime
    valid_to: datetime | None = None
    precision: Precision
    time_basis: TimeBasis
    recorded_at: datetime
    retracted_at: datetime | None = None
    confidence: float  # stored, no decay
    last_confirmed_at: datetime
    status: FactStatus
    needs_review: bool = False
    pre_review_confidence: float | None = None
    text: str  # embedded + fulltext
    workspace_id: str = DEFAULT_WORKSPACE
    scope: Literal["workspace", "user"] = "workspace"
    user_id: str = ""  # empty for workspace facts, so scope + user_id is a plain equality key


class Decision(BaseModel):
    id: str
    episode_id: str
    type: DecisionType
    rule_id: str  # "R6"
    decided_by: Literal["rule", "llm", "human"]
    reason: str  # human-readable, shown in the UI
    claim: Claim
    new_fact_id: str | None = None
    affected_fact_ids: list[str] = []
    relation: Relation | None = None
    judge: dict[str, Any] | None = None  # raw judge verdict when the LLM was asked
    gap: float | None = None
    created_at: datetime
    seq: int = 0  # orders decisions of one episode: engine 0, R13 and human resolves after


class Plan(BaseModel):
    """Output of the pure engine, input to apply.py."""

    decision: Decision
    create: list[Fact] = []
    update: dict[str, dict[str, Any]] = {}  # fact_id -> fields to SET
    edges: list[tuple[str, str, str]] = []  # (from_id, REL_TYPE, to_id)
    propagate_from: list[str] = []  # base facts whose dependents need review
    rebuild_chain: bool = False  # rebuild SUPERSEDES for this key


class SearchQuery(BaseModel):
    query: str
    as_of: datetime | None = None
    known_at: datetime | None = None  # transaction-time view
    context: str | None = None
    top_k: int = 8
    include_stale: bool = False
    answer: bool = True
    scope: Literal["session", "user", "workspace"] = "user"
    user_id: str | None = None
    session_id: str | None = None


class ParsedQuery(BaseModel):
    entities: list[str]
    predicate: str | None
    intent: Literal["value", "history", "why"]
    as_of: datetime | None
    context: str | None


class EpisodeRef(BaseModel):
    id: str
    source_name: str
    source_type: str
    trust: float
    occurred_at: datetime
    text: str


class ScoredFact(BaseModel):
    fact: Fact
    entity_name: str
    score: float
    effective_confidence: float
    sources: list[EpisodeRef]
    flags: list[Literal["disputed", "needs_review", "implicit_time"]] = []


class Answer(BaseModel):
    answer_value: str | None
    answer_text: str
    citations: list[str]  # fact ids, validated server-side
    caveats: list[str] = []


class SearchResult(BaseModel):
    parsed: ParsedQuery
    as_of: datetime
    facts: list[ScoredFact]
    answer: Answer | None = None
    unknown_entities: list[str] = []  # names the question asks about that no entity matches


class ExplainResult(BaseModel):
    fact: Fact
    effective_confidence: float
    sources: list[EpisodeRef]
    decisions: list[Decision]
    replaced: list[Fact]  # via SUPERSEDES / REFINES
    rivals: list[Fact]  # via CONFLICTS_WITH
    depends_on: list[Fact]
    dependents: list[Fact]


class EpisodeResult(BaseModel):
    """What GET /memory/episodes/{id} and POST /memory/add answer with."""

    id: str
    status: Literal["pending", "processing", "done", "failed"]
    error: str | None = None
    decisions: list[Decision] = []
