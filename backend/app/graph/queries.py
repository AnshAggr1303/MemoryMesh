"""Every Cypher statement as a named constant (spec 2C). Parameters only, never string-built.

Every statement filters on `$workspace_id` (task 7.4); app/graph/repo.py is the only caller and
refuses to run without one. `coalesce(.., 'default')` lets data written before scoping, which has
no workspace_id, belong to the default workspace.
"""


def _ws(var: str) -> str:
    return f"coalesce({var}.workspace_id, 'default') = $workspace_id"


def _own(var: str) -> str:
    """Same FactKey scope: workspace facts together, one user's facts together."""
    return f"coalesce({var}.scope, 'workspace') = $scope AND coalesce({var}.user_id, '') = $user_id"


# Facts a reader may see: workspace facts, plus the user's own user-scope facts.
def _visible(var: str) -> str:
    return f"(coalesce({var}.scope, 'workspace') = 'workspace' OR {var}.user_id = $user_id)"


# Episodes a reader may see: workspace-scope ones, plus the user's own.
def _ep_visible(var: str) -> str:
    return f"(coalesce({var}.scope, 'workspace') = 'workspace' OR {var}.user_id = $user_id)"


_FACT_VIEW = """f {.id, .entity_id, .predicate, .value, .context, .status, .confidence,
          .valid_from, .valid_to, .needs_review}"""

_SOURCE_MAP = "{.id, .source_name, .source_type, .trust, .occurred_at, .text}"

# --- write primitives, composed by write/apply.py -------------------------------------------

# Matching the Entity and Episode in the same statement means a missing one returns no row,
# which apply() turns into a LookupError instead of silently skipping the fact.
CREATE_FACT = f"""
MATCH (e:Entity {{id: $entity_id}}), (ep:Episode {{id: $episode_id}})
WHERE {_ws("e")} AND {_ws("ep")}
CREATE (n:Fact) SET n = $props, n.workspace_id = $workspace_id
CREATE (n)-[:ABOUT]->(e)
CREATE (n)-[:FROM_SOURCE {{at: $at}}]->(ep)
RETURN n.id AS id
"""

UPDATE_FACT = f"""
MATCH (f:Fact {{id: $id}})
WHERE {_ws("f")}
SET f += $fields
RETURN f.id AS id
"""

# Relationship types can't be parameters, so each allowed type has its own constant.
FACT_EDGES = {
    rel: (
        f"MATCH (a:Fact {{id: $from_id}}), (b:Fact {{id: $to_id}}) "
        f"WHERE {_ws('a')} AND {_ws('b')} "
        f"MERGE (a)-[r:{rel}]->(b) RETURN count(r) AS n"
    )
    for rel in ("SUPERSEDES", "REFINES", "REJECTED_BY", "CONFLICTS_WITH", "SPLIT_FROM", "REVIVES")
}

FACT_FROM_SOURCE = f"""
MATCH (a:Fact {{id: $from_id}}), (ep:Episode {{id: $to_id}})
WHERE {_ws("a")} AND {_ws("ep")}
MERGE (a)-[r:FROM_SOURCE]->(ep)
ON CREATE SET r.at = $at
RETURN count(r) AS n
"""

CREATE_DECISION = f"""
MATCH (ep:Episode {{id: $episode_id}})
WHERE {_ws("ep")}
CREATE (d:Decision) SET d = $props, d.workspace_id = $workspace_id
CREATE (d)-[:FROM_EPISODE]->(ep)
RETURN d.id AS id
"""

DECISION_DECIDED = f"""
MATCH (d:Decision {{id: $decision_id}}), (f:Fact {{id: $fact_id}})
WHERE {_ws("d")} AND {_ws("f")}
CREATE (d)-[:DECIDED]->(f)
RETURN count(*) AS n
"""

DECISION_AFFECTED = f"""
MATCH (d:Decision {{id: $decision_id}}), (f:Fact {{id: $fact_id}})
WHERE {_ws("d")} AND {_ws("f")}
CREATE (d)-[:AFFECTED]->(f)
RETURN count(*) AS n
"""

# Rebuild a key's SUPERSEDES chain from scratch after any timeline change: simpler and safer
# than patching edges. `WITH count(*)` keeps one row alive even when nothing was deleted.
REBUILD_CHAIN = f"""
MATCH (f:Fact {{entity_id: $entity_id, predicate: $predicate, context: $context}})
      -[r:SUPERSEDES]->()
WHERE {_ws("f")} AND {_own("f")}
DELETE r
WITH count(*) AS _
MATCH (f:Fact {{entity_id: $entity_id, predicate: $predicate, context: $context}})
WHERE {_ws("f")} AND {_own("f")} AND f.status IN ['current', 'historical']
WITH f ORDER BY f.valid_from, f.recorded_at  // recorded_at breaks ties deterministically
WITH collect(f) AS fs
UNWIND range(1, size(fs) - 1) AS i
WITH fs[i] AS later, fs[i - 1] AS earlier
CREATE (later)-[:SUPERSEDES]->(earlier)
"""

# --- stage B: lock and candidates (spec 1.5, 2C) --------------------------------------------

# The MERGE + SET is the lock: writing the FactKey node takes Neo4j's exclusive lock until commit,
# so two transactions on the same (workspace, scope, entity, predicate) queue behind each other.
# Candidates are the facts of the claim's own scope only: that is what keeps conflicts in-scope.
LOCK_AND_CANDIDATES = f"""
MERGE (k:FactKey {{key: $key}})
SET k.touched = timestamp(), k.workspace_id = $workspace_id
WITH k
MATCH (f:Fact {{entity_id: $entity_id, predicate: $predicate}})
WHERE {_ws("f")} AND {_own("f")} AND f.status <> 'stale'
RETURN f {{.*, embedding: null}} AS fact
ORDER BY f.valid_from
"""

# The same lock for a fact that already exists (a human resolve).
LOCK_KEY = """
MERGE (k:FactKey {key: $key})
SET k.touched = timestamp(), k.workspace_id = $workspace_id
"""

# Which source_names back each fact: R5 needs it to tell an independent source from a repeat.
FACT_SOURCES = f"""
MATCH (f:Fact)-[:FROM_SOURCE]->(ep:Episode)
WHERE {_ws("f")} AND {_ws("ep")} AND f.id IN $ids
RETURN f.id AS id, collect(DISTINCT ep.source_name) AS sources
"""

# --- entities -------------------------------------------------------------------------------

FIND_ENTITY = f"""
MATCH (e:Entity)
WHERE {_ws("e")} AND (e.name_norm = $norm OR $norm IN e.aliases)
RETURN e.id AS id
LIMIT 1
"""

# MERGE on the unique (workspace_id, name_norm), so a race creates one entity, not two.
# `embedding` is null when no embedder is configured, and Neo4j then stores nothing.
MERGE_ENTITY = """
MERGE (e:Entity {workspace_id: $workspace_id, name_norm: $norm})
ON CREATE SET e.id = $id, e.name = $name, e.aliases = [], e.aliases_text = '',
              e.embedding = $embedding
RETURN e.id AS id
"""

# Candidate entities by name embedding. The index's own score is approximate (about 3e-4 off),
# so resolve.py recomputes the exact cosine from the stored vector. `mine` marks our own rows;
# graph/lookup.py widens k until enough of them came back.
NEAREST_ENTITIES = f"""
CALL db.index.vector.queryNodes('entity_vec', $k, $embedding)
YIELD node
RETURN node.id AS id, node.name_norm AS name_norm, node.embedding AS embedding,
       {_ws("node")} AS mine
"""

ADD_ALIAS = f"""
MATCH (e:Entity {{id: $id}})
WHERE {_ws("e")}
WITH e, CASE WHEN $alias IN e.aliases THEN e.aliases ELSE e.aliases + $alias END AS aliases
SET e.aliases = aliases, e.aliases_text = reduce(t = '', a IN aliases | t + a + ' ')
"""

ENTITY_NAMES = f"MATCH (e:Entity) WHERE {_ws('e')} RETURN e.name AS name ORDER BY e.name"
# Names plus aliases: a question may use either, so the entity guard must accept both.
ENTITY_ALIASES = (
    f"MATCH (e:Entity) WHERE {_ws('e')} UNWIND coalesce(e.aliases, []) AS alias RETURN alias"
)

# --- episodes -------------------------------------------------------------------------------

# `created` is true only when this call's id won, so a duplicate content_hash returns the old one.
# The hash includes the workspace (see ingest), so this MERGE never meets another workspace's
# episode even though it matches on the hash alone.
MERGE_EPISODE = """
MERGE (ep:Episode {content_hash: $content_hash})
ON CREATE SET ep += $props, ep.workspace_id = $workspace_id
RETURN ep {.*} AS ep, ep.id = $id AS created
"""

GET_EPISODE = f"MATCH (ep:Episode {{id: $id}}) WHERE {_ws('ep')} RETURN ep {{.*}} AS ep"

SET_EPISODE_STATUS = f"""
MATCH (ep:Episode {{id: $id}})
WHERE {_ws("ep")}
SET ep.status = $status, ep.error = $error
RETURN ep.id AS id
"""

EPISODE_DECISIONS = f"""
MATCH (d:Decision)-[:FROM_EPISODE]->(ep:Episode {{id: $id}})
WHERE {_ws("d")} AND {_ws("ep")}
RETURN d {{.*}} AS decision
ORDER BY d.created_at, d.seq, d.id
"""

LIST_EPISODES = f"""
MATCH (ep:Episode)
WHERE {_ws("ep")} AND {_ep_visible("ep")}
RETURN ep {{.*}} AS ep
ORDER BY ep.occurred_at DESC, ep.ingested_at DESC
"""

LIST_EPISODE_DECISIONS = f"""
MATCH (d:Decision)-[:FROM_EPISODE]->(ep:Episode)
WHERE {_ws("d")} AND {_ws("ep")} AND {_ep_visible("ep")}
RETURN ep.id AS episode_id, d {{.*}} AS decision
ORDER BY d.created_at, d.seq, d.id
"""

# --- forgetting a user (task 7.4) -----------------------------------------------------------
# Order matters: decisions and user facts first, then the episodes they hang off. Workspace facts
# the user corroborated only lose their FROM_SOURCE edge (DETACH), never the fact.

DELETE_USER_DECISIONS = f"""
MATCH (d:Decision)-[:FROM_EPISODE]->(ep:Episode)
WHERE {_ws("d")} AND {_ws("ep")} AND ep.user_id = $user_id
WITH DISTINCT d DETACH DELETE d
RETURN count(*) AS n
"""

DELETE_USER_FACTS = f"""
MATCH (f:Fact)
WHERE {_ws("f")} AND f.scope = 'user' AND f.user_id = $user_id
DETACH DELETE f
RETURN count(*) AS n
"""

DELETE_USER_EPISODES = f"""
MATCH (ep:Episode)
WHERE {_ws("ep")} AND ep.user_id = $user_id
DETACH DELETE ep
RETURN count(*) AS n
"""

# Workspace facts a user's episodes back, with every source and what each source claimed, read
# before the delete so the lost evidence can be taken out of their confidence.
USER_SOURCED_FACTS = f"""
MATCH (f:Fact)
WHERE {_ws("f")} AND coalesce(f.scope, 'workspace') = 'workspace'
  AND EXISTS {{ (f)-[:FROM_SOURCE]->(u:Episode) WHERE {_ws("u")} AND u.user_id = $user_id }}
RETURN f.id AS id, f.confidence AS confidence, f.pre_review_confidence AS pre_review,
  [(f)-[:FROM_SOURCE]->(ep:Episode) WHERE {_ws("ep")} | {{
    user_id: ep.user_id, trust: ep.trust,
    claims: [(d:Decision)-[:FROM_EPISODE]->(ep) WHERE (d)-[:DECIDED|AFFECTED]->(f) | d.claim]
  }}] AS sources
"""

# --- recovery: propagation, dependencies, disputes (spec 1.4, 1.6, 2C) -----------------------


def propagate_query(depth: int) -> str:
    """Dependency propagation. Cypher can't parameterise a path length, so `depth` (an int,
    never user text) is formatted in. `newc` is computed before the SET so the stale check sees
    the halved value exactly once; `min(length(p))` gives one row per dependent."""
    return f"""
MATCH (base:Fact) WHERE {_ws("base")} AND base.id IN $base_ids
MATCH p = (dep:Fact)-[:DEPENDS_ON*1..{int(depth)}]->(base)
WHERE {_ws("dep")} AND dep.status IN ['current', 'disputed'] AND NOT dep.id IN $base_ids
WITH dep, min(length(p)) AS hops
WITH dep, hops, dep.confidence * $factor AS newc
SET dep.pre_review_confidence = coalesce(dep.pre_review_confidence, dep.confidence),
    dep.confidence = newc,
    dep.needs_review = true,
    dep.status = CASE WHEN newc < $stale_floor THEN 'stale' ELSE dep.status END
RETURN dep.id AS id, hops, newc AS confidence, dep.status AS status
"""


# Candidate targets of a depends_on reference; the entity is looked up, never created. Closed and
# disputed facts qualify: a claim can rely on the version that held when it was written. A fact
# may rely on workspace facts and on its own user's facts, never on another user's.
DEPENDENCY_TARGETS = f"""
MATCH (e:Entity) WHERE {_ws("e")} AND (e.name_norm = $norm OR $norm IN e.aliases)
MATCH (t:Fact {{entity_id: e.id, predicate: $predicate}})
WHERE {_ws("t")} AND {_visible("t")}
  AND t.status IN ['current', 'historical', 'disputed']
  AND t.id <> $fact_id
  AND ($value_norm IS NULL OR t.value_norm = $value_norm)
RETURN t.id AS id, t.context AS context
ORDER BY t.valid_from DESC
"""

LINK_DEPENDS_ON = f"""
MATCH (a:Fact {{id: $from_id}}), (b:Fact {{id: $to_id}})
WHERE {_ws("a")} AND {_ws("b")}
MERGE (a)-[r:DEPENDS_ON]->(b)
RETURN count(r) AS n
"""

# Disputed pairs touching any of the given facts (both sides disputed, joined by CONFLICTS_WITH).
DISPUTED_PAIRS = f"""
MATCH (a:Fact)-[:CONFLICTS_WITH]-(b:Fact)
WHERE {_ws("a")} AND {_ws("b")}
  AND a.id IN $ids AND a.status = 'disputed' AND b.status = 'disputed'
RETURN a {{.*, embedding: null}} AS a, b {{.*, embedding: null}} AS b
"""

DISPUTE_PARTNERS = f"""
MATCH (w:Fact {{id: $id}})-[:CONFLICTS_WITH]-(l:Fact)
WHERE {_ws("w")} AND {_ws("l")} AND l.status = 'disputed'
RETURN l {{.*, embedding: null}} AS fact
"""

GET_FACT = f"MATCH (f:Fact {{id: $id}}) WHERE {_ws('f')} RETURN f {{.*, embedding: null}} AS fact"

# The Decision of a human resolve hangs off the winner's most recent evidence episode.
LATEST_SOURCE_EPISODE = f"""
MATCH (f:Fact {{id: $id}})-[:FROM_SOURCE]->(ep:Episode)
WHERE {_ws("f")} AND {_ws("ep")}
RETURN ep.id AS id
ORDER BY ep.occurred_at DESC
LIMIT 1
"""

ENTITY_NAME_OF_FACT = f"""
MATCH (f:Fact {{id: $id}})-[:ABOUT]->(e:Entity)
WHERE {_ws("f")} AND {_ws("e")}
RETURN e.name AS name
"""

GET_FACT_KEY = f"""
MATCH (f:Fact {{id: $id}})
WHERE {_ws("f")}
RETURN f.entity_id AS entity_id, f.predicate AS predicate, f.context AS context,
       coalesce(f.scope, 'workspace') AS scope, coalesce(f.user_id, '') AS user_id
"""

# --- read path (spec 2C) ----------------------------------------------------------------------

# As-of filter: valid time, context and optional transaction time. `historical` is included on
# purpose: time does the filtering, not the status label. valid_to is exclusive.
# Scope: `workspace` = workspace facts; `user` = those plus this user's own; `session` = facts
# with a source episode from that session.
AS_OF_FILTER = f"""
MATCH (f:Fact) WHERE {_ws("f")} AND f.id IN $ids
  AND f.status IN $statuses              // current, historical, disputed (+ stale if asked)
  AND f.valid_from <= $as_of
  AND (f.valid_to IS NULL OR f.valid_to > $as_of)
  AND ($context IS NULL OR f.context IN [$context, 'global'])
  AND ($known_at IS NULL OR (f.recorded_at <= $known_at
       AND (f.retracted_at IS NULL OR f.retracted_at > $known_at)))
  AND (
    ($read_scope = 'workspace' AND coalesce(f.scope, 'workspace') = 'workspace')
    OR ($read_scope = 'user' AND {_visible("f")})
    OR ($read_scope = 'session' AND {_visible("f")}
        AND any(sid IN [(f)-[:FROM_SOURCE]->(s:Episode) | s.session_id] WHERE sid = $session_id))
  )
MATCH (f)-[:ABOUT]->(e:Entity)
WHERE {_ws("e")}
RETURN f {{.*, embedding: null}} AS fact, e.name AS entity,
  [(f)-[:FROM_SOURCE]->(ep:Episode) | ep {_SOURCE_MAP}] AS sources
"""

# --- event stream (spec 2G) -----------------------------------------------------------------

FACT_VIEWS = f"""
MATCH (f:Fact)-[:ABOUT]->(e:Entity)
WHERE {_ws("f")} AND {_ws("e")} AND f.id IN $ids
RETURN {_FACT_VIEW} AS f, e.name AS entity_name
"""

CHAIN_EDGES = f"""
MATCH (a:Fact {{entity_id: $entity_id, predicate: $predicate, context: $context}})
      -[:SUPERSEDES]->(b:Fact)
WHERE {_ws("a")} AND {_ws("b")} AND {_own("a")}
RETURN a.id AS a, b.id AS b
"""

# --- retrieval lists (spec 2C) ---------------------------------------------------------------

# `mine` marks this workspace's rows; graph/lookup.py widens k so other workspaces never crowd out.
VECTOR_FACTS = f"""
CALL db.index.vector.queryNodes('fact_vec', $k, $qvec) YIELD node, score
RETURN node.id AS id, {_ws("node")} AS mine ORDER BY score DESC
"""

TEXT_FACTS = f"""
CALL db.index.fulltext.queryNodes('fact_text', $q, {{limit: $k}}) YIELD node, score
RETURN node.id AS id, {_ws("node")} AS mine ORDER BY score DESC
"""

# Names come from the parser (normalised); the predicate narrows the facts when it is set.
ENTITY_FACTS = f"""
MATCH (e:Entity)
WHERE {_ws("e")} AND (e.name_norm IN $names OR any(a IN e.aliases WHERE a IN $names))
MATCH (f:Fact {{entity_id: e.id}})
WHERE {_ws("f")} AND ($predicate IS NULL OR f.predicate = $predicate)
RETURN f.id AS id ORDER BY f.valid_from DESC, f.id
"""

# No entity named but a predicate is: every entity's facts of that predicate.
PREDICATE_FACTS = f"""
MATCH (f:Fact {{predicate: $predicate}})
WHERE {_ws("f")}
RETURN f.id AS id ORDER BY f.valid_from DESC, f.id
"""

EXPAND_DEPENDS = f"""
MATCH (f:Fact) WHERE {_ws("f")} AND f.id IN $ids
MATCH (f)-[:DEPENDS_ON*1..%d]-(g:Fact)
WHERE {_ws("g")}
RETURN DISTINCT g.id AS id
"""

SET_FACT_EMBEDDING = f"MATCH (f:Fact {{id: $id}}) WHERE {_ws('f')} SET f.embedding = $embedding"

# --- history and explain (spec 2C) -----------------------------------------------------------


def _ep_of_decision() -> str:
    """A decision is shown only when the episode it came from is visible to the reader."""
    return "any(src IN [(d)-[:FROM_EPISODE]->(e2:Episode) | e2] WHERE " + _ep_visible("src") + ")"


_FACT_DETAIL = f"""
RETURN f {{.*, embedding: null}} AS fact,
  [(d:Decision)-[:DECIDED|AFFECTED]->(f) WHERE {_ep_of_decision()} | d {{.*}}] AS decisions,
  [(f)-[:FROM_SOURCE]->(ep:Episode) WHERE {_ep_visible("ep")} | ep {_SOURCE_MAP}] AS sources,
  [(f)-[:SUPERSEDES|REFINES]->(p:Fact) WHERE {_visible("p")} | p {{.*, embedding: null}}]
    AS replaced,
  [(f)-[:CONFLICTS_WITH]-(c:Fact) WHERE {_visible("c")} | c {{.*, embedding: null}}] AS rivals,
  [(f)-[:DEPENDS_ON]->(b:Fact) WHERE {_visible("b")} | b {{.*, embedding: null}}] AS depends_on,
  [(x:Fact)-[:DEPENDS_ON]->(f) WHERE {_visible("x")} | x {{.*, embedding: null}}] AS dependents
"""

HISTORY = f"""
MATCH (e:Entity) WHERE {_ws("e")} AND (e.name_norm = $entity OR $entity IN e.aliases)
MATCH (f:Fact {{entity_id: e.id, predicate: $predicate}})
WHERE {_ws("f")} AND {_visible("f")} AND ($context IS NULL OR f.context = $context)
{_FACT_DETAIL}
ORDER BY f.valid_from, f.recorded_at
"""

EXPLAIN = f"""
MATCH (f:Fact {{id: $id}})
WHERE {_ws("f")} AND {_visible("f")}
{_FACT_DETAIL}
"""

# Dependencies that explain a needs_review flag: what the fact relies on and no longer holds.
REVIEW_REASONS = f"""
MATCH (f:Fact)-[:DEPENDS_ON]->(b:Fact)-[:ABOUT]->(e:Entity)
WHERE {_ws("f")} AND {_ws("b")} AND {_ws("e")} AND f.id IN $ids AND b.status <> 'current'
RETURN f.id AS id, e.name AS entity, b.predicate AS predicate, b.value AS value,
       b.status AS status
"""

# Everything the home graph draws, for a page load before any event arrives.
GRAPH_FACTS = f"""
MATCH (f:Fact)-[:ABOUT]->(e:Entity)
WHERE {_ws("f")} AND {_ws("e")} AND {_visible("f")}
RETURN {_FACT_VIEW} AS f, e.name AS entity_name
ORDER BY f.id
"""

GRAPH_EDGES = f"""
MATCH (a:Fact)-[r:SUPERSEDES|REFINES|CONFLICTS_WITH|DEPENDS_ON]->(b:Fact)
WHERE {_ws("a")} AND {_ws("b")} AND {_visible("a")} AND {_visible("b")}
RETURN a.id AS `from`, b.id AS `to`, type(r) AS type
UNION
MATCH (f:Fact)-[:ABOUT]->(e:Entity)
WHERE {_ws("f")} AND {_ws("e")} AND {_visible("f")}
RETURN f.id AS `from`, e.id AS `to`, 'ABOUT' AS type
"""
