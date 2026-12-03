"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, GitMerge, History, Search, X, Clock3 } from "lucide-react";
import { api, type BaselineAnswer, type SearchFact, type SearchResult } from "@/lib/api";
import { useAsOf } from "@/lib/as-of";
import { humanize, factKind } from "@/lib/graph-view";
import type { FactView } from "@/lib/graph-store";
import { FactPanel } from "./fact-panel";

// The four starter questions, from docs/ui/Search.dc.html.
const SUGGESTIONS = [
  { text: "What Python does payments-api run?", kind: "current", Icon: Clock3 },
  { text: "What Python was it on Feb 17?", kind: "time travel", Icon: History },
  { text: "Is foo still verified?", kind: "dependency", Icon: AlertTriangle },
  { text: "Which Postgres does it use?", kind: "conflict", Icon: GitMerge },
];

const day = (iso: string) => new Date(iso).toLocaleDateString("en", { month: "short", day: "numeric", timeZone: "UTC" });

const toView = (f: SearchFact): FactView => ({
  id: f.fact.id,
  entity_id: f.fact.entity_id,
  entity_name: f.entity_name,
  predicate: f.fact.predicate,
  value: f.fact.value,
  context: f.fact.context,
  status: f.fact.status as FactView["status"],
  confidence: f.effective_confidence,
  valid_from: f.fact.valid_from,
  valid_to: f.fact.valid_to,
  needs_review: f.fact.needs_review,
});

export function SearchPalette() {
  const { asOf } = useAsOf();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [asked, setAsked] = useState(""); // the question the shown answer belongs to
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SearchResult | null>(null);
  const [compare, setCompare] = useState(false);
  const [baseline, setBaseline] = useState<BaselineAnswer | null | "failed">(null);
  const [why, setWhy] = useState<SearchFact | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const run = useRef(0); // a newer question makes an older reply stale

  const reset = useCallback(() => {
    run.current++;
    setQ("");
    setResult(null);
    setError(null);
    setBusy(false);
    setCompare(false);
    setBaseline(null);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen(true);
      } else if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (open) input.current?.focus();
  }, [open]);

  async function ask(text: string) {
    if (!text.trim()) return;
    const mine = ++run.current;
    setQ(text);
    setAsked(text);
    setBusy(true);
    setError(null);
    setResult(null);
    setBaseline(null);
    try {
      const r = await api.search({ query: text, answer: true, ...(asOf ? { as_of: asOf.toISOString() } : {}) });
      if (run.current !== mine) return;
      setResult(r);
      if (compare) fetchBaseline(text, mine);
    } catch {
      if (run.current === mine) setError("Memory could not answer that. Is the API running?");
    } finally {
      if (run.current === mine) setBusy(false);
    }
  }

  function fetchBaseline(text: string, mine: number) {
    setBaseline(null);
    api
      .baselineAsk(text)
      .then((b) => run.current === mine && setBaseline(b))
      .catch(() => run.current === mine && setBaseline("failed"));
  }

  const answer = result?.answer ?? null;
  const cited = answer ? result!.facts.filter((f) => answer.citations.includes(f.fact.id)) : [];
  // One big value per context; the first (best ranked) fact of a context leads.
  const values = cited.filter((f, i) => cited.findIndex((g) => g.fact.context === f.fact.context) === i);
  const chips = [...new Map(cited.flatMap((f) => f.sources).map((s) => [s.id, s])).values()];
  const flagged = cited.some((f) => f.flags.includes("needs_review"));
  const text = answer?.answer_text.replace(/\s*\[F\d+\]/g, "") ?? "";

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label="Ask memory"
        className="absolute left-1/2 top-4 z-10 flex h-[42px] w-[440px] max-w-[calc(100vw-420px)] -translate-x-1/2 items-center gap-2.5 rounded-full bg-surface px-3.5 shadow-[0_0_0_1px_#e3dfd5,0_6px_20px_rgba(28,27,24,0.06)]"
      >
        <Search size={15} className="text-muted" />
        <span className="grow text-left text-sm text-muted">Ask anything about payments-api</span>
        <span className="font-mono text-[11px] text-muted">⌘K</span>
      </button>

      {open && (
        <div className="fixed inset-0 z-40" onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}>
          <div className="absolute inset-0 bg-[rgba(28,27,24,0.28)] backdrop-blur-[1.5px]" aria-hidden />
          <div
            role="dialog"
            aria-label="Ask memory"
            className="absolute left-1/2 top-3.5 w-[620px] max-w-[calc(100vw-32px)] -translate-x-1/2 overflow-hidden rounded-[18px] bg-white shadow-[0_0_0_1px_rgba(28,27,24,0.08),0_28px_70px_rgba(28,27,24,0.28)]"
          >
            <form
              className="flex h-[54px] items-center gap-2.5 border-b border-[#ECE9E1] px-[18px]"
              onSubmit={(e) => {
                e.preventDefault();
                ask(q);
              }}
            >
              <Search size={16} className="text-muted" />
              <label htmlFor="q" className="sr-only">
                Question
              </label>
              <input
                id="q"
                ref={input}
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Ask anything about payments-api"
                className="grow bg-transparent text-base outline-none"
              />
              {(result || error) && (
                <button type="button" aria-label="Clear" onClick={() => { reset(); input.current?.focus(); }} className="flex size-[30px] items-center justify-center rounded-lg">
                  <X size={13} className="text-muted" />
                </button>
              )}
              <span className="rounded border border-[#E3DFD5] px-1.5 py-0.5 font-mono text-[11px] text-muted">esc</span>
            </form>

            {!result && !busy && !error && (
              <div className="px-2 pb-3 pt-2.5">
                <span className="block px-3 py-1.5 text-[11.5px] text-[#8E8A80]">Try</span>
                {SUGGESTIONS.map(({ text: t, kind, Icon }) => (
                  <button key={t} type="button" onClick={() => ask(t)} className="flex w-full items-center gap-3 rounded-[10px] px-3 py-2.5 text-left hover:bg-[#F6F4EE]">
                    <span className="flex size-[26px] items-center justify-center rounded-lg bg-[#F6F4EE]">
                      <Icon size={13} className="text-[#4A4740]" />
                    </span>
                    <span className="grow text-sm">{t}</span>
                    <span className="text-[11.5px] text-[#8E8A80]">{kind}</span>
                  </button>
                ))}
              </div>
            )}

            {busy && <p className="m-0 px-[22px] py-6 text-muted">Looking through memory…</p>}
            {error && <p role="alert" className="m-0 px-[22px] py-6 text-[#B06070]">{error}</p>}

            {answer && (
              <>
                <div className="flex flex-col gap-3.5 px-[22px] pb-[18px] pt-5">
                  <div className="flex items-baseline gap-[18px]">
                    {(values.length ? values : [null]).map((f, i) => (
                      <span key={f?.fact.id ?? "v"} className="flex flex-col gap-0.5">
                        <span className="text-[11.5px] text-muted">{f ? f.fact.context : ""}</span>
                        <span className={`font-mono font-semibold tracking-tight ${i === 0 ? "text-4xl" : "text-[22px] text-[#4A4740]"}`}>
                          {f ? f.fact.value : (answer.answer_value ?? "no answer")}
                        </span>
                      </span>
                    ))}
                  </div>
                  <p className="m-0 text-[15px] leading-normal text-[#2E2C27]">{text}</p>
                  {(flagged || answer.caveats.length > 0) && (
                    <div className="flex items-center gap-2 rounded-[10px] bg-[#FBF3DC] px-3 py-2 text-[13px] text-[#5A4100]">
                      <span className="size-[7px] shrink-0 rounded-full bg-[#E0A526]" />
                      {answer.caveats[0] ?? "Flag set by the graph, not the model."}
                    </div>
                  )}
                  <div className="flex flex-wrap items-center gap-1.5">
                    {chips.map((s) => (
                      <span key={s.id} className="rounded-full bg-[#F6F4EE] px-2 py-[3px] font-mono text-[11px] text-[#4A4740]">
                        {s.source_type} · {day(s.occurred_at)}
                      </span>
                    ))}
                  </div>
                  {compare && (
                    <div className="grid grid-cols-2 gap-2.5">
                      <div className="flex flex-col gap-1 rounded-xl px-3.5 py-3 shadow-[0_0_0_1.5px_#2B59C3]">
                        <span className="text-[11.5px] font-medium text-[#2B59C3]">With MemoryMesh</span>
                        <span className="font-mono text-[15px] font-semibold">{answer.answer_value ?? "no answer"}</span>
                      </div>
                      <div className="flex flex-col gap-1 rounded-xl px-3.5 py-3 shadow-[0_0_0_1px_#E3DFD5]">
                        <span className="text-[11.5px] font-medium text-muted">RAG with dates</span>
                        <span className="font-mono text-[15px] text-muted">
                          {baseline === "failed" ? "unavailable" : baseline === null ? "Asking…" : (baseline.answer_value ?? "no answer")}
                        </span>
                      </div>
                    </div>
                  )}
                </div>
                <div className="flex items-center gap-2 border-t border-[#ECE9E1] bg-[#FBFAF6] py-2.5 pl-[22px] pr-3.5">
                  <button
                    type="button"
                    disabled={!cited.length}
                    onClick={() => { setWhy(cited[0]); setOpen(false); }}
                    className="text-[13px] font-medium text-[#2B59C3] disabled:text-muted"
                  >
                    Why? →
                  </button>
                  <div className="grow" />
                  <label className="flex cursor-pointer items-center gap-2 text-[12.5px] text-[#4A4740]">
                    <input
                      type="checkbox"
                      checked={compare}
                      onChange={(e) => {
                        setCompare(e.target.checked);
                        if (e.target.checked && baseline === null) fetchBaseline(asked, run.current);
                      }}
                      className="size-[15px] accent-ink"
                    />
                    Compare with RAG
                  </label>
                </div>
              </>
            )}
          </div>
        </div>
      )}
      {why && <FactPanel key={why.fact.id} fact={toView(why)} kind={factKind(toView(why))} onClose={() => setWhy(null)} />}
    </>
  );
}
