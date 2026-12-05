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

// A value that came back after being replaced is a second fact; name what it followed.
function labelFor(g: GraphState, f: FactView): string {
  const base = `${NOUN[f.predicate] ?? ""} ${f.value}`.trim();
  const twin = Object.values(g.facts).some(
    (o) => o.id !== f.id && o.status !== "rejected" && o.predicate === f.predicate && o.context === f.context && o.value === f.value && (o.valid_from ?? "") < (f.valid_from ?? ""),
  );
  if (!twin) return base;
  const e = Object.values(g.edges).find((x) => x.type === "SUPERSEDES" && x.from === f.id);
  const prev = e ? g.facts[e.to] : undefined;
  return prev ? `${base} (after ${prev.value})` : base;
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
    nodes.push({ id: f.id, kind, label: labelFor(g, f), key: `${humanize(f.predicate)}${ctx}`, tip: tipFor(f, kind) });
  }

  const edges: ViewEdge[] = [];
  const older = new Set<string>(); // facts hanging off a newer one: no direct link to the entity
  // A refinement supersedes through the fact it refined, so history reads as one chain.
  const refines = new Map<string, string>();
  for (const e of Object.values(g.edges)) if (e.type === "REFINES") refines.set(e.from, e.to);
  for (const [id, e] of Object.entries(g.edges)) {
    if (!hasFact(e.from) || !hasFact(e.to)) continue;
    let source = e.type === "SUPERSEDES" && refines.has(e.from) && hasFact(refines.get(e.from)!) ? refines.get(e.from)! : e.from;
    let target = e.to;
    let label = "";
    let kind: ViewEdge["kind"] = "link";
    if (e.type === "SUPERSEDES") label = "replaced";
    else if (e.type === "REFINES") label = "refined from";
    else if (e.type === "REJECTED_BY") {
      // stored loser → winner; drawn winner → loser so it reads "won over"
      [source, target] = [e.to, e.from];
      label = "won over";
    } else if (e.type === "CONFLICTS_WITH") {
      // once resolved, the winner is drawn over the rejected loser
      const loser = [e.from, e.to].find((x) => g.facts[x].status === "rejected");
      if (loser) {
        [source, target] = [loser === e.from ? e.to : e.from, loser];
        label = "won over";
      } else label = "disputes";
    }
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
