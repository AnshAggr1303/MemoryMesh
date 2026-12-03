import type { FactView, GraphState } from "./graph-store";

export type Kind = "entity" | "cur" | "stg" | "rev" | "past" | "rej";

export type ViewNode = {
  id: string;
  kind: Kind;
  label: string;
  key: string;
  tip: string;
};

export interface ViewEdge {
  id: string;
  source: string;
  target: string;
  label: string;
  kind: "link" | "faint" | "review";
}

// Verbs for the ABOUT edge; unknown predicates fall back to the humanised name.
const VERB: Record<string, string> = {
  runs_python: "runs",
  runs_postgres: "uses",
  verified_compatible: "uses library",
  owner_team: "owned by",
  deployed_region: "deployed in",
};

// Registry values are bare ('3.12.4'); the graph names them in full ('Python 3.12.4').
export const NOUN: Record<string, string> = { runs_python: "Python", runs_postgres: "Postgres" };

export const humanize = (s: string) => s.replace(/_/g, " ");

export function factKind(f: FactView): Kind {
  if (f.status === "rejected") return "rej";
  if (f.needs_review || f.status === "disputed") return "rev";
  if (f.status === "historical" || f.status === "stale" || f.status === "refined") return "past";
  return /stag/i.test(f.context) ? "stg" : "cur";
}

const fmt = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString("en", { month: "short", day: "numeric" }) : "";

function tipFor(f: FactView, kind: Kind): string {
  if (kind === "past") return `${fmt(f.valid_from)} – ${fmt(f.valid_to)}`;
  if (kind === "rej") return "rejected";
  const word = kind === "rev" ? "needs review" : "current";
  return `${word} · ${f.confidence.toFixed(2)}`;
}

export function deriveView(g: GraphState): { nodes: ViewNode[]; edges: ViewEdge[] } {
  const nodes: ViewNode[] = Object.entries(g.entities).map(([id, name]) => ({
    id,
    kind: "entity",
    label: name,
    key: "entity",
    tip: name,
  }));
  const hasFact = (id: string) => id in g.facts;
  for (const f of Object.values(g.facts)) {
    const kind = factKind(f);
    const ctx = f.context && f.context !== "prod" ? ` · ${f.context}` : "";
    nodes.push({ id: f.id, kind, label: `${NOUN[f.predicate] ?? ""} ${f.value}`.trim(), key: `${humanize(f.predicate)}${ctx}`, tip: tipFor(f, kind) });
  }

  const edges: ViewEdge[] = [];
  const older = new Set<string>(); // facts hanging off a newer one: no direct link to the entity
  for (const [id, e] of Object.entries(g.edges)) {
    if (!hasFact(e.from) || !hasFact(e.to)) continue;
    let source = e.from;
    let target = e.to;
    let label = "";
    let kind: ViewEdge["kind"] = "link";
    if (e.type === "SUPERSEDES") label = "replaced";
    else if (e.type === "REFINES") label = "refined from";
    else if (e.type === "REJECTED_BY") {
      // stored loser → winner; drawn winner → loser so it reads "won over"
      [source, target] = [e.to, e.from];
      label = "won over";
    } else if (e.type === "CONFLICTS_WITH") label = "disputes";
    else if (e.type === "SPLIT_FROM") label = "split from";
    else if (e.type === "DEPENDS_ON") {
      label = "verified on";
      kind = "review";
    } else continue;
    if (kind !== "review") older.add(target);
    if (g.facts[target].status === "historical" || g.facts[target].status === "rejected") kind = "faint";
    edges.push({ id, source, target, label, kind });
  }
  for (const f of Object.values(g.facts)) {
    if (older.has(f.id)) continue;
    edges.push({
      id: `about|${f.id}`,
      source: f.entity_id,
      target: f.id,
      label: VERB[f.predicate] ?? humanize(f.predicate),
      kind: "link",
    });
  }
  return { nodes, edges };
}
