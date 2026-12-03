// Pure reducer for the SSE stream (spec 2G): events apply idempotently by id, so a replay is safe.

export interface FactView {
  id: string;
  entity_id: string;
  entity_name: string;
  predicate: string;
  value: string;
  context: string;
  status: "current" | "historical" | "disputed" | "rejected" | "refined" | "stale";
  confidence: number;
  valid_from: string | null;
  valid_to: string | null;
  needs_review: boolean;
}

export interface StreamEvent {
  seq: number;
  type: string;
  at: string;
  payload: Record<string, unknown>;
}

export interface GraphEdge {
  from: string;
  to: string;
  type: string;
}

export interface GraphState {
  facts: Record<string, FactView>;
  entities: Record<string, string>; // id → name
  edges: Record<string, GraphEdge>;
  lastSeq: number;
}

export const emptyGraph: GraphState = { facts: {}, entities: {}, edges: {}, lastSeq: 0 };

const edgeKey = (e: GraphEdge) => `${e.type}|${e.from}|${e.to}`;

export interface GraphSnapshot {
  facts: FactView[];
  edges: GraphEdge[];
}

// The stored graph on page load. Anything the event stream already delivered wins: it is newer.
export function applySnapshot(state: GraphState, snap: GraphSnapshot): GraphState {
  const facts = { ...state.facts };
  const entities = { ...state.entities };
  for (const f of snap.facts) {
    if (!facts[f.id]) facts[f.id] = f;
    if (!entities[f.entity_id]) entities[f.entity_id] = f.entity_name;
  }
  const edges = { ...state.edges };
  for (const e of snap.edges) edges[edgeKey(e)] ??= e;
  return { ...state, facts, entities, edges };
}

export function applyEvent(state: GraphState, ev: StreamEvent): GraphState {
  if (ev.seq <= state.lastSeq) return state; // already applied
  const next: GraphState = { ...state, lastSeq: ev.seq };
  const p = ev.payload;
  switch (ev.type) {
    case "fact.upserted": {
      const f = p.fact as FactView;
      next.facts = { ...state.facts, [f.id]: f };
      next.entities = { ...state.entities, [f.entity_id]: f.entity_name };
      break;
    }
    case "edge.created": {
      const e = p as unknown as GraphEdge;
      next.edges = { ...state.edges, [edgeKey(e)]: e };
      break;
    }
    case "edge.removed": {
      const { [edgeKey(p as unknown as GraphEdge)]: _gone, ...rest } = state.edges;
      next.edges = rest;
      break;
    }
    case "dispute.resolved": {
      // the next fact.upserted carries the settled status; nothing to patch here
      break;
    }
    case "propagation.applied": {
      const deps = (p.dependents ?? []) as { id: string; confidence: number; status: string }[];
      const facts = { ...state.facts };
      for (const d of deps) {
        const f = facts[d.id];
        if (f) facts[d.id] = { ...f, confidence: d.confidence, needs_review: true };
      }
      next.facts = facts;
      break;
    }
  }
  return next;
}
