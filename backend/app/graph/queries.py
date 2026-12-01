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
