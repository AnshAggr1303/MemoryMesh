// Pure helpers for the search palette: answer text and source chips.
import type { SearchFact } from "./api";

const day = (iso: string) => new Date(iso).toLocaleDateString("en", { month: "short", day: "numeric", timeZone: "UTC" });

// The model cites facts as [F1]; the reader never needs to see those.
export const stripMarkers = (s: string) => s.replace(/\s*\[F\d+\]/g, "").trim();

export interface Chip {
  id: string;
  source: string;
  date: string;
  label: string;
}

// One chip per cited fact, pairing its value with its own best source (never another fact's).
export function buildChips(cited: SearchFact[]): Chip[] {
  return cited.flatMap((f) => {
    const s = f.sources[0];
    if (!s) return [];
    const date = day(s.occurred_at);
    return [{ id: f.fact.id, source: s.source_type, date, label: `${f.fact.value} ← ${s.source_type} ${date}` }];
  });
}

// The headline value is the prod one, so the Compare card matches what the user was told.
export function leadValue(cited: SearchFact[], answerValue: string | null): string | null {
  const lead = cited.find((f) => f.fact.context === "prod") ?? cited[0];
  return lead ? lead.fact.value : answerValue;
}
