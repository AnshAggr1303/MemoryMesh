"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type EpisodeRow } from "@/lib/api";
import { claimLine, filterEpisodes, opOf, type EpisodeFilter } from "@/lib/episodes";

const FILTERS: [EpisodeFilter, string][] = [
  ["all", "All"],
  ["conflicts", "Conflicts"],
  ["rejected", "Rejected"],
];

// UTC so an episode near midnight shows the same day for everyone.
const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en", { month: "short", day: "numeric", timeZone: "UTC" });

export default function Page() {
  const [rows, setRows] = useState<EpisodeRow[] | null>(null);
  const [filter, setFilter] = useState<EpisodeFilter>("all");
  const [open, setOpen] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [source, setSource] = useState("ops_chat");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setRows(await api.episodes());
    } catch {
      setError("Could not reach the memory server.");
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const run = async (job: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await job();
      await load();
    } catch {
      setError("That did not go through. Is the memory server running?");
    } finally {
      setBusy(false);
    }
  };

  const remember = (e: React.FormEvent) => {
    e.preventDefault();
    const t = text.trim();
    if (!t || busy) return;
    // wait=true returns once the decision is made, so the row appears with its decision.
    void run(async () => {
      await api.add({ text: t, source_name: source, source_type: source }, true);
      setText("");
    });
  };

  const shown = rows ? filterEpisodes(rows, filter) : [];
  const count = (f: EpisodeFilter) => (rows ? filterEpisodes(rows, f).length : 0);

  return (
    <main className="mx-auto flex max-w-[760px] flex-col gap-5 px-6 pb-12 pt-24">
      <div className="flex flex-col gap-1">
        <h1 className="m-0 text-[26px] font-semibold tracking-tight">Episodes</h1>
        <p className="m-0 text-muted">Everything memory was told, and what it decided.</p>
      </div>

      <form onSubmit={remember} className="flex flex-col gap-2.5 rounded-[14px] bg-surface p-3 ring-1 ring-ring-soft">
        <label htmlFor="ep" className="sr-only">
          New episode
        </label>
        <textarea
          id="ep"
          rows={2}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Tell memory something — “we moved payments-api to Python 3.13”"
          className="resize-none border-0 bg-transparent px-1.5 py-1 text-sm leading-normal outline-none"
        />
        <div className="flex items-center gap-2">
          <label className="flex items-center gap-1.5 text-xs text-muted">
            Source
            <select
              value={source}
              onChange={(e) => setSource(e.target.value)}
              className="h-8 rounded-lg border border-ring-soft bg-[#FBFAF6] px-2 text-xs text-ink"
            >
              <option>ops_chat</option>
              <option>deploy_log</option>
              <option>email</option>
            </select>
          </label>
          <div className="grow" />
          <button
            type="button"
            disabled={busy}
            onClick={() => void run(() => api.replaySeed())}
            className="h-8 rounded-lg border border-ring-soft bg-surface px-3 text-[#4A4740] disabled:opacity-50"
          >
            Replay seed
          </button>
          <button
            type="submit"
            disabled={busy || !text.trim()}
            className="h-8 rounded-lg bg-[#1C1B18] px-3.5 font-medium text-[#FBFAF6] disabled:opacity-50"
          >
            {busy ? "Working…" : "Remember"}
          </button>
        </div>
      </form>

      {error && (
        <p role="alert" className="m-0 text-[#A3324A]">
          {error}
        </p>
      )}

      <div role="group" aria-label="Filter" className="flex gap-1.5">
        {FILTERS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            aria-pressed={filter === id}
            onClick={() => setFilter(id)}
            className={`h-[30px] cursor-pointer rounded-full px-3 text-xs ring-1 ring-ring-soft ${
              filter === id ? "bg-[#1C1B18] text-[#FBFAF6]" : "bg-surface text-[#4A4740]"
            }`}
          >
            {label} {count(id)}
          </button>
        ))}
      </div>

      {rows && shown.length === 0 && (
        <p className="m-0 text-muted">
          {rows.length === 0 ? "Nothing yet. Tell memory something above, or replay the seed." : "No episodes match."}
        </p>
      )}
      {shown.length > 0 && (
        <ol className="m-0 list-none overflow-hidden rounded-[14px] bg-surface p-0 ring-1 ring-ring-soft">
          {shown.map((ep, i) => {
            const op = opOf(ep);
            const isOpen = open === ep.id;
            const last = ep.decisions[ep.decisions.length - 1];
            return (
              <li key={ep.id} className={i ? "border-t border-[#ECE9E1]" : ""}>
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => setOpen(isOpen ? null : ep.id)}
                  className="flex w-full cursor-pointer items-center gap-3 border-0 bg-transparent px-4 py-3 text-left"
                >
                  <span className="size-[7px] shrink-0 rounded-full" style={{ background: op.color }} />
                  <span className="min-w-0 grow text-sm">{ep.text}</span>
                  <span className="shrink-0 whitespace-nowrap font-mono text-[11px] text-[#8E8A80]">{day(ep.occurred_at)}</span>
                  <span className="w-[84px] shrink-0 whitespace-nowrap text-right font-mono text-[11px]" style={{ color: op.color }}>
                    {op.label}
                  </span>
                </button>
                {isOpen && (
                  <div className="mb-3.5 ml-[35px] mr-4 flex flex-col gap-2 rounded-[10px] bg-[#FBFAF6] px-3.5 py-3">
                    <div className="flex gap-2.5">
                      <span className="w-16 text-[#8E8A80]">Heard</span>
                      <span className="font-mono">{ep.decisions[0] ? claimLine(ep.decisions[0].claim) : "—"}</span>
                    </div>
                    <div className="flex gap-2.5">
                      <span className="w-16 text-[#8E8A80]">Decided</span>
                      <span>{last ? last.reason : ep.status === "failed" ? (ep.error ?? "Failed.") : ep.status === "done" ? "No fact found in this text." : "Still thinking…"}</span>
                    </div>
                    <div className="flex gap-2.5">
                      <span className="w-16 text-[#8E8A80]">From</span>
                      <span className="font-mono text-[#4A4740]">
                        {ep.source_type} · trust {ep.trust.toFixed(2)}
                      </span>
                    </div>
                    <Link href="/" className="self-start pt-0.5 text-xs text-[#2B59C3]">
                      Show in graph →
                    </Link>
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </main>
  );
}
