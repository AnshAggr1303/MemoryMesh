// Pure helpers for the Episodes page: label, colour and filter of an episode by its decisions.
import type { EpisodeRow, EpisodeClaim } from "./api";

export type EpisodeFilter = "all" | "conflicts" | "rejected";

const OPS: Record<string, { label: string; color: string }> = {
  NEW: { label: "New", color: "#2B59C3" },
  COEXIST: { label: "Coexists", color: "#2E8A63" },
  DUPLICATE: { label: "Confirmed", color: "#8E8A80" },
  REVIVE: { label: "Revived", color: "#2B59C3" },
  REJECT: { label: "Rejected", color: "#A3324A" },
  REFINE: { label: "Refined", color: "#4F5F78" },
  DISPUTE: { label: "Disputed", color: "#B4540A" },
  SUPERSEDE: { label: "Replaced", color: "#5E44A8" },
  BACKFILL: { label: "Backfill", color: "#5E44A8" },
  RESOLVE: { label: "Resolved", color: "#2B59C3" },
};

const CONFLICTS = new Set(["REJECT", "DISPUTE", "SUPERSEDE", "BACKFILL", "RESOLVE"]);

export function opOf(ep: EpisodeRow): { label: string; color: string } {
  if (ep.status === "failed") return { label: "Failed", color: "#A3324A" };
  const d = ep.decisions[0];
  if (!d) return ep.status === "done" ? { label: "No claim", color: "#8E8A80" } : { label: "Working…", color: "#8E8A80" };
  return OPS[d.type] ?? { label: d.type, color: "#8E8A80" };
}

export function filterEpisodes(rows: EpisodeRow[], f: EpisodeFilter): EpisodeRow[] {
  if (f === "conflicts") return rows.filter((r) => r.decisions.some((d) => CONFLICTS.has(d.type)));
  if (f === "rejected") return rows.filter((r) => r.decisions.some((d) => d.type === "REJECT"));
  return rows;
}

export function claimLine(c: EpisodeClaim): string {
  const ctx = c.context && c.context !== "global" ? ` · ${c.context}` : "";
  return `${c.predicate}${ctx} = ${c.object}`;
}
