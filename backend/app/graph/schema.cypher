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
