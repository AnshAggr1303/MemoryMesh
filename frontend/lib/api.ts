// Typed client for the FastAPI backend (spec 1.5). Base URL and key come from env.
import type { GraphSnapshot } from "./graph-store";

const BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const KEY = process.env.NEXT_PUBLIC_API_KEY ?? "";

export type Scope = "session" | "user" | "org";

export interface EpisodeIn {
  text: string;
  source_name?: string;
  source_type?: string;
  occurred_at?: string;
}

export interface AddResult {
  episode_id: string;
  status: string;
  error: string | null;
  decisions: Record<string, unknown>[];
  created: boolean;
}

export interface EpisodeClaim {
  subject: string;
  predicate: string;
  object: string;
  context: string;
}

export interface EpisodeRow {
  id: string;
  text: string;
  source_name: string;
  source_type: string;
  trust: number;
  occurred_at: string;
  status: "pending" | "processing" | "done" | "failed";
  error?: string | null;
  decisions: { id: string; type: string; reason: string; claim: EpisodeClaim }[];
}

export interface SearchQuery {
  query: string;
  context?: string;
  as_of?: string;
  answer?: boolean;
}

export interface Health {
  neo4j: string;
  vector_indexes: number;
}

export interface ExplainDecision {
  id: string;
  type: string;
  rule_id: string;
  decided_by: "rule" | "llm" | "human";
  reason: string;
  created_at: string;
  seq: number;
}

export interface ExplainResult {
  fact: {
    id: string;
    entity_id: string;
    value: string;
    predicate: string;
    context: string;
    status: string;
    needs_review: boolean;
    confidence: number;
    valid_from: string;
    valid_to: string | null;
    recorded_at: string;
  };
  effective_confidence: number;
  decisions: ExplainDecision[];
}

export interface EpisodeRef {
  id: string;
  source_name: string;
  source_type: string;
  trust: number;
  occurred_at: string;
  text: string;
}

export interface SearchFact {
  fact: ExplainResult["fact"] & { value_norm: string };
  entity_name: string;
  score: number;
  effective_confidence: number;
  sources: EpisodeRef[];
  flags: ("disputed" | "needs_review" | "implicit_time")[];
}

export interface SearchResult {
  as_of: string;
  facts: SearchFact[];
  answer: { answer_value: string | null; answer_text: string; citations: string[]; caveats: string[] } | null;
}

export interface BaselineAnswer {
  answer_value: string | null;
  citations: string[];
  snippets: EpisodeRef[];
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(KEY ? { "X-API-Key": KEY } : {}),
      ...init?.headers,
    },
  });
  if (!res.ok) throw new ApiError(res.status, await res.text());
  return (await res.json()) as T;
}

export const api = {
  health: () => request<Health>("/admin/health"),
  add: (body: EpisodeIn, wait = false) =>
    request<AddResult>(`/memory/add?wait=${wait}`, { method: "POST", body: JSON.stringify(body) }),
  search: (body: SearchQuery) =>
    request<SearchResult>("/memory/search", { method: "POST", body: JSON.stringify(body) }),
  baselineAsk: (query: string) =>
    request<BaselineAnswer>("/baseline/ask", { method: "POST", body: JSON.stringify({ query }) }),
  history: (entity: string, predicate: string, context?: string) => {
    const q = new URLSearchParams({ entity, predicate, ...(context ? { context } : {}) });
    return request<ExplainResult[]>(`/memory/history?${q}`);
  },
  explain: (factId: string) => request<ExplainResult>(`/memory/explain?fact_id=${encodeURIComponent(factId)}`),
  episodes: () => request<EpisodeRow[]>("/memory/episodes"),
  replaySeed: () => request<{ added: number }>("/memory/replay-seed", { method: "POST" }),
  graph: () => request<GraphSnapshot>("/memory/graph"),
  // EventSource cannot send X-API-Key, so the stream is read with fetch and parsed by hand.
  streamEvents: async (
    onEvent: (type: string, data: string) => void,
    signal: AbortSignal,
  ): Promise<void> => {
    const res = await fetch(`${BASE}/memory/events?last_event_id=0`, {
      headers: KEY ? { "X-API-Key": KEY } : {},
      signal,
    });
    if (!res.ok || !res.body) throw new ApiError(res.status, await res.text());
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      buf += value;
      let end: number;
      while ((end = buf.indexOf("\n\n")) >= 0) {
        const block = buf.slice(0, end);
        buf = buf.slice(end + 2);
        let type = "message";
        const data: string[] = [];
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) type = line.slice(7);
          else if (line.startsWith("data: ")) data.push(line.slice(6));
        }
        if (data.length) onEvent(type, data.join("\n"));
      }
    }
  },
};
