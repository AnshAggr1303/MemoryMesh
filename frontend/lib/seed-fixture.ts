// Test support: the seed history as the API returns it (UTC), shared by the UI polish tests.
import type { EpisodeRef, ExplainDecision, ExplainResult, SearchFact } from "./api";
import type { FactView, GraphState } from "./graph-store";

export const ENTITY = "payments-api";
const iso = (md: string) => `2026-${md}T00:00:00Z`;
export const ms = (md: string) => new Date(iso(md)).getTime();

let seq = 0;
const decision = (type: string, rule_id: string, md: string): ExplainDecision => ({
  id: `d${++seq}`,
  type,
  rule_id,
  decided_by: "rule",
  reason: "",
  created_at: iso(md),
  seq,
});

function row(
  id: string,
  predicate: string,
  value: string,
  from: string,
  to: string | null,
  rec: string,
  status: string,
  decisions: ExplainDecision[],
  needs_review = false,
): ExplainResult {
  return {
    fact: {
      id,
      entity_id: "e1",
      value,
      predicate,
      context: "prod",
      status,
      needs_review,
      confidence: 0.9,
      valid_from: iso(from),
      valid_to: to ? iso(to) : null,
      recorded_at: iso(rec),
    },
    effective_confidence: 0.9,
    decisions,
  };
}

const py = "runs_python";
export const pythonRows: ExplainResult[] = [
  row("py310", py, "3.10", "01-05", "02-15", "01-05", "historical", [
    decision("NEW", "R1", "01-05"),
    decision("SUPERSEDE", "R11", "03-02"),
    decision("BACKFILL", "R12", "04-02"),
  ]),
  row("py311", py, "3.11", "02-15", "02-20", "04-02", "historical", [decision("BACKFILL", "R12", "04-02")]),
  row("py310b", py, "3.10", "02-20", "03-02", "01-05", "historical", []),
  row("py312", py, "3.12", "03-02", null, "03-02", "refined", []),
  row("py3124", py, "3.12.4", "03-02", null, "03-12", "current", []),
  row("py310i", py, "3.10", "03-10", null, "03-10", "rejected", []),
];

export const fooRows: ExplainResult[] = [
  row("foo", "verified_compatible", "foo", "01-20", null, "01-20", "current", [decision("NEW", "R1", "01-20")], true),
];

export const postgresRows: ExplainResult[] = [
  row("pg15", "runs_postgres", "15", "03-20", null, "03-20", "rejected", []),
  row("pg16", "runs_postgres", "16", "03-20", null, "03-20", "current", [
    decision("DISPUTE", "R10", "03-20"),
    decision("RESOLVE", "R13", "03-22"),
  ]),
];

export const allRows: ExplainResult[] = [...pythonRows, ...fooRows, ...postgresRows];

const fv = (r: ExplainResult): FactView => ({
  ...r.fact,
  entity_name: ENTITY,
  status: r.fact.status as FactView["status"],
});

const e = (type: string, from: string, to: string) => ({ type, from, to });
export const seedGraph: GraphState = {
  facts: Object.fromEntries(allRows.map((r) => [r.fact.id, fv(r)])),
  entities: { e1: ENTITY },
  edges: {
    a: e("SUPERSEDES", "py311", "py310"),
    b: e("SUPERSEDES", "py310b", "py311"),
    c: e("SUPERSEDES", "py3124", "py310b"),
    d: e("REFINES", "py3124", "py312"),
    f: e("DEPENDS_ON", "foo", "py310"),
    g: e("CONFLICTS_WITH", "pg16", "pg15"),
  },
  lastSeq: 0,
};

const src = (source_type: string, md: string): EpisodeRef => ({
  id: `ep-${source_type}`,
  source_name: source_type,
  source_type,
  trust: 0.8,
  occurred_at: iso(md),
  text: "",
});

function sfact(id: string, value: string, context: string, source: EpisodeRef): SearchFact {
  const r = row(id, py, value, "03-01", null, "03-01", "current", []);
  return {
    fact: { ...r.fact, context, value_norm: value },
    entity_name: ENTITY,
    score: 1,
    effective_confidence: 0.9,
    sources: [source, src("other_source", "01-01")],
    flags: [],
  };
}

export const prodCited = sfact("s1", "3.12.4", "prod", src("deploy_log", "03-12"));
export const stagingCited = sfact("s2", "3.13", "staging", src("health_check", "03-05"));
