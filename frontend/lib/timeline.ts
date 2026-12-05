// Pure helpers for the timeline page: history rows in, lanes of bars and marks out.
import type { ExplainResult } from "./api";
import { factKind, humanize, NOUN, type Kind } from "./graph-view";
import type { FactView } from "./graph-store";

export type TimeMode = "valid" | "learned";

export interface Bar {
  id: string;
  from: number; // ms
  to: number; // ms
  label: string;
  kind: Kind;
  tip: string;
  value: string;
}

export interface Mark {
  id: string;
  at: number;
  tip: string;
  kind: "rejected" | "correction";
}

export interface Band {
  from: number;
  to: number;
  label: string;
}

export interface Lane {
  key: string;
  name: string;
  noun: string;
  valid: { bars: Bar[]; marks: Mark[]; bands: Band[] };
  learned: { bars: Bar[]; marks: Mark[]; bands: Band[] };
  facts: ExplainResult["fact"][];
}

export interface LaneKey {
  entity: string;
  predicate: string;
  context: string;
}

const t = (iso: string) => new Date(iso).getTime();
const day = (ms: number) =>
  new Date(ms).toLocaleDateString("en", { month: "short", day: "numeric", timeZone: "UTC" });

export const laneKeyOf = (k: LaneKey) => `${k.entity}|${k.predicate}|${k.context}`;

export function laneName(k: LaneKey, withEntity: boolean): string {
  const ctx = /^(default|global|)$/i.test(k.context) ? "" : ` · ${k.context}`;
  return `${withEntity ? `${k.entity} ` : ""}${NOUN[k.predicate] ?? humanize(k.predicate)}${ctx}`;
}

const asView = (f: ExplainResult["fact"]): FactView => ({
  ...f,
  entity_name: "",
  status: f.status as FactView["status"],
});

const DAY = 86_400_000;
const month = (ms: number) => new Date(ms).toLocaleDateString("en", { month: "short", timeZone: "UTC" });

// The slider never goes past today, even if a fact is dated in the future.
export const asOfMax = (domainEnd: number, now: number) => Math.min(domainEnd, now);

export function buildLane(
  k: LaneKey,
  rows: ExplainResult[],
  end: number,
  withEntity: boolean,
  all: ExplainResult[] = rows,
): Lane {
  const facts = rows.map((r) => r.fact);
  const live = facts.filter((f) => f.status !== "rejected");
  const rejected = facts.filter((f) => f.status === "rejected");

  const valid: Bar[] = live.map((f) => ({
    id: f.id,
    from: t(f.valid_from),
    to: f.valid_to ? t(f.valid_to) : end,
    label: f.value,
    kind: factKind(asView(f)),
    value: f.value,
    tip:
      `${f.value} · ${day(t(f.valid_from))}${f.valid_to ? ` – ${day(t(f.valid_to))}` : " – now"}` +
      (t(f.recorded_at) > t(f.valid_from) + DAY ? ` · told ${day(t(f.recorded_at))}` : ""),
  }));

  // A flagged fact was fine until the thing it depends on was replaced; show both halves.
  for (const f of live.filter((x) => x.needs_review)) {
    const flagAt = firstDecision(all, "SUPERSEDE", t(f.valid_from));
    const i = valid.findIndex((b) => b.id === f.id);
    if (flagAt === null || i < 0) continue;
    const from = valid[i].from;
    valid.splice(
      i,
      1,
      { ...valid[i], id: `${f.id}|ok`, to: flagAt, label: "verified", kind: "past", tip: `verified · ${day(from)} – ${day(flagAt)}` },
      { ...valid[i], id: f.id, from: flagAt, label: "needs review", kind: "rev", tip: `needs review since ${day(flagAt)}` },
    );
  }

  const validMarks: Mark[] = rejected.map((f) => ({
    id: f.id,
    at: t(f.valid_from),
    kind: "rejected",
    tip: `“${f.value}” · rejected ${day(t(f.recorded_at))}`,
  }));

  const dates = (type: string) =>
    rows.flatMap((r) => r.decisions.filter((d) => d.type === type).map((d) => t(d.created_at))).sort((a, b) => a - b);
  const bands: Band[] = [];
  const [disputeAt] = dates("DISPUTE");
  if (disputeAt !== undefined) bands.push({ from: disputeAt, to: dates("RESOLVE").find((x) => x >= disputeAt) ?? end, label: "dispute" });

  // When learned: what memory believed was CURRENT, as it was told. Backfilled history is a correction, not a belief.
  // A split copy inherits the original's recording date, so only a fact first recorded by the backfill counts.
  const backfilled = (r: ExplainResult) => {
    const d = r.decisions[0];
    return d?.type === "BACKFILL" && t(r.fact.recorded_at) >= t(d.created_at);
  };
  const beliefs = rows
    .filter((r) => r.fact.status !== "rejected" && !backfilled(r))
    .sort((a, b) => t(a.fact.recorded_at) - t(b.fact.recorded_at))
    .map((r) => r.fact)
    .filter((f, i, arr) => i === 0 || f.value !== arr[i - 1].value);
  const learned: Bar[] = beliefs.map((f, i) => ({
    id: f.id,
    from: t(f.recorded_at),
    to: beliefs[i + 1] ? t(beliefs[i + 1].recorded_at) : end,
    label: f.value,
    kind: factKind(asView(f)),
    value: f.value,
    tip: `${f.value} · believed from ${day(t(f.recorded_at))}`,
  }));
  const learnedMarks: Mark[] = [
    ...rejected.map((f) => ({
      id: f.id,
      at: t(f.recorded_at),
      kind: "rejected" as const,
      tip: `“${f.value}” · rejected ${day(t(f.recorded_at))}`,
    })),
    ...rows.filter(backfilled).map((r) => ({
      id: r.fact.id,
      at: t(r.fact.recorded_at),
      kind: "correction" as const,
      tip: `corrected history: ${r.fact.value} in ${month(t(r.fact.valid_from))}`,
    })),
  ];

  return {
    key: laneKeyOf(k),
    name: laneName(k, withEntity),
    noun: NOUN[k.predicate] ?? humanize(k.predicate),
    valid: { bars: valid, marks: validMarks, bands },
    learned: { bars: learned, marks: learnedMarks, bands: [] },
    facts,
  };
}

// Heuristic: the history API carries no dependency link, so the first SUPERSEDE after the fact stands in for it.
// Earliest decision of a type after `since`, across every lane (the dependency lives in another lane).
function firstDecision(all: ExplainResult[], type: string, since: number): number | null {
  const ts = all.flatMap((r) => r.decisions.filter((d) => d.type === type).map((d) => t(d.created_at))).filter((x) => x > since);
  return ts.length ? Math.min(...ts) : null;
}

// The value a lane shows at `at`: only facts valid then and still believed (current or historical).
export function valueAt(lane: Lane, at: number): string | null {
  const hit = lane.facts.find(
    (f) =>
      (f.status === "current" || f.status === "historical") &&
      t(f.valid_from) <= at &&
      (!f.valid_to || at < t(f.valid_to)),
  );
  return hit ? hit.value : null;
}

export function domain(lanes: Lane[]): [number, number] {
  const all = lanes.flatMap((l) => l.facts.flatMap((f) => [t(f.valid_from), t(f.recorded_at), f.valid_to ? t(f.valid_to) : 0]));
  const times = all.filter((x) => x > 0);
  if (!times.length) return [0, 1];
  const lo = Math.min(...times);
  const hi = Math.max(...times);
  return [lo, hi + Math.max((hi - lo) * 0.06, 86_400_000)]; // a little room so the last bar has width
}

export function monthTicks([lo, hi]: [number, number]): { at: number; label: string }[] {
  const out: { at: number; label: string }[] = [];
  const d = new Date(lo);
  let cur = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1);
  while (cur < hi) {
    out.push({ at: cur, label: new Date(cur).toLocaleDateString("en", { month: "short", timeZone: "UTC" }) });
    const n = new Date(cur);
    cur = Date.UTC(n.getUTCFullYear(), n.getUTCMonth() + 1, 1);
  }
  return out;
}

export const BAR_COLORS: Record<Kind, [string, string]> = {
  cur: ["#DCE6FA", "#1E4FB8"],
  past: ["#EFEDE7", "#5F5C54"],
  stg: ["#DDF0E6", "#22704F"],
  rev: ["#F8EBC4", "#6E5000"],
  rej: ["#FBE3CF", "#9A4407"],
  entity: ["#EFEDE7", "#5F5C54"],
};
export const dayLabel = day;
