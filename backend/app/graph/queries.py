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

# MERGE on the unique name_norm, so a race creates one entity, not two.
MERGE_ENTITY = """
MERGE (e:Entity {name_norm: $norm})
ON CREATE SET e.id = $id, e.name = $name, e.aliases = [], e.aliases_text = ''
RETURN e.id AS id
"""

ENTITY_NAMES = "MATCH (e:Entity) RETURN e.name AS name ORDER BY e.name"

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
ORDER BY d.created_at, d.id
"""
