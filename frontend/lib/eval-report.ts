// Types and formatters for the Evaluation page. Every number comes from eval/results_multiseed.json.
import raw from "../../eval/results_multiseed.json";

export interface Stat {
  mean: number;
  spread: number;
  min: number;
  max: number;
  n: number;
  per_seed: [number, number][];
}
export interface Group {
  seeds: number[];
  qa: Record<string, Record<string, Stat | null>>;
  errored: Record<string, number>;
  caveat: Record<string, [number, number][]>;
  stale: Record<string, [number, number][]>;
  decision_match: Record<string, Stat | null>;
}
export interface Report {
  schema_version: number;
  systems: { id: string; label: string }[];
  categories: string[];
  method: {
    freeze_commit: string;
    frozen: boolean;
    llm_model: string;
    embed_model: string;
    reproduce: string;
  };
  notes: string[];
  groups: { dev: Group; heldout: Group | null };
}

export const report = raw as unknown as Report;

// Display names and hover hints from docs/ui/Eval.dc.html.
export const CATEGORY_LABEL: Record<string, [string, string]> = {
  current: ["Current value", "What is X now?"],
  "as-of": ["As of a date", "What was X on Feb 17?"],
  context: ["Context", "prod vs staging"],
  conflict: ["Conflict & trust", "two sources disagree"],
  backfill: ["Backfill", "late news about the past"],
  dependency: ["Dependency", "X changed — is Y still valid?"],
};

export const pct = (x: number, digits = 1) => `${(100 * x).toFixed(digits)}%`;
// One run says nothing about spread, so n=1 shows no ± at all.
export const spreadText = (s: Stat) => (s.n > 1 ? `± ${(100 * s.spread).toFixed(1)}` : "n=1");
export const seedList = (g: Group) => g.seeds.join(", ");
export const sumPairs = (s: Stat | null) =>
  (s?.per_seed ?? []).reduce<[number, number]>((a, [p, t]) => [a[0] + p, a[1] + t], [0, 0]);
