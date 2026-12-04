# MemoryMesh — Implementation spec

Dec 1, 2026 · @Ansh Agrawal

This tab is the HOW for the design on the main tab: fixed rules, exact schemas, Cypher, prompts, tests and a day-by-day plan sized for one Claude Code session per task. The review found one real bug (the intern claim would have superseded 3.12) and six gaps. All are resolved below, and the main tab was updated only where it was wrong.

The main structural change: **the LLM never picks a decision.** It only extracts claims and, when string rules can't tell, says how two values relate (same, refines, generalizes, different, compatible). Every decision is made by a pure Python function, `decide()`, that needs neither a database nor an LLM to test.

**Assumptions** (no questions needed; flip any of these and only the noted module changes):

- One backend process with one consolidation worker by default. Locking still works across processes (2C).
- Gemini key available. Models are set in `.env`: `LLM_MODEL` (default: a Flash model with JSON output) and `EMBED_MODEL=gemini-embedding-001` at `output_dimensionality=768`. Change the model and only `llm/client.py` changes.
- Neo4j 5.x in Docker locally (vector indexes need 5.11+), AuraDB free only for the hosted demo.
- Demo domain: one service entity `payments-api` with environments as contexts (decision 1.2).
- Seed replay runs on a simulated clock: `recorded_at` = the episode's `occurred_at`, so "what did we believe on date X" queries make sense in the demo.

## Part 1 — Design review

### 1.1 Rule order (bug fix)

The trust-gap check must run before any time-based rule; otherwise any later claim, however weak, wins on recency. Below is the corrected, complete order. The engine evaluates a new claim N against the existing facts for the same (entity, predicate). First match wins.

Terms used in the table:

- **same-context set**: existing facts with the same entity, predicate and context, status current, historical or disputed.
- **anchor E**: the fact in that set whose validity window contains N's time `t`. Before the first known change point, there is no anchor and the first fact is called F1.
- **rel(N, E)**: how the values relate, decided by `values.py` (string rules first, LLM judge only if the rules can't tell): same, refines, generalizes, different, compatible, or unclear.
- **gap** = effective confidence of E at N's `occurred_at` (decay applies only if E is still open, see 1.6) minus N's confidence.
- **comparable(t, E)**: the precision windows of `t` and `E.valid_from` don't overlap (see 1.3).

| Rule | Fires when | Effect | Seed case |
| --- | --- | --- | --- |
| R0 NEW | No fact exists for this entity + predicate | Add N as current | E1, E2, E9 |
| R1 COEXIST_CONTEXT | Same-context set empty; facts exist in other contexts | Add N as current; log the coexistence | E5 (staging) |
| R2 COEXIST_MULTI | Multi-valued predicate and no same-context fact relates to N as same, refines or generalizes | Add N as current | Unit test |
| R3 DUPLICATE | rel(N, E) = same for some anchor E | Corroborate E: noisy-OR confidence, add FROM_SOURCE, update last_confirmed_at; move valid_from earlier if N's t is earlier and comparable; then run R13 | E4, E11 |
| R4 GENERALIZE | rel = generalizes (N is less specific than E) | Corroborate E as in R3 | — |
| R5 REVIVE | A rejected same-context fact R has the same value as N, from a different source_name | Combine R and N with noisy-OR, then evaluate the combined claim from R6 down | Unit test |
| R6 REJECT | gap ≥ 0.30 | Store N as rejected, with a REJECTED_BY edge to E | E6 (intern) |
| R7 UNSURE | rel = unclear (judge confidence < 0.70) | Treat as R10 DISPUTE: never overwrite on a guess | — |
| R8 REFINE | rel = refines and t ≥ E.valid_from | New fact inherits E.valid_from; E becomes refined; confidence = noisy-OR(E, N) | E7 (3.12.4) |
| R9 COEXIST_COMPAT | rel = compatible | Add N as current alongside E | — |
| R10 DISPUTE | rel = different and NOT comparable(t, E) | Both become disputed; CONFLICTS_WITH edge | E10 (Postgres) |
| R11 SUPERSEDE | rel = different, E is open, t > E.valid_from and comparable | Close E at t (historical); N becomes current; SUPERSEDES edge | E3 |
| R12 BACKFILL | rel = different and E is closed with t inside it, or t is before F1 | Re-split the timeline (1.6); N is historical | E8 (canary) |
| R13 RESOLVE (post-check) | After any write touching a disputed pair: effective-confidence gap ≥ 0.10 | Winner returns to current or historical; loser becomes rejected | E11 settles E9/E10 |

Why two different gaps: overturning an established fact (R6) needs strong evidence, 0.30. Choosing between two equally new claims (R13) only needs a clear lead, 0.10. Both are tunable in `config.py`.

### 1.2 Context vs entity

**Decision: an entity is the thing (the `payments-api` service); context is a scope on a fact from a fixed list: global, prod, staging, dev.** Separate entities per environment would make context-aware retrieval (a PS requirement) trivial and invisible, and would invite entity resolution to merge "prod" with "prod-server".

- No scope stated in the text → context = global.
- Facts conflict only within the same context. A different context means R1 COEXIST.
- At read time with context c, take facts in c; if a key has none in c, fall back to global. With no context in the query, return all contexts and let the answer label them ("prod: 3.12.4; staging: 3.13").

**Updated seed timeline** (also replaces the table on the main tab). Trust: deploy_log 0.95, runbook 0.90, ops_chat 0.90, health_check 0.90, monitoring 0.85, qa_note 0.80, email 0.80, intern_slack 0.50. Recorded extraction confidence = 1.0, so a new fact's confidence = its source trust.

| # | occurred_at | Source | Text (abridged) | Rule | Result |
| --- | --- | --- | --- | --- | --- |
| E1 | 2026-01-05 | runbook | payments-api runs Python 3.10 in prod | R0 | 3.10 [Jan 5, …) 0.90 |
| E2 | 2026-01-20 | qa_note | foo verified on payments-api prod; relies on Python 3.10 | R0 | verified_compatible = foo, DEPENDS_ON 3.10 |
| E3 | 2026-03-02 | deploy_log | Upgraded payments-api prod to Python 3.12 today | R11 | 3.10 closed at Mar 2; foo needs_review, 0.40 |
| E4 | 2026-03-02 | ops_chat | prod is on 3.12 now | R3 | 3.12 confidence 0.995 |
| E5 | 2026-03-05 | deploy_log | payments-api staging runs Python 3.13 | R1 | staging 3.13, 0.95 |
| E6 | 2026-03-10 | intern_slack | pretty sure prod is still on 3.10 | R6 | rejected (gap 0.44) |
| E7 | 2026-03-12 | health_check | prod reports Python 3.12.4 | R8 | 3.12.4 from Mar 2, 0.9995; 3.12 refined |
| E8 | 2026-04-02 | email | Correction: prod ran 3.11 from Feb 15 to Feb 20 (canary) | R12 | 3.10 / 3.11 / 3.10 split |
| E9 | 2026-03-20 | monitoring | prod runs Postgres 15 | R0 | Postgres 15, 0.85 |
| E10 | 2026-03-20 | ops_chat | prod is on Postgres 16 | R10 | 15 and 16 disputed |
| E11 | 2026-03-22 | deploy_log | Upgraded prod to Postgres 16 on Mar 20 | R3 + R13 | 16: 0.995 current; 15 rejected |

Episodes are replayed in `occurred_at` order, so E8 arrives last and exercises the late-fact path.

### 1.3 Missing valid_from

The extractor returns `valid_from`, an optional `valid_to`, `time_basis` and `precision`. The fallback order:

1. **Stated date** in the text ("on 2026-03-20", "in March 2026") → basis stated; precision as written (day, month or year; a month means the first of the month).
2. **Relative expression** ("today", "last week", "two months ago") → basis relative. The LLM resolves it against `occurred_at`, which the prompt includes. Python's `resolve_relative()` re-computes the common forms and wins whenever it can parse. Precision is day for today, yesterday and "N days ago", week for weeks, month for months.
3. **Nothing stated** → `occurred_at`, basis implicit, precision day. Implicit means "true by this date": the real change may be earlier. The UI shows it as "by Mar 10".

Uncertainty is stored, not guessed away. Each time becomes a window: [valid_from, valid_from + one precision unit). `comparable(a, b)` is true only if the two windows don't overlap. When they overlap, the order is unknown, so R10 DISPUTE fires instead of R11 SUPERSEDE. That's exactly the E9/E10 case: same day, different values.

### 1.4 Recovery paths

Nothing is ever a dead end: a rejected or disputed fact can come back through evidence, and a human can always settle a dispute.

- **Reviving a rejected claim (R5).** Candidate lookup also returns rejected facts, used only for this check. A new claim with the same value (rel = same) from a different `source_name` counts as independent corroboration. The two are combined with noisy-OR, and the combined claim goes through R6 onward as if it had just arrived. Two weak but independent sources can therefore overturn a fact; one source repeating itself can't, because the same source_name isn't independent. Decision type REVIVE, with the inner decision recorded too.
- **Resolving a dispute by evidence (R13).** After any write that touches a disputed fact, compare effective confidences across its CONFLICTS_WITH pair. A gap of 0.10 or more makes the winner current (or historical, if since superseded) and the loser rejected. Decision type RESOLVE, decided_by rule.
- **Resolving by a person.** `POST /memory/resolve {winner_fact_id, reason}` does the same, with decided_by = human and the reason stored. The demo shows it as a button on a disputed pair.
- **Disputes overtaken by time.** If a later claim supersedes the key, R11 closes every open fact in the disputed pair at t. The pair stays disputed in history.

### 1.5 Concurrency

Consolidation is serialised per (entity, predicate) by a write lock inside Neo4j, so correctness doesn't depend on running one worker.

- **Two stages.** Stage A (save the episode, extract, resolve entities) can run in parallel. Stage B (lock, read candidates, `decide()`, apply, propagate) runs as one Neo4j write transaction per claim.
- **The lock.** The first statement of each stage-B transaction is `MERGE (k:FactKey {key: $entity_id + '|' + $predicate}) SET k.touched = timestamp()`. Writing that node takes Neo4j's exclusive lock until commit, so two transactions on the same key queue behind each other, even across processes. Entities are created with MERGE on a unique `(workspace_id, name_norm)` constraint, so a race creates one entity, not two. The driver's `execute_write` retries deadlocks automatically.
- **Ordering.** The queue is FIFO by arrival. One worker by default, so the demo and golden tests are deterministic. `WORKERS=4` is used in one concurrency test to prove the lock.
- **Waiting.** Each episode has a status: pending, processing, done or failed. Ways to wait for it:
  - `GET /memory/episodes/{id}` returns the status and its decisions.
  - `POST /memory/add?wait=true` blocks until done (30 s timeout).
  - `POST /admin/drain` blocks until the queue is empty.
  - In tests, `await worker.drain()`.

### 1.6 Confidence and the re-split

**Stored vs effective.** `Fact.confidence` is stored without decay: trust × extraction confidence (clamped to 0.5–1.0), raised by noisy-OR on each corroboration. Effective confidence is computed when needed, never stored:

```latex
c_{eff}(t) = c \cdot 2^{-(t - t_{confirmed}) / h} \quad \text{only if the fact is open and its predicate has a half-life } h
```

- `t_confirmed` = `last_confirmed_at`, the latest corroborating episode's `occurred_at` (not valid_from).
- **Write time:** the R6 and R13 gaps use c_eff at the new episode's `occurred_at`. A fact nobody has confirmed for months is easier to overturn, which is the point of decay.
- **Read time:** ranking uses c_eff at `as_of` (default now).
- **Closed intervals never decay.** Decay models "it may have changed since"; for a closed interval we already know when it changed.

**Dependents.** When a base fact stops being current (superseded, or rejected by R13), each dependent within 3 DEPENDS_ON hops gets: `pre_review_confidence` saved once, confidence × 0.5, `needs_review = true`. One halving per event per fact. If the new confidence falls below 0.30 (`STALE_FLOOR`), the status becomes stale: hidden from default reads, shown greyed in the UI, returned with `include_stale`. A later corroboration clears needs_review and sets confidence to noisy-OR(pre_review_confidence, new source). A refinement (R8) doesn't propagate, because the base claim is still true.

**Re-split algorithm** for single-valued keys: a key's timeline is a step function, so a value holds until the next change point. For a claim N at time t (optionally with end t_end), in the same context:

1. **t before F1.valid_from** (and comparable): N gets [t, t_end or F1.valid_from), historical.
2. **t inside a closed E = [a, b):** set E.valid_to = t.
   - If N has t_end < b: N gets [t, t_end), and a copy E′ = [t_end, b) with E's value, sources and confidence, linked SPLIT_FROM E.
   - Otherwise N gets [t, b).
   - N is historical either way.
3. **t inside the open interval:** that's R11 SUPERSEDE, not a backfill.
4. **t not comparable with a change point:** that's R10 DISPUTE.

After any timeline change, the key's SUPERSEDES chain is rebuilt from scratch: delete the key's SUPERSEDES edges, then link each consecutive pair (later SUPERSEDES earlier). That's simpler and safer than patching edges. Dependents of a truncated E stay on E and are not penalised again: E was already closed, so nothing about its currency changed.

### 1.7 Fair baseline

The baseline is **RAG with dates**, given every advantage MemoryMesh has except the memory logic. Anything less would invite "you beat a strawman".

| Aspect | Baseline | MemoryMesh |
| --- | --- | --- |
| Input | The same episodes, one chunk per episode (they're short) | Same |
| Embeddings | Same model and dimensions; it reuses the Episode vector index | Fact and Episode indexes |
| Retrieval | Top 8 episodes by cosine similarity | Hybrid, filtered and ranked facts (top 8) |
| Context given to the LLM | Each chunk with its `occurred_at`, source_name and trust | Each fact with validity window, context, confidence, status and flags |
| Answer LLM and prompt | Same model, temperature 0, same prompt template; only the context block differs | Same |
| Output | The same JSON: answer_value, answer_text, citations | Same |
| Scoring | Same scorer, applied to answer_value | Same |

The baseline gets dates and trust, so it could in principle reason about time. The eval measures whether it actually does.

### 1.8 Other gaps found

- **Value normalisation.** "Python 3.12" vs "3.12" vs "v3.12". Each predicate declares a `value_type` (version, string, number, bool), and `values.py` normalises by type before comparing. Versions compare by dotted parts, so prefix match means refines. The LLM judge is only called for strings that don't normalise to equal.
- **LLM nondeterminism.** Temperature 0, plus a disk cache keyed by a hash of the prompt (`seed/llm_cache.jsonl`). Golden tests don't call the LLM at all: a FakeExtractor replays hand-checked claims from `seed/seed_claims.yaml`, and a FakeEmbedder makes vectors from a hash. Tests are then fast, free and deterministic, and test the engine, not Gemini.
- **Idempotent ingest.** `content_hash` = sha256(source_name + occurred_at + text), with a unique constraint. Re-adding returns the existing episode.
- **Dependency references.** The extractor can't know fact ids. It emits a `DependencyRef` (entity, predicate, value?), resolved at apply time to the fact valid at the claim's t. Unresolvable refs are stored on the decision as unresolved, not dropped silently.
- **Two clocks in the demo.** Replay sets `recorded_at` = `occurred_at` (a simulated clock), so `known_at` queries ("what did we believe on Mar 11?") make sense. Live adds use the real time.
- **Statuses grew.** current, historical, disputed, rejected, plus refined (replaced by a more specific value) and stale (dependent fell below the floor). Default reads exclude rejected, refined and stale.
- **AuraDB free pauses** after a few days without traffic. Use Docker for development and evals, Aura only for the live link; ping it daily until Dec 6.

## Part 2 — Implementation architecture

### 2A. Repo layout

The core decision logic (`engine.py`, `timeline.py`, `confidence.py`, `values.py` rules) is pure Python with no I/O. Most of the hard logic is unit-testable in milliseconds, and every DB or LLM module is a thin adapter around it.

```text
memorymesh/
├─ docker-compose.yml          # neo4j:5 + backend + frontend
├─ .env.example                # GEMINI_API_KEY, NEO4J_*, LLM_MODEL, EMBED_MODEL, WORKERS
├─ backend/
│  ├─ app/
│  │  ├─ main.py               # app factory; lifespan opens driver, applies schema, starts worker
│  │  ├─ config.py             # Settings + all thresholds (REJECT_GAP, RESOLVE_GAP, ...)
│  │  ├─ models.py             # every Pydantic model (2B)
│  │  ├─ registry.py           # loads seed/registry.yaml: predicates, contexts, trust table
│  │  ├─ confidence.py         # noisy_or(), effective(), PURE
│  │  ├─ events.py             # in-process pub/sub + ring buffer for SSE replay
│  │  ├─ api/
│  │  │  ├─ memory.py          # add, search, history, explain, resolve, episodes/{id}, events
│  │  │  └─ admin.py           # reset, seed replay, drain, health
│  │  ├─ llm/
│  │  │  ├─ client.py          # Gemini JSON output + embeddings + disk cache
│  │  │  └─ prompts.py         # extraction, value-relation judge, query parser, answer
│  │  ├─ write/
│  │  │  ├─ ingest.py          # save Episode, dedupe by content_hash, enqueue
│  │  │  ├─ extract.py         # Episode -> list[Claim] (LLM) + time fallback
│  │  │  ├─ timeparse.py       # resolve_relative(), windows, comparable(), PURE
│  │  │  ├─ resolve.py         # entity resolution: alias -> vector -> create
│  │  │  ├─ values.py          # normalise + relation(): rules first, LLM judge fallback
│  │  │  ├─ engine.py          # decide(claim, facts, rel) -> Plan, PURE, rules R0-R13
│  │  │  ├─ timeline.py        # re-split + supersede planning, PURE
│  │  │  ├─ apply.py           # Plan -> Cypher writes in one transaction
│  │  │  ├─ propagate.py       # dependency propagation, depth 3
│  │  │  └─ worker.py          # queue, stage A/B, FactKey lock, drain(), episode status
│  │  ├─ read/
│  │  │  ├─ parse.py           # question -> ParsedQuery (LLM + date regex fallback)
│  │  │  ├─ retrieve.py        # vector + fulltext + entity, RRF, expansion, filter
│  │  │  ├─ rank.py            # score formula, PURE
│  │  │  ├─ answer.py          # answer prompt, citation validation
│  │  │  └─ explain.py         # history + explain queries -> models
│  │  └─ graph/
│  │     ├─ db.py              # async driver, read/write helpers
│  │     ├─ schema.cypher      # constraints + indexes (2C)
│  │     └─ queries.py         # every Cypher string as a named constant
│  └─ tests/
│     ├─ unit/                 # engine, timeline, confidence, values, timeparse, rank
│     ├─ integration/          # apply + queries against a Neo4j test container
│     ├─ golden/               # seed replay vs expected.yaml
│     └─ fakes.py              # FakeExtractor, FakeEmbedder, FakeJudge
├─ seed/
│  ├─ registry.yaml             # predicates, contexts, trust
│  ├─ seed_timeline.yaml        # E1-E11 episodes
│  ├─ seed_claims.yaml          # hand-checked claims per episode (FakeExtractor input)
│  ├─ expected.yaml             # golden decisions + final facts
│  └─ llm_cache.jsonl           # recorded LLM responses
├─ eval/
│  ├─ baseline_rag.py           # RAG-with-dates baseline (1.7)
│  ├─ harness.py                # runs both systems, scores, writes report
│  ├─ generate.py               # synthetic world + episodes + questions
│  ├─ questions/seed_questions.yaml
│  └─ report.md                 # generated results table
└─ frontend/                    # Next.js
   ├─ app/page.tsx              # 3-panel layout
   ├─ components/               # Graph, Timeline, Chat, DecisionLog, ExplainPanel
   └─ lib/api.ts, lib/events.ts # REST client + SSE store
```

### 2B. Models and interfaces

All models live in `models.py`. Datetimes are timezone-aware UTC; a date with day precision is stored as midnight UTC.

```python
from datetime import datetime
from enum import StrEnum
from typing import Literal
from pydantic import BaseModel, Field

class TimeBasis(StrEnum): stated = "stated"; relative = "relative"; implicit = "implicit"
class Precision(StrEnum): day = "day"; week = "week"; month = "month"; year = "year"
class FactStatus(StrEnum):
    current = "current"; historical = "historical"; disputed = "disputed"
    rejected = "rejected"; refined = "refined"; stale = "stale"
class DecisionType(StrEnum):
    NEW = "NEW"; COEXIST = "COEXIST"; DUPLICATE = "DUPLICATE"; REVIVE = "REVIVE"
    REJECT = "REJECT"; REFINE = "REFINE"; DISPUTE = "DISPUTE"; SUPERSEDE = "SUPERSEDE"
    BACKFILL = "BACKFILL"; RESOLVE = "RESOLVE"
class Relation(StrEnum):
    same = "same"; refines = "refines"; generalizes = "generalizes"
    different = "different"; compatible = "compatible"; unclear = "unclear"

class Predicate(BaseModel):
    name: str                                   # "runs_python"
    description: str                            # shown to the extractor
    cardinality: Literal["single", "multi"]
    value_type: Literal["version", "string", "number", "bool"]
    half_life_days: float | None = None         # None = never decays

class EpisodeIn(BaseModel):                     # POST /memory/add body
    text: str = Field(min_length=1, max_length=4000)
    source_name: str                            # "deploy-bot", "priya (intern)"
    source_type: str                            # key into the trust table
    occurred_at: datetime | None = None         # default: now

class Episode(EpisodeIn):
    id: str
    occurred_at: datetime
    ingested_at: datetime
    trust: float
    content_hash: str
    status: Literal["pending", "processing", "done", "failed"] = "pending"

class DependencyRef(BaseModel):
    entity: str
    predicate: str
    value: str | None = None

class Claim(BaseModel):                         # extractor output, one per fact
    subject: str
    predicate: str
    object: str
    context: str = "global"
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    time_basis: TimeBasis = TimeBasis.implicit
    precision: Precision = Precision.day
    extraction_confidence: float = Field(ge=0, le=1)
    depends_on: list[DependencyRef] = []
    evidence: str                               # exact span from the episode text

class Fact(BaseModel):
    id: str
    entity_id: str
    predicate: str
    value: str                                  # as written: "Python 3.12.4"
    value_norm: str                             # normalised: "3.12.4"
    context: str
    valid_from: datetime
    valid_to: datetime | None = None
    precision: Precision
    time_basis: TimeBasis
    recorded_at: datetime
    retracted_at: datetime | None = None
    confidence: float                           # stored, no decay
    last_confirmed_at: datetime
    status: FactStatus
    needs_review: bool = False
    pre_review_confidence: float | None = None
    text: str                                   # "payments-api runs_python 3.12.4 (prod)", embedded + fulltext

class Decision(BaseModel):
    id: str
    episode_id: str
    type: DecisionType
    rule_id: str                                # "R6"
    decided_by: Literal["rule", "llm", "human"]
    reason: str                                 # human-readable, shown in the UI
    claim: Claim
    new_fact_id: str | None = None
    affected_fact_ids: list[str] = []
    relation: Relation | None = None
    judge: dict | None = None                   # raw judge verdict when the LLM was asked
    gap: float | None = None
    created_at: datetime

class Plan(BaseModel):                          # output of the pure engine, input to apply.py
    decision: Decision
    create: list[Fact] = []
    update: dict[str, dict] = {}                # fact_id -> fields to SET
    edges: list[tuple[str, str, str]] = []      # (from_id, REL_TYPE, to_id)
    propagate_from: list[str] = []              # base facts whose dependents need review
    rebuild_chain: bool = False                 # rebuild SUPERSEDES for this key

class SearchQuery(BaseModel):
    query: str
    as_of: datetime | None = None
    known_at: datetime | None = None            # transaction-time view
    context: str | None = None
    top_k: int = 8
    include_stale: bool = False
    answer: bool = True

class ParsedQuery(BaseModel):
    entities: list[str]
    predicate: str | None
    intent: Literal["value", "history", "why"]
    as_of: datetime | None
    context: str | None

class EpisodeRef(BaseModel):
    id: str; source_name: str; source_type: str; trust: float; occurred_at: datetime; text: str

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
    citations: list[str]                        # fact ids, validated server-side
    caveats: list[str] = []

class SearchResult(BaseModel):
    parsed: ParsedQuery
    as_of: datetime
    facts: list[ScoredFact]
    answer: Answer | None = None

class ExplainResult(BaseModel):
    fact: Fact
    effective_confidence: float
    sources: list[EpisodeRef]
    decisions: list[Decision]
    replaced: list[Fact]                        # via SUPERSEDES / REFINES
    rivals: list[Fact]                          # via CONFLICTS_WITH
    depends_on: list[Fact]
    dependents: list[Fact]
```

**Module signatures.** Pure functions are marked; everything else is async.

```python
# write/
async def ingest(ep: EpisodeIn, clock: Clock) -> Episode
async def extract_claims(ep: Episode, known_entities: list[str]) -> list[Claim]
def resolve_relative(text: str, anchor: datetime) -> tuple[datetime, Precision] | None   # PURE
def comparable(a: datetime, pa: Precision, b: datetime, pb: Precision) -> bool         # PURE
async def resolve_entity(name: str, tx) -> Entity                 # alias -> vector >= 0.85 -> create
def normalise(value: str, value_type: str) -> str                 # PURE
async def relation(new: str, old: str, pred: Predicate, judge: Judge) -> tuple[Relation, dict | None]
def decide(claim: Claim, conf: float, episode: Episode, facts: list[Fact],
           rels: dict[str, Relation], pred: Predicate, cfg: Thresholds) -> Plan       # PURE
def resplit(timeline: list[Fact], new: Fact) -> tuple[list[Fact], dict[str, dict]]     # PURE
async def apply(plan: Plan, tx) -> None
async def propagate(base_ids: list[str], tx, cfg: Thresholds) -> list[dict]

# confidence.py, PURE
def noisy_or(*cs: float) -> float
def effective(fact: Fact, at: datetime, pred: Predicate) -> float

# read/
async def parse_query(q: SearchQuery) -> ParsedQuery
async def retrieve(pq: ParsedQuery, q: SearchQuery) -> list[Fact]
def rank(facts: list[Fact], rrf: dict[str, float], at: datetime, preds) -> list[ScoredFact]  # PURE
async def answer(question: str, facts: list[ScoredFact]) -> Answer
async def history(entity: str, predicate: str, context: str | None) -> list[ExplainResult]
async def explain(fact_id: str) -> ExplainResult
```

`decide()` gets the relations precomputed (`rels`: fact id → Relation), so it stays pure even though a relation may have come from the LLM. Tests just pass a dict.

### 2C. Neo4j schema and Cypher

All statements live in `graph/queries.py` as named constants. `apply.py` composes small primitives (create fact, set fields, create edge, create decision); the supersede below shows one full composition. Facts carry `entity_id` as a property, as well as the ABOUT edge, so candidate lookup is a single index hit. Neo4j properties can't hold nested maps, so `Decision.claim` and `Decision.judge` are stored as JSON strings.

**Schema** (`graph/schema.cypher`, applied on startup; idempotent):

```cypher
CREATE CONSTRAINT entity_id   IF NOT EXISTS FOR (e:Entity)   REQUIRE e.id IS UNIQUE;
CREATE CONSTRAINT entity_ws_norm IF NOT EXISTS FOR (e:Entity) REQUIRE (e.workspace_id, e.name_norm) IS UNIQUE;
CREATE CONSTRAINT fact_id     IF NOT EXISTS FOR (f:Fact)     REQUIRE f.id IS UNIQUE;
CREATE CONSTRAINT episode_id  IF NOT EXISTS FOR (ep:Episode) REQUIRE ep.id IS UNIQUE;
CREATE CONSTRAINT episode_hash IF NOT EXISTS FOR (ep:Episode) REQUIRE ep.content_hash IS UNIQUE;
CREATE CONSTRAINT decision_id IF NOT EXISTS FOR (d:Decision) REQUIRE d.id IS UNIQUE;
CREATE CONSTRAINT factkey_key IF NOT EXISTS FOR (k:FactKey)  REQUIRE k.key IS UNIQUE;

CREATE INDEX fact_key        IF NOT EXISTS FOR (f:Fact) ON (f.entity_id, f.predicate);
CREATE INDEX fact_status     IF NOT EXISTS FOR (f:Fact) ON (f.status);
CREATE INDEX fact_valid_from IF NOT EXISTS FOR (f:Fact) ON (f.valid_from);

CREATE FULLTEXT INDEX fact_text   IF NOT EXISTS FOR (f:Fact)   ON EACH [f.text];
CREATE FULLTEXT INDEX entity_text IF NOT EXISTS FOR (e:Entity) ON EACH [e.name, e.aliases_text];

CREATE VECTOR INDEX fact_vec IF NOT EXISTS FOR (f:Fact) ON (f.embedding)
  OPTIONS {indexConfig: {`vector.dimensions`: 768, `vector.similarity_function`: 'cosine'}};
CREATE VECTOR INDEX episode_vec IF NOT EXISTS FOR (ep:Episode) ON (ep.embedding)
  OPTIONS {indexConfig: {`vector.dimensions`: 768, `vector.similarity_function`: 'cosine'}};
CREATE VECTOR INDEX entity_vec IF NOT EXISTS FOR (e:Entity) ON (e.embedding)
  OPTIONS {indexConfig: {`vector.dimensions`: 768, `vector.similarity_function`: 'cosine'}};
```

Alias lookup scans `e.aliases` (a list). That's fine at demo scale (tens of entities); past roughly 10k entities you'd move aliases to their own nodes.

**Lock + candidate lookup** (first statement of every stage-B transaction):

```cypher
MERGE (k:FactKey {key: $key})            // $key = entity_id + '|' + predicate
SET k.touched = timestamp()              // write = exclusive lock until commit
WITH k
MATCH (f:Fact {entity_id: $entity_id, predicate: $predicate})
WHERE f.status <> 'stale'
RETURN f {.*, embedding: null} AS fact
ORDER BY f.valid_from
```

**Supersede** (close the old fact, create the new one, link, record the decision):

```cypher
MATCH (old:Fact {id: $old_id})
SET old.valid_to = $t, old.status = 'historical'
WITH old
MATCH (e:Entity {id: $new.entity_id}), (ep:Episode {id: $episode_id})
CREATE (n:Fact) SET n = $new             // status 'current', includes embedding
CREATE (n)-[:ABOUT]->(e)
CREATE (n)-[:FROM_SOURCE {at: $recorded_at}]->(ep)
CREATE (n)-[:SUPERSEDES]->(old)
CREATE (d:Decision) SET d = $decision    // claim/judge as JSON strings
CREATE (d)-[:DECIDED]->(n), (d)-[:AFFECTED]->(old), (d)-[:FROM_EPISODE]->(ep)
RETURN n.id AS id
```

**Rebuild the SUPERSEDES chain** for a key and context, after any timeline change:

```cypher
MATCH (:Fact {entity_id: $entity_id, predicate: $predicate, context: $context})-[r:SUPERSEDES]->()
DELETE r
WITH count(*) AS _                        // always one row, even if nothing was deleted
MATCH (f:Fact {entity_id: $entity_id, predicate: $predicate, context: $context})
WHERE f.status IN ['current', 'historical']
WITH f ORDER BY f.valid_from
WITH collect(f) AS fs
UNWIND range(1, size(fs) - 1) AS i
WITH fs[i] AS later, fs[i - 1] AS earlier
CREATE (later)-[:SUPERSEDES]->(earlier)
```

**Retrieval** (three ranked lists, fused with RRF in Python; k = 50 because filtering happens afterwards):

```cypher
// vector
CALL db.index.vector.queryNodes('fact_vec', $k, $qvec) YIELD node, score
RETURN node.id AS id, score;

// keyword
CALL db.index.fulltext.queryNodes('fact_text', $q, {limit: $k}) YIELD node, score
RETURN node.id AS id, score;

// entity (names come from the query parser)
MATCH (e:Entity) WHERE e.name_norm IN $names OR any(a IN e.aliases WHERE a IN $names)
MATCH (f:Fact {entity_id: e.id})
WHERE $predicate IS NULL OR f.predicate = $predicate
RETURN f.id AS id;

// expansion, 1-2 hops over dependencies
MATCH (f:Fact) WHERE f.id IN $ids
MATCH (f)-[:DEPENDS_ON*1..2]-(g:Fact)
RETURN DISTINCT g.id AS id;
```

**As-of filter** (valid time, context, optional transaction time):

```cypher
MATCH (f:Fact) WHERE f.id IN $ids
  AND f.status IN $statuses              // ['current','historical','disputed'] (+'stale' if include_stale)
  AND f.valid_from <= $as_of
  AND (f.valid_to IS NULL OR f.valid_to > $as_of)
  AND ($context IS NULL OR f.context IN [$context, 'global'])
  AND ($known_at IS NULL OR (f.recorded_at <= $known_at
       AND (f.retracted_at IS NULL OR f.retracted_at > $known_at)))
MATCH (f)-[:ABOUT]->(e:Entity)
RETURN f {.*, embedding: null} AS fact, e.name AS entity,
  [(f)-[:FROM_SOURCE]->(ep:Episode) |
     ep {.id, .source_name, .source_type, .trust, .occurred_at, .text}] AS sources
```

`historical` is included on purpose: time does the filtering, not the status label. After this query, Python drops a global fact whenever a context-specific fact exists for the same key.

**History:**

```cypher
MATCH (e:Entity) WHERE e.name_norm = $entity OR $entity IN e.aliases
MATCH (f:Fact {entity_id: e.id, predicate: $predicate})
WHERE $context IS NULL OR f.context = $context
RETURN f {.*, embedding: null} AS fact,
  [(d:Decision)-[:DECIDED|AFFECTED]->(f) | d {.*}] AS decisions,
  [(f)-[:FROM_SOURCE]->(ep:Episode) | ep {.id, .source_name, .occurred_at, .trust}] AS sources
ORDER BY f.valid_from, f.recorded_at
```

**Explain** (pattern comprehensions avoid the row blow-up of chained OPTIONAL MATCHes):

```cypher
MATCH (f:Fact {id: $id})
RETURN f {.*, embedding: null} AS fact,
  [(f)-[:FROM_SOURCE]->(ep:Episode) |
     ep {.id, .source_name, .source_type, .trust, .occurred_at, .text}] AS sources,
  [(d:Decision)-[:DECIDED|AFFECTED]->(f) | d {.*}]             AS decisions,
  [(f)-[:SUPERSEDES|REFINES]->(p:Fact) | p {.*, embedding: null}] AS replaced,
  [(f)-[:CONFLICTS_WITH]-(c:Fact)      | c {.*, embedding: null}] AS rivals,
  [(f)-[:DEPENDS_ON]->(b:Fact)         | b {.*, embedding: null}] AS depends_on,
  [(x:Fact)-[:DEPENDS_ON]->(f)         | x {.*, embedding: null}] AS dependents
```

**Dependency propagation** (depth cap 3, one halving per event):

```cypher
MATCH (base:Fact) WHERE base.id IN $base_ids
MATCH p = (dep:Fact)-[:DEPENDS_ON*1..3]->(base)
WHERE dep.status IN ['current', 'disputed'] AND NOT dep.id IN $base_ids
WITH dep, min(length(p)) AS hops          // one row per dependent
WITH dep, hops, dep.confidence * $factor AS newc   // $factor = 0.5
SET dep.pre_review_confidence = coalesce(dep.pre_review_confidence, dep.confidence),
    dep.confidence = newc,
    dep.needs_review = true,
    dep.status = CASE WHEN newc < $stale_floor THEN 'stale' ELSE dep.status END
RETURN dep.id AS id, hops, newc AS confidence, dep.status AS status
```

`newc` is computed in a WITH before the SET, so the status check sees the halved value exactly once.

### 2D. Conflict engine

The engine is the rule table in 1.1, run by `decide()`. Its only LLM-dependent input is the value relation, which is computed beforehand. When the judge is unsure, the answer is DISPUTE: the engine never overwrites a fact on a guess.

**Thresholds** (all in `config.py`, all tunable on the seed only, never on the generated eval set):

| Name | Value | Used by |
| --- | --- | --- |
| `REJECT_GAP` | 0.30 | R6: how much stronger an existing fact must be to reject a new claim |
| `RESOLVE_GAP` | 0.10 | R13: lead needed to settle a dispute |
| `JUDGE_MIN_CONF` | 0.70 | Below this, the judge's relation counts as unclear (R7) |
| `ENTITY_MATCH` | 0.85 | Cosine threshold to reuse an existing entity |
| `EXTRACT_CONF_CLAMP` | 0.50–1.00 | Clamp on the extractor's self-reported confidence |
| `DEP_FACTOR` | 0.50 | Confidence multiplier for dependents |
| `DEP_DEPTH` | 3 | Max DEPENDS_ON hops |
| `STALE_FLOOR` | 0.30 | Dependent below this becomes stale |
| `HALF_LIFE` | runs_python 90 d, runs_postgres 90 d, owner_team 180 d, verified_compatible none | Decay, from the registry |

**Value relation, rules first** (`values.py`):

1. Normalise by `value_type`. version: strip words and a leading "v", keep dotted numbers ("Python 3.12.4" → "3.12.4"). string: lowercase, collapse spaces. number: parse. bool: map yes/no/true/false.
2. Equal after normalising → same.
3. version: new's parts start with all of old's parts (3.12 → 3.12.4) → refines; the reverse → generalizes; otherwise → different. No LLM needed for versions.
4. number or bool, not equal → different.
5. string, not equal → ask the judge. Result cached per (predicate, old_norm, new_norm).

**Judge prompt** (`prompts.VALUE_RELATION`):

```text
SYSTEM
You compare two values of the same property of the same thing and say how they relate.
You do not decide which one is true. Answer with JSON only.

USER
Entity: {entity}
Property: {predicate} — {predicate_description} (value type: {value_type})
Existing value: "{old}"
New value: "{new}"

Pick exactly one relation:
- same: both values mean the same thing ("PG16" vs "Postgres 16")
- refines: the new value is a more specific form of the existing one ("EU" -> "eu-west-1")
- generalizes: the new value is a less specific form of the existing one
- different: both cannot be true of this property at the same time
- compatible: both can be true at the same time (they are not alternatives)
If you are not sure, give a low confidence instead of guessing.
```

```json
{
  "type": "object",
  "properties": {
    "relation":   {"type": "string", "enum": ["same", "refines", "generalizes", "different", "compatible"]},
    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    "reason":     {"type": "string", "maxLength": 200}
  },
  "required": ["relation", "confidence", "reason"]
}
```

Confidence < 0.70, a schema error, or a timeout all map to `unclear`, which means R7 → DISPUTE. The raw verdict is stored on the Decision, so the UI can show "decided by LLM judge: same (0.92), 'PG16 is shorthand for Postgres 16'".

**decide() skeleton:**

```python
def decide(claim, conf, ep, facts, rels, pred, cfg) -> Plan:
    same_ctx = [f for f in facts if f.context == claim.context and f.status in LIVE]
    if not facts:                       return new_fact("R0")
    if not same_ctx:                    return coexist("R1", others=facts)
    if pred.cardinality == "multi":
        match = first(f for f in same_ctx if rels[f.id] in {SAME, REFINES, GENERALIZES})
        if not match:                   return coexist("R2")
    anchors = containing(same_ctx, claim.t)            # 0, 1 or 2 (a disputed pair)
    if (e := first(a for a in anchors if rels[a.id] == SAME)):        return duplicate("R3", e)
    if (e := first(a for a in anchors if rels[a.id] == GENERALIZES)): return duplicate("R4", e)
    if (r := revivable(facts, claim, rels, ep)):       conf = noisy_or(conf, r.confidence)  # R5
    e = strongest(anchors) or first_fact(same_ctx)
    if anchors and effective(e, ep.occurred_at, pred) - conf >= cfg.REJECT_GAP:
                                        return reject("R6", e)
    rel = rels[e.id]
    if rel == UNCLEAR:                  return dispute("R7", e)
    if rel == REFINES and claim.t >= e.valid_from: return refine("R8", e)
    if rel == COMPATIBLE:               return coexist("R9", e)
    if not comparable(claim.t, claim.precision, e.valid_from, e.precision):
                                        return dispute("R10", e)
    if e.valid_to is None and claim.t > e.valid_from:  return supersede("R11", e)
    return backfill("R12", resplit(timeline(same_ctx), claim))
# R13 runs in apply.py after any plan that touched a disputed fact.
```

### 2E. Extraction

The extractor turns one episode into zero or more claims, restricted to the registry. Python then validates every claim, so a bad LLM output costs one dropped claim, not a corrupt graph.

**Registry** (`seed/registry.yaml`, injected into the prompt):

| Predicate | Cardinality | Value type | Half-life | Description given to the LLM |
| --- | --- | --- | --- | --- |
| runs_python | single | version | 90 d | Python version the service runs |
| runs_postgres | single | version | 90 d | Postgres version the service uses |
| owner_team | single | string | 180 d | Team that owns the service |
| verified_compatible | multi | string | none | A library verified to work with the service |
| deployed_region | single | string | none | Cloud region the service runs in |

Contexts: global, prod, staging, dev.

**Prompt** (`prompts.EXTRACT`):

```text
SYSTEM
You extract facts about software services from one message for a memory system.
Only use the predicates listed. If the message states no such fact, return an empty list.
Never invent facts, versions or dates. Copy the exact words that support each fact into "evidence".

USER
Message (from {source_name}, a {source_type}, sent {occurred_at:%Y-%m-%d}):
"""{text}"""

Known entities (reuse these names when they match): {known_entities}
Predicates:
{predicate_lines}            # "- runs_python (single, version): Python version the service runs"
Contexts: global, prod, staging, dev. Use "global" unless the message names an environment.

Time rules:
- If the message states a date, use it. precision = day, month or year as written.
- If it uses a relative time ("today", "last week", "two months ago"), resolve it against
  the sent date {occurred_at:%Y-%m-%d}. time_basis = "relative".
- If it states no time, set valid_from = null and time_basis = "implicit".
- Set valid_to only if the message states when the fact stopped being true.

Dependencies:
- Add depends_on only when the message says one fact relies on another
  ("verified on 3.10", "works because", "requires"). Refer to the other fact by entity,
  predicate and value. Never infer a dependency that is not stated.

Report extraction_confidence < 0.7 if the message is hedged ("I think", "pretty sure", "maybe").
```

**Output schema:**

```json
{
  "type": "object",
  "properties": {
    "claims": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "subject":   {"type": "string"},
          "predicate": {"type": "string", "enum": ["runs_python", "runs_postgres", "owner_team", "verified_compatible", "deployed_region"]},
          "object":    {"type": "string"},
          "context":   {"type": "string", "enum": ["global", "prod", "staging", "dev"]},
          "valid_from": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
          "valid_to":   {"type": ["string", "null"], "description": "YYYY-MM-DD"},
          "time_basis": {"type": "string", "enum": ["stated", "relative", "implicit"]},
          "precision":  {"type": "string", "enum": ["day", "week", "month", "year"]},
          "extraction_confidence": {"type": "number", "minimum": 0, "maximum": 1},
          "depends_on": {"type": "array", "items": {"type": "object",
            "properties": {"entity": {"type": "string"}, "predicate": {"type": "string"}, "value": {"type": ["string", "null"]}},
            "required": ["entity", "predicate"]}},
          "evidence": {"type": "string"}
        },
        "required": ["subject", "predicate", "object", "context", "time_basis", "precision", "extraction_confidence", "evidence"]
      }
    }
  },
  "required": ["claims"]
}
```

**Python post-validation** (`extract.py`), in order:

1. Drop a claim if its predicate isn't in the registry, or its `evidence` isn't a substring of the text (a cheap hallucination check).
2. If basis = relative, re-run `resolve_relative()` on the evidence; when Python can parse it, Python's date wins.
3. If valid_from is null, use `occurred_at` with basis implicit and precision day.
4. Clamp extraction_confidence to 0.50–1.00.
5. Dedupe identical (subject, predicate, object, context) within the episode.

The hedging rule is why the intern's "pretty sure" claim arrives weak twice over: low source trust (0.5) and a lower extraction confidence. The golden seed records it at 1.0, so the trust gap alone triggers R6 and the test exercises that rule cleanly.

### 2F. Read path

Parse → retrieve three lists → fuse → expand → filter by time and context → rank → answer with citations. Explicit request fields always beat what the parser guessed: the UI's timeline slider sends `as_of`, and that wins.

**Query parser** (`prompts.PARSE_QUERY`, output = `ParsedQuery` in 2B):

```text
SYSTEM
Turn a question about software services into a JSON query. Answer with JSON only.

USER
Today is {today:%Y-%m-%d}. Known entities: {known_entities}. Predicates: {predicate_names}.
Contexts: prod, staging, dev.
Question: "{question}"

Rules:
- intent: "why" if it asks why/how we know/source; "history" if it asks how something changed
  or for all versions; otherwise "value".
- as_of: the date the question is about ("in February" -> the 15th of that month,
  "last week" -> 7 days before today); null means now.
- context: only if an environment is named; otherwise null.
```

Fallback without the LLM: a regex for month names and ISO dates gives as_of, and the entity list is matched by substring. The demo still works if the parser call fails.

**Fusion and rank** (`rank.py`, pure). Reciprocal rank fusion over the vector, keyword and entity lists, normalised to 0–1:

```latex
\mathrm{rrf}(f) = \sum_{l \in \{vec,\, text,\, entity\}} \frac{1}{60 + \mathrm{rank}_l(f)} \qquad r(f) = \frac{\mathrm{rrf}(f)}{\max_g \mathrm{rrf}(g)}
```

```latex
\mathrm{score}(f) = r(f) \cdot (0.5 + 0.5\, c_{eff}(f, as_of)) \cdot (0.9 \text{ if disputed else } 1)
```

Facts reached only by expansion get r = 0.3, so they're kept as context but ranked below direct hits. There's no recency term: the time filter has already removed everything not valid at as_of, so recency would only double-count. The 0.5 floor on the confidence factor means a relevant low-confidence fact is ranked lower, not erased.

**Answer prompt** (`prompts.ANSWER`; the baseline uses the same template with a different FACTS block):

```text
SYSTEM
You answer questions using ONLY the facts provided. Every statement must cite fact ids like [F2].
If the facts do not answer the question, say so and set answer_value to null.
Answer with JSON only.

USER
Question: "{question}"   (asked as of {as_of:%Y-%m-%d})

FACTS
[F1] payments-api · runs_python = 3.12.4 · prod · valid 2026-03-02 → now
     confidence 0.99 · status current · sources: deploy_log 2026-03-02, ops_chat 2026-03-02, health_check 2026-03-12
[F2] ...

Rules:
- answer_value: the single value that answers the question, written as in the fact, or null.
- If a fact you use is DISPUTED, name both values, say which has more support, and add a caveat.
- If a fact you use is NEEDS_REVIEW, add the caveat "may be outdated: <the change it depends on>".
- If facts exist for several contexts, label each ("prod: ..., staging: ...").
- For "why" questions, name the sources and dates behind the fact.
```

```json
{
  "type": "object",
  "properties": {
    "answer_value": {"type": ["string", "null"]},
    "answer_text":  {"type": "string"},
    "citations":    {"type": "array", "items": {"type": "string", "pattern": "^F[0-9]+$"}},
    "caveats":      {"type": "array", "items": {"type": "string"}}
  },
  "required": ["answer_value", "answer_text", "citations", "caveats"]
}
```

Server-side, `answer.py` maps F-numbers back to fact ids and drops citations that don't exist. If a used fact is disputed or needs_review and the LLM gave no caveat, it adds one itself, so the flag can't be lost to a lazy answer.

### 2G. Event stream

`GET /memory/events` is server-sent events. Every event carries an increasing `seq`, and the UI applies fact and edge events idempotently by id. Reconnects replay from the browser's `Last-Event-ID` out of a ring buffer of the last 2,000 events, so the graph never misses a state.

Envelope: `{"seq": 42, "type": "decision.made", "at": "2026-12-03T10:15:02Z", "payload": {...}}`

`FactView` = `{id, entity_id, entity_name, predicate, value, context, status, confidence, valid_from, valid_to, needs_review}`.

| Type | Payload | What the UI does |
| --- | --- | --- |
| episode.received | episode_id, source_name, source_type, trust, occurred_at, text_preview | Adds a card to the event feed, "processing" spinner |
| claims.extracted | episode_id, claims: [{subject, predicate, object, context, valid_from, time_basis}] | Shows the claims under the card |
| entity.resolved | name, entity_id, created, matched_by (alias, vector or new) | Adds an entity node if new |
| decision.made | decision_id, episode_id, type, rule_id, decided_by, reason, relation, gap, new_fact_id, affected_fact_ids | Decision-log row; badge colour by type |
| fact.upserted | fact: FactView | Adds or updates the node: colour by status, size by confidence |
| edge.created | from, to, type (ABOUT, SUPERSEDES, REFINES, CONFLICTS_WITH, DEPENDS_ON, REJECTED_BY, SPLIT_FROM) | Draws the edge; SUPERSEDES animated once |
| edge.removed | from, to, type | Removes the edge (chain rebuilds) |
| propagation.applied | base_fact_id, dependents: [{id, hops, confidence, status}] | Pulses the dependents amber |
| dispute.resolved | winner_id, loser_id, decided_by, gap | Settles the pair: winner solid, loser faded |
| episode.done | episode_id, decisions, ms | Spinner becomes a tick with latency |
| episode.failed | episode_id, error | Red card with the error |

Node colours: current = blue, historical = grey, disputed = amber, rejected = red outline, refined = dashed, stale = faded grey. The timeline slider re-queries `/memory/search` with `as_of`; it doesn't replay events.

### 2H. Diagrams

**Write path.** Stage A runs in parallel; stage B is one locked transaction per (entity, predicate).

```mermaid
flowchart TD
    A[POST /memory/add] --> B[ingest: save Episode, dedupe by hash]
    B --> Q[(queue)]
    Q --> C[extract: LLM claims + Python validation]
    C --> D[resolve entity: alias, vector, create]
    D --> L[lock FactKey + load candidates]
    L --> V[values.relation: rules, then LLM judge]
    V --> E{decide: R0-R12}
    E -->|NEW / COEXIST| W[create fact]
    E -->|DUPLICATE / REVIVE| X[corroborate: noisy-OR]
    E -->|REJECT| R[store as rejected]
    E -->|REFINE / SUPERSEDE / BACKFILL| T[timeline change + rebuild chain]
    E -->|DISPUTE| S[mark pair disputed]
    W & X & R & T & S --> P[apply in one transaction + Decision node]
    P --> G[propagate to dependents, depth 3]
    G --> H[R13: settle disputes]
    H --> Z[emit events, episode done]
```

**Read path.**

```mermaid
flowchart TD
    Q[POST /memory/search] --> P[parse: entities, predicate, intent, as_of, context]
    P --> V[vector top 50]
    P --> K[keyword top 50]
    P --> N[entity facts]
    V & K & N --> F[RRF fusion]
    F --> X[expand DEPENDS_ON 1-2 hops]
    X --> T[filter: valid at as_of, context or global, status]
    T --> R[rank: relevance x confidence]
    R --> A[answer LLM: cite F-ids, flag disputed / needs_review]
    A --> C[validate citations, add missing caveats]
    C --> O[SearchResult]
```

**Intern rejection (E6), end to end.**

```mermaid
sequenceDiagram
    participant U as Slack feed
    participant API as API
    participant W as Worker
    participant LLM as Gemini
    participant DB as Neo4j
    U->>API: add("pretty sure prod is still on 3.10", intern_slack, Mar 10)
    API->>DB: create Episode (trust 0.50)
    API-->>U: 202 episode_id
    W->>LLM: extract claims
    LLM-->>W: payments-api runs_python 3.10 (prod), implicit, Mar 10
    W->>DB: MERGE FactKey lock, load candidates
    DB-->>W: 3.10 [Jan 5, Mar 2) historical, 3.12 [Mar 2, now) current 0.995
    Note over W: anchor = 3.12 (contains Mar 10)<br/>rel(3.10, 3.12) = different (version rule, no LLM)<br/>c_eff(3.12, Mar 10) = 0.995 x 2^(-8/90) = 0.94<br/>gap = 0.94 - 0.50 = 0.44 >= 0.30 -> R6 REJECT
    W->>DB: create Fact 3.10 status=rejected, REJECTED_BY -> 3.12, Decision R6
    W-->>API: events: decision.made, fact.upserted, episode.done
    Note over DB: 3.12 untouched. Reads never return the rejected claim;<br/>explain(3.12) lists it as a rejected challenger.
```

## Part 3 — Test and eval plan

Three layers. Unit tests prove each rule in isolation. The golden replay proves the rules compose correctly on the seed. The eval harness proves the system beats a fair baseline on data it was never tuned on. The first two never call an LLM.

### 3.1 Golden replay (`tests/golden/test_seed_replay.py`)

Replays E1–E11 in `occurred_at` order with FakeExtractor (claims from `seed_claims.yaml`) and FakeEmbedder, against a real Neo4j test container. It then asserts every decision and the final graph. Confidence tolerance ± 0.005; dates exact.

**Expected decisions:** E1 R0 · E2 R0 · E3 R11 (foo → needs_review) · E4 R3 · E5 R1 · E6 R6 · E7 R8 · E9 R0 · E10 R10 · E11 R3 then R13 · E8 R12.

**Expected final facts:**

| Key (context) | Value | valid_from | valid_to | Status | Confidence |
| --- | --- | --- | --- | --- | --- |
| runs_python (prod) | 3.10 | 2026-01-05 | 2026-02-15 | historical | 0.900 |
| runs_python (prod) | 3.11 | 2026-02-15 | 2026-02-20 | historical | 0.800 |
| runs_python (prod) | 3.10 (split copy) | 2026-02-20 | 2026-03-02 | historical | 0.900 |
| runs_python (prod) | 3.12 | 2026-03-02 | — | refined | 0.995 |
| runs_python (prod) | 3.12.4 | 2026-03-02 | — | current | 0.9995 |
| runs_python (prod) | 3.10 (intern) | 2026-03-10 | — | rejected | 0.500 |
| runs_python (staging) | 3.13 | 2026-03-05 | — | current | 0.950 |
| verified_compatible (prod) | foo | 2026-01-20 | — | current, needs_review | 0.400 |
| runs_postgres (prod) | 15 | 2026-03-20 | — | rejected | 0.850 |
| runs_postgres (prod) | 16 | 2026-03-20 | — | current | 0.995 |

**Also asserted:** the SUPERSEDES chain for runs_python (prod) is 3.10 ← 3.11 ← 3.10′ ← 3.12.4; one REFINES edge 3.12.4 → 3.12; REJECTED_BY intern → 3.12; SPLIT_FROM 3.10′ → 3.10; DEPENDS_ON foo → the original 3.10; every Decision has exactly one FROM_EPISODE.

### 3.2 Unit tests (`tests/unit/`, no DB, no LLM)

| File | What it proves |
| --- | --- |
| test_engine.py | One test per rule R0–R12 with a minimal fixture. Plus the regression test: a later, weaker claim is rejected, not superseded (the 1.1 bug). Plus first-match order: a weak duplicate corroborates instead of being rejected. |
| test_timeline.py | Re-split cases 1–4 from 1.6; t_end inside, equal to, and past the interval; the chain rebuild order |
| test_confidence.py | noisy_or values; decay only on open intervals with a half-life; the E6 gap = 0.44 |
| test_values.py | Version normalising and refines/generalizes; string equality; the judge maps low confidence to unclear |
| test_timeparse.py | Relative phrases against a fixed anchor; precision windows; comparable() on overlap edges |
| test_recovery.py | R5 revival needs a different source_name; R13 resolves at gap 0.10 but not at 0.09; human resolve |
| test_rank.py | RRF normalisation; the disputed penalty; expansion-only facts rank below direct hits |

**Integration tests** (`tests/integration/`, Neo4j container):

- Propagation: a chain of 4 facts changes exactly 3; one at 0.55 becomes stale (0.275 < 0.30); refine doesn't propagate.
- Concurrency: 20 conflicting adds on one key with WORKERS=4 leave exactly one current fact and a gap-free chain.
- Idempotent ingest.
- As-of filter at every boundary date of the golden timeline.

### 3.3 Eval harness (`eval/harness.py`)

The same question file runs through MemoryMesh and the baseline (1.7), and is scored by the same deterministic scorer. Seed questions (`seed_questions.yaml`, about 20) look like:

```yaml
- id: q1
  type: current
  question: What Python version does payments-api run in prod?
  expected_value: "3.12.4"
- id: q3
  type: as_of
  question: What Python did payments-api prod run on 17 Feb 2026?
  as_of: 2026-02-17
  expected_value: "3.11"
- id: q7
  type: why
  question: Why do you think prod runs 3.12.4?
  expected_sources: [E3, E7]          # at least one must be cited
- id: q9
  type: current
  question: Is foo still verified on payments-api prod?
  expected_value: "foo"
  expected_caveat: needs_review
```

| Metric | Definition |
| --- | --- |
| Accuracy (current / as-of) | Normalised answer_value equals expected_value |
| Stale-answer rate | Share of value answers whose value was valid at some other time for that key, but not at the asked time |
| Why-correctness | Citations include at least one expected source episode |
| Caveat recall | A required caveat (disputed, needs_review) is present |
| Conflict precision / recall | Per decision type against the planted labels, plus binary "conflict detected" (REJECT, DISPUTE, SUPERSEDE, BACKFILL, REFINE vs the rest) |
| Rule vs LLM share | Share of decisions where the judge was consulted |
| Write latency | Episode received → done, p50 / p95, cold and warm LLM cache |
| Read latency | search with answer, p50 / p95 |

The output is one table in `eval/report.md`: rows = metrics, columns = MemoryMesh and baseline (decision metrics are MemoryMesh only), for the seed set and the generated set separately.

### 3.4 Synthetic generator (`eval/generate.py --seed 1337 --services 20 --days 180`)

It keeps the eval honest by producing data the rules were never tuned on.

- **Ground truth first.** For each service × predicate × context, draw change points over 180 days and values from version ladders.
- **Episodes rendered from the truth.** Each change becomes a deploy log or a chat message, with stated, relative or implicit time. Planted extras, each labelled with its expected decision type: corroboration (30%, → DUPLICATE), low-trust stale claim after a change (15%, → REJECT), late canary correction (10%, → BACKFILL), same-day contradiction resolved later (5%, → DISPUTE then RESOLVE), patch-level refinement (10%, → REFINE), staging values (→ COEXIST).
- **Labels come from what was planted, not from running the engine.** The ground truth is independent of the code under test.
- **Questions come from the truth timeline** with a separate RNG stream and a separate template file from the episodes. as_of dates avoid ± 1 day around change points, so precision windows can't make a question ambiguous.
- **Freeze rule.** Thresholds are tuned on the seed only. The generated set runs once with seeds 1337, 7 and 42, and the report shows the mean and spread. Any engine change after that run must be a bug fix, logged in the README.

## Part 4 — Build plan

The original plan put the LLM on day 1. Part 1 made the core pure and LLM-free, so the order flips: **pure engine first (day 1), graph and worker with fakes (day 2), real LLM (day 3).** By the evening of day 2 the golden replay passes without a single API call, and every later day builds on a proven core. Part 1 added scope (revival, the 3-way split, propagation floor), which is covered by the extra cut-list entries.

Each task is one Claude Code session. Start each session with: *"Read the Implementation spec tab, sections \<list>. Build only task \<id>. Stop when the done-when check passes."* ★ marks each day's riskiest task.

### Day 1 — Tue 1 Dec: pure core

- [ ] **1.1 Skeleton.** Repo layout (2A), docker-compose with neo4j:5 and the backend, `config.py`, schema applied on startup (2C), `/admin/health`. *Done when* `curl localhost:8000/admin/health` returns `{"neo4j": "ok", "vector_indexes": 3}`.
- [ ] **1.2 Models and pure helpers.** `models.py`, `registry.yaml`, `confidence.py`, `timeparse.py`. *Done when* `pytest tests/unit/test_confidence.py tests/unit/test_timeparse.py` passes, including the E6 gap = 0.44.
- [ ] **1.3 ★ Engine.** `values.py` (rules only), `timeline.py`, `engine.py` with R0–R12. *Done when* `test_engine.py` and `test_timeline.py` pass, including the regression (weak later claim rejected) and the 3-way split. *Fallback:* R0–R11 plus a 2-way split; add t_end later.
- [ ] **1.4 Seed files.** `seed_timeline.yaml`, `seed_claims.yaml`, `expected.yaml` from 1.2 and 3.1. *Done when* FakeExtractor returns the recorded claims for E1–E11.

### Day 2 — Wed 2 Dec: graph and worker, still no LLM

- [ ] **2.1 Apply.** `queries.py` and `apply.py`: Plan → one transaction. *Done when* integration tests for create, supersede, refine, backfill and chain rebuild pass.
- [ ] **2.2 Worker and add.** `ingest.py`, `worker.py` (stages, FactKey lock, drain, statuses), `POST /memory/add`, `GET /memory/episodes/{id}`. *Done when* with `USE_FAKES=1`, `curl -X POST '.../memory/add?wait=true'` returns the decision.
- [ ] **2.3 Recovery.** `propagate.py`, R13, R5, `POST /memory/resolve`. *Done when* `test_recovery.py` and the propagation integration tests pass.
- [ ] **2.4 ★ Golden replay.** *Done when* `pytest tests/golden` passes the whole table in 3.1. *Fallback:* snapshot the graph after each episode to find the first divergence; cut R5 if it's the blocker.

### Day 3 — Thu 3 Dec: real LLM

- [ ] **3.1 LLM client.** Gemini JSON output, embeddings at 768 dimensions, disk cache, retries. *Done when* a second identical call is served from the cache and an embedding has length 768.
- [ ] **3.2 ★ Extraction.** `extract.py` and the prompt (2E). Record real extractions for the seed and diff them against `seed_claims.yaml`. *Done when* at least 10 of 11 episodes match; mismatches are fixed or listed. *Fallback:* the demo replays the recorded cache; live input sticks to phrasing that extracts reliably.
- [ ] **3.3 Entities and judge.** `resolve.py` (alias, vector) and the judge path in `values.py`. *Done when* replaying the seed with the real LLM gives the golden decisions.
- [ ] **3.4 Events.** `events.py` and the SSE endpoint. *Done when* `curl -N .../memory/events` streams decision.made events during a replay.

### Day 4 — Fri 4 Dec: read path and eval

- [ ] **4.1 ★ Retrieve.** `parse.py`, `retrieve.py`, `rank.py`. *Done when* searches for q1–q6 return the expected fact first. *Fallback:* as_of comes from the request (the UI slider; the eval file has an as_of field).
- [ ] **4.2 Answer and endpoints.** `answer.py`, `/memory/search`, `/history`, `/explain`. *Done when* q1 returns answer_value "3.12.4" with a valid citation and q9 carries the needs_review caveat.
- [ ] **4.3 Baseline and harness.** `baseline_rag.py`, `harness.py`, seed questions. *Done when* `eval/report.md` has the seed-set table.
- [ ] **4.4 Generator.** `generate.py`. *Done when* seed 1337 produces episodes, labels and questions, and the harness runs on them.

### Day 5 — Sat 5 Dec: UI and deploy

- [ ] **5.1 Live graph.** Next.js, the SSE store, react-force-graph coloured by status. *Done when* a seed replay grows the graph live.
- [ ] **5.2 Timeline and chat.** *Done when* dragging the slider to 17 Feb changes the answer to 3.11, with its citation.
- [ ] **5.3 Decision log and explain.** Plus the resolve button. *Done when* clicking 3.12.4 shows its sources, decisions and rivals.
- [ ] **5.4 ★ Deploy.** Backend on Render or Railway with AuraDB, frontend on Vercel. *Done when* the public URL replays the seed. *Fallback:* polling `/memory/events?after=seq` if SSE breaks behind the proxy; record the demo locally either way.

### Day 6 — Sun 6 Dec: ship

- [ ] **6.1 Final eval.** 3 seeds; the results table goes into the README.
- [ ] **6.2 Demo video**, 3 minutes, following the script on the main tab.
- [ ] **6.3 Docs.** README, architecture diagrams, a disclosure of every third-party tool (Gemini, Neo4j, libraries), and a prior-art credit (Mem0, Zep).
- [ ] **6.4 ★ Submit by 18:00**, leaving buffer before the deadline. *Done when* the submission confirmation arrives.

### Cut list (drop in this order)

1. Larger generated dataset (keep the seed eval)
2. Decay
3. LangGraph (already out: plain functions)
4. LLM judge for refine (version rule only)
5. *New:* known_at transaction-time queries
6. *New:* R5 revival (keep human resolve)
7. *New:* 3-way split with t_end (2-way only)
8. *New:* SSE replay buffer (the UI refetches on reconnect)

### Next 3 hours (tonight, about 18:15–21:15)

1. **18:15–19:00 — Task 1.1.** Skeleton, compose, schema. Stop at the health curl.
2. **19:00–19:45 — Task 1.2.** Models, registry, confidence, timeparse, with their tests.
3. **19:45–21:15 — Task 1.3.** The engine and timeline with tests. Write the tests from the 1.1 table first, then make them pass. This is the heart of the project; if it runs over, it rolls into tomorrow morning ahead of 1.4.

Why this order: tonight's three tasks need no API key, no network and no UI. If they're done, the decision logic, which is most of the technical score, already works and is proven.
