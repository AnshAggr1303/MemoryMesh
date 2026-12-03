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
}

export interface Lane {
  key: string;
  name: string;
  noun: string;
  valid: { bars: Bar[]; marks: Mark[] };
  learned: { bars: Bar[]; marks: Mark[] };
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

export function buildLane(k: LaneKey, rows: ExplainResult[], end: number, withEntity: boolean): Lane {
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
      (t(f.recorded_at) > t(f.valid_from) + 86_400_000 ? ` · told ${day(t(f.recorded_at))}` : ""),
  }));
  const validMarks: Mark[] = rejected.map((f) => ({
    id: f.id,
    at: t(f.valid_from),
    tip: `“${f.value}” · rejected ${day(t(f.recorded_at))}`,
  }));

  // When learned: each belief lasts from the day memory heard it until the next one arrived.
  const byLearned = [...live].sort((a, b) => t(a.recorded_at) - t(b.recorded_at));
  const learned: Bar[] = byLearned.map((f, i) => {
    const next = byLearned[i + 1];
    return {
      id: f.id,
      from: t(f.recorded_at),
      to: next ? t(next.recorded_at) : end,
      label: f.value,
      kind: factKind(asView(f)),
      value: f.value,
      tip: `${f.value} · learned ${day(t(f.recorded_at))}`,
    };
  });
  const learnedMarks: Mark[] = rejected.map((f) => ({
    id: f.id,
    at: t(f.recorded_at),
    tip: `“${f.value}” · rejected ${day(t(f.recorded_at))}`,
  }));

  return {
    key: laneKeyOf(k),
    name: laneName(k, withEntity),
    noun: NOUN[k.predicate] ?? humanize(k.predicate),
    valid: { bars: valid, marks: validMarks },
    learned: { bars: learned, marks: learnedMarks },
    facts,
  };
}

// The value a lane shows at `at` in valid time; later claims about the past count (that's the point).
export function valueAt(lane: Lane, at: number): string | null {
  // Open-ended facts (no valid_to) still hold at the right edge of the slider.
  const hit = lane.facts.find(
    (f) => f.status !== "rejected" && t(f.valid_from) <= at && (!f.valid_to || at < t(f.valid_to)),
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
