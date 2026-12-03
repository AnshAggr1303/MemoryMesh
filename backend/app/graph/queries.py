"""Every Cypher statement as a named constant (spec 2C). Parameters only, never string-built."""

# --- write primitives, composed by write/apply.py -------------------------------------------

# Matching the Entity and Episode in the same statement means a missing one returns no row,
# which apply() turns into a LookupError instead of silently skipping the fact.
CREATE_FACT = """
MATCH (e:Entity {id: $entity_id}), (ep:Episode {id: $episode_id})
CREATE (n:Fact) SET n = $props
CREATE (n)-[:ABOUT]->(e)
CREATE (n)-[:FROM_SOURCE {at: $at}]->(ep)
RETURN n.id AS id
"""

UPDATE_FACT = """
MATCH (f:Fact {id: $id})
SET f += $fields
RETURN f.id AS id
"""

# Relationship types can't be parameters, so each allowed type has its own constant.
FACT_EDGES = {
    rel: (
        "MATCH (a:Fact {id: $from_id}), (b:Fact {id: $to_id}) "
        f"MERGE (a)-[r:{rel}]->(b) RETURN count(r) AS n"
    )
    for rel in ("SUPERSEDES", "REFINES", "REJECTED_BY", "CONFLICTS_WITH", "SPLIT_FROM", "REVIVES")
}

FACT_FROM_SOURCE = """
MATCH (a:Fact {id: $from_id}), (ep:Episode {id: $to_id})
MERGE (a)-[r:FROM_SOURCE]->(ep)
ON CREATE SET r.at = $at
RETURN count(r) AS n
"""

CREATE_DECISION = """
MATCH (ep:Episode {id: $episode_id})
CREATE (d:Decision) SET d = $props
CREATE (d)-[:FROM_EPISODE]->(ep)
RETURN d.id AS id
"""

DECISION_DECIDED = """
MATCH (d:Decision {id: $decision_id}), (f:Fact {id: $fact_id})
CREATE (d)-[:DECIDED]->(f)
RETURN count(*) AS n
"""

DECISION_AFFECTED = """
MATCH (d:Decision {id: $decision_id}), (f:Fact {id: $fact_id})
CREATE (d)-[:AFFECTED]->(f)
RETURN count(*) AS n
"""

# Rebuild a key's SUPERSEDES chain from scratch after any timeline change: simpler and safer
# than patching edges. `WITH count(*)` keeps one row alive even when nothing was deleted.
REBUILD_CHAIN = """
MATCH (:Fact {entity_id: $entity_id, predicate: $predicate, context: $context})
      -[r:SUPERSEDES]->()
DELETE r
WITH count(*) AS _
MATCH (f:Fact {entity_id: $entity_id, predicate: $predicate, context: $context})
WHERE f.status IN ['current', 'historical']
WITH f ORDER BY f.valid_from, f.recorded_at  // recorded_at breaks ties deterministically
WITH collect(f) AS fs
UNWIND range(1, size(fs) - 1) AS i
WITH fs[i] AS later, fs[i - 1] AS earlier
CREATE (later)-[:SUPERSEDES]->(earlier)
"""

# --- stage B: lock and candidates (spec 1.5, 2C) --------------------------------------------

# The MERGE + SET is the lock: writing the FactKey node takes Neo4j's exclusive lock until commit,
# so two transactions on the same (entity, predicate) queue behind each other.
LOCK_AND_CANDIDATES = """
MERGE (k:FactKey {key: $key})
SET k.touched = timestamp()
WITH k
MATCH (f:Fact {entity_id: $entity_id, predicate: $predicate})
WHERE f.status <> 'stale'
RETURN f {.*, embedding: null} AS fact
ORDER BY f.valid_from
"""

# Which source_names back each fact: R5 needs it to tell an independent source from a repeat.
FACT_SOURCES = """
MATCH (f:Fact)-[:FROM_SOURCE]->(ep:Episode)
WHERE f.id IN $ids
RETURN f.id AS id, collect(DISTINCT ep.source_name) AS sources
"""

# --- entities -------------------------------------------------------------------------------

FIND_ENTITY = """
MATCH (e:Entity)
WHERE e.name_norm = $norm OR $norm IN e.aliases
RETURN e.id AS id
LIMIT 1
"""

# MERGE on the unique name_norm, so a race creates one entity, not two. `embedding` is null when
# no embedder is configured, and Neo4j then stores nothing.
MERGE_ENTITY = """
MERGE (e:Entity {name_norm: $norm})
ON CREATE SET e.id = $id, e.name = $name, e.aliases = [], e.aliases_text = '',
              e.embedding = $embedding
RETURN e.id AS id
"""

# Candidate entities by name embedding. The index's own score is approximate (about 3e-4 off),
# so resolve.py recomputes the exact cosine from the stored vector.
NEAREST_ENTITIES = """
CALL db.index.vector.queryNodes('entity_vec', $k, $embedding)
YIELD node
RETURN node.id AS id, node.name_norm AS name_norm, node.embedding AS embedding
"""

ADD_ALIAS = """
MATCH (e:Entity {id: $id})
WITH e, CASE WHEN $alias IN e.aliases THEN e.aliases ELSE e.aliases + $alias END AS aliases
SET e.aliases = aliases, e.aliases_text = reduce(t = '', a IN aliases | t + a + ' ')
"""

ENTITY_NAMES = "MATCH (e:Entity) RETURN e.name AS name ORDER BY e.name"
# Names plus aliases: a question may use either, so the entity guard must accept both.
ENTITY_ALIASES = "MATCH (e:Entity) UNWIND coalesce(e.aliases, []) AS alias RETURN alias"

# --- episodes -------------------------------------------------------------------------------

# `created` is true only when this call's id won, so a duplicate content_hash returns the old one.
MERGE_EPISODE = """
MERGE (ep:Episode {content_hash: $content_hash})
ON CREATE SET ep += $props
RETURN ep {.*} AS ep, ep.id = $id AS created
"""

GET_EPISODE = "MATCH (ep:Episode {id: $id}) RETURN ep {.*} AS ep"

SET_EPISODE_STATUS = """
MATCH (ep:Episode {id: $id})
SET ep.status = $status, ep.error = $error
RETURN ep.id AS id
"""

EPISODE_DECISIONS = """
MATCH (d:Decision)-[:FROM_EPISODE]->(:Episode {id: $id})
RETURN d {.*} AS decision
ORDER BY d.created_at, d.seq, d.id
"""

LIST_EPISODES = """
MATCH (ep:Episode)
RETURN ep {.*} AS ep
ORDER BY ep.occurred_at DESC, ep.ingested_at DESC
"""

LIST_EPISODE_DECISIONS = """
MATCH (d:Decision)-[:FROM_EPISODE]->(ep:Episode)
RETURN ep.id AS episode_id, d {.*} AS decision
ORDER BY d.created_at, d.seq, d.id
"""


# --- recovery: propagation, dependencies, disputes (spec 1.4, 1.6, 2C) -----------------------


def propagate_query(depth: int) -> str:
    """Dependency propagation. Cypher can't parameterise a path length, so `depth` (an int,
    never user text) is formatted in. `newc` is computed before the SET so the stale check sees
    the halved value exactly once; `min(length(p))` gives one row per dependent."""
    return f"""
MATCH (base:Fact) WHERE base.id IN $base_ids
MATCH p = (dep:Fact)-[:DEPENDS_ON*1..{int(depth)}]->(base)
WHERE dep.status IN ['current', 'disputed'] AND NOT dep.id IN $base_ids
WITH dep, min(length(p)) AS hops
WITH dep, hops, dep.confidence * $factor AS newc
SET dep.pre_review_confidence = coalesce(dep.pre_review_confidence, dep.confidence),
    dep.confidence = newc,
    dep.needs_review = true,
    dep.status = CASE WHEN newc < $stale_floor THEN 'stale' ELSE dep.status END
RETURN dep.id AS id, hops, newc AS confidence, dep.status AS status
"""


# Candidate targets of a depends_on reference; the entity is looked up, never created. Closed and
# disputed facts qualify: a claim can rely on the version that held when it was written.
DEPENDENCY_TARGETS = """
MATCH (e:Entity) WHERE e.name_norm = $norm OR $norm IN e.aliases
MATCH (t:Fact {entity_id: e.id, predicate: $predicate})
WHERE t.status IN ['current', 'historical', 'disputed']
  AND t.id <> $fact_id
  AND ($value_norm IS NULL OR t.value_norm = $value_norm)
RETURN t.id AS id, t.context AS context
ORDER BY t.valid_from DESC
"""

LINK_DEPENDS_ON = """
MATCH (a:Fact {id: $from_id}), (b:Fact {id: $to_id})
MERGE (a)-[r:DEPENDS_ON]->(b)
RETURN count(r) AS n
"""

# Disputed pairs touching any of the given facts (both sides disputed, joined by CONFLICTS_WITH).
DISPUTED_PAIRS = """
MATCH (a:Fact)-[:CONFLICTS_WITH]-(b:Fact)
WHERE a.id IN $ids AND a.status = 'disputed' AND b.status = 'disputed'
RETURN a {.*, embedding: null} AS a, b {.*, embedding: null} AS b
"""

DISPUTE_PARTNERS = """
MATCH (w:Fact {id: $id})-[:CONFLICTS_WITH]-(l:Fact)
WHERE l.status = 'disputed'
RETURN l {.*, embedding: null} AS fact
"""

GET_FACT = "MATCH (f:Fact {id: $id}) RETURN f {.*, embedding: null} AS fact"

# The Decision of a human resolve hangs off the winner's most recent evidence episode.
LATEST_SOURCE_EPISODE = """
MATCH (:Fact {id: $id})-[:FROM_SOURCE]->(ep:Episode)
RETURN ep.id AS id
ORDER BY ep.occurred_at DESC
LIMIT 1
"""

ENTITY_NAME_OF_FACT = "MATCH (:Fact {id: $id})-[:ABOUT]->(e:Entity) RETURN e.name AS name"

GET_FACT_KEY = """
MATCH (f:Fact {id: $id})
RETURN f.entity_id AS entity_id, f.predicate AS predicate, f.context AS context
"""

# --- read path (spec 2C) ----------------------------------------------------------------------

# As-of filter: valid time, context and optional transaction time. `historical` is included on
# purpose: time does the filtering, not the status label. valid_to is exclusive.
AS_OF_FILTER = """
MATCH (f:Fact) WHERE f.id IN $ids
  AND f.status IN $statuses              // current, historical, disputed (+ stale if asked)
  AND f.valid_from <= $as_of
  AND (f.valid_to IS NULL OR f.valid_to > $as_of)
  AND ($context IS NULL OR f.context IN [$context, 'global'])
  AND ($known_at IS NULL OR (f.recorded_at <= $known_at
       AND (f.retracted_at IS NULL OR f.retracted_at > $known_at)))
MATCH (f)-[:ABOUT]->(e:Entity)
RETURN f {.*, embedding: null} AS fact, e.name AS entity,
  [(f)-[:FROM_SOURCE]->(ep:Episode) |
     ep {.id, .source_name, .source_type, .trust, .occurred_at, .text}] AS sources
"""

# --- event stream (spec 2G) -----------------------------------------------------------------

FACT_VIEWS = """
MATCH (f:Fact)-[:ABOUT]->(e:Entity) WHERE f.id IN $ids
RETURN f {.id, .entity_id, .predicate, .value, .context, .status, .confidence,
          .valid_from, .valid_to, .needs_review} AS f, e.name AS entity_name
"""

CHAIN_EDGES = """
MATCH (a:Fact {entity_id: $entity_id, predicate: $predicate, context: $context})
      -[:SUPERSEDES]->(b:Fact)
RETURN a.id AS a, b.id AS b
"""

# --- retrieval lists (spec 2C) ---------------------------------------------------------------

VECTOR_FACTS = """
CALL db.index.vector.queryNodes('fact_vec', $k, $qvec) YIELD node, score
RETURN node.id AS id ORDER BY score DESC
"""

TEXT_FACTS = """
CALL db.index.fulltext.queryNodes('fact_text', $q, {limit: $k}) YIELD node, score
RETURN node.id AS id ORDER BY score DESC
"""

# Names come from the parser (normalised); the predicate narrows the facts when it is set.
ENTITY_FACTS = """
MATCH (e:Entity) WHERE e.name_norm IN $names OR any(a IN e.aliases WHERE a IN $names)
MATCH (f:Fact {entity_id: e.id})
WHERE $predicate IS NULL OR f.predicate = $predicate
RETURN f.id AS id ORDER BY f.valid_from DESC, f.id
"""

# No entity named but a predicate is: every entity's facts of that predicate.
PREDICATE_FACTS = """
MATCH (f:Fact {predicate: $predicate})
RETURN f.id AS id ORDER BY f.valid_from DESC, f.id
"""

EXPAND_DEPENDS = """
MATCH (f:Fact) WHERE f.id IN $ids
MATCH (f)-[:DEPENDS_ON*1..%d]-(g:Fact)
RETURN DISTINCT g.id AS id
"""

SET_FACT_EMBEDDING = "MATCH (f:Fact {id: $id}) SET f.embedding = $embedding"

# --- history and explain (spec 2C) -----------------------------------------------------------

HISTORY = """
MATCH (e:Entity) WHERE e.name_norm = $entity OR $entity IN e.aliases
MATCH (f:Fact {entity_id: e.id, predicate: $predicate})
WHERE $context IS NULL OR f.context = $context
RETURN f {.*, embedding: null} AS fact,
  [(d:Decision)-[:DECIDED|AFFECTED]->(f) | d {.*}] AS decisions,
  [(f)-[:FROM_SOURCE]->(ep:Episode) | ep {.id, .source_name, .source_type, .trust,
                                           .occurred_at, .text}] AS sources,
  [(f)-[:SUPERSEDES|REFINES]->(p:Fact) | p {.*, embedding: null}] AS replaced,
  [(f)-[:CONFLICTS_WITH]-(c:Fact) | c {.*, embedding: null}] AS rivals,
  [(f)-[:DEPENDS_ON]->(b:Fact) | b {.*, embedding: null}] AS depends_on,
  [(x:Fact)-[:DEPENDS_ON]->(f) | x {.*, embedding: null}] AS dependents
ORDER BY f.valid_from, f.recorded_at
"""

EXPLAIN = """
MATCH (f:Fact {id: $id})
RETURN f {.*, embedding: null} AS fact,
  [(d:Decision)-[:DECIDED|AFFECTED]->(f) | d {.*}] AS decisions,
  [(f)-[:FROM_SOURCE]->(ep:Episode) | ep {.id, .source_name, .source_type, .trust,
                                           .occurred_at, .text}] AS sources,
  [(f)-[:SUPERSEDES|REFINES]->(p:Fact) | p {.*, embedding: null}] AS replaced,
  [(f)-[:CONFLICTS_WITH]-(c:Fact) | c {.*, embedding: null}] AS rivals,
  [(f)-[:DEPENDS_ON]->(b:Fact) | b {.*, embedding: null}] AS depends_on,
  [(x:Fact)-[:DEPENDS_ON]->(f) | x {.*, embedding: null}] AS dependents
"""

# Dependencies that explain a needs_review flag: what the fact relies on and no longer holds.
REVIEW_REASONS = """
MATCH (f:Fact)-[:DEPENDS_ON]->(b:Fact)-[:ABOUT]->(e:Entity)
WHERE f.id IN $ids AND b.status <> 'current'
RETURN f.id AS id, e.name AS entity, b.predicate AS predicate, b.value AS value,
       b.status AS status
"""

# Everything the home graph draws, for a page load before any event arrives.
GRAPH_FACTS = """
MATCH (f:Fact)-[:ABOUT]->(e:Entity)
RETURN f {.id, .entity_id, .predicate, .value, .context, .status, .confidence,
          .valid_from, .valid_to, .needs_review} AS f, e.name AS entity_name
ORDER BY f.id
"""

GRAPH_EDGES = """
MATCH (a:Fact)-[r:SUPERSEDES|REFINES|CONFLICTS_WITH|DEPENDS_ON]->(b:Fact)
RETURN a.id AS `from`, b.id AS `to`, type(r) AS type
UNION
MATCH (f:Fact)-[:ABOUT]->(e:Entity)
RETURN f.id AS `from`, e.id AS `to`, 'ABOUT' AS type
"""
