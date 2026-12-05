"use client";

import { useEffect, useMemo, useState } from "react";
import { useAsOf } from "@/lib/as-of";
import { api } from "@/lib/api";
import {
  asOfMax,
  BAR_COLORS,
  buildLane,
  dayLabel,
  domain,
  laneKeyOf,
  monthTicks,
  valueAt,
  type Bar,
  type Lane,
  type LaneKey,
  type TimeMode,
} from "@/lib/timeline";
import { cn } from "@/lib/utils";

const DAY = 86_400_000;

function Tip({ children }: { children: React.ReactNode }) {
  return (
    <span className="pointer-events-none absolute bottom-[calc(100%+6px)] left-1/2 z-20 -translate-x-1/2 whitespace-nowrap rounded-md bg-ink px-2 py-[5px] font-mono text-[11px] text-[#fbfaf6] opacity-0 transition-opacity group-hover:opacity-100">
      {children}
    </span>
  );
}

export default function Page() {
  const { asOf, setAsOf } = useAsOf();
  const [mode, setMode] = useState<TimeMode>("valid");
  const [lanes, setLanes] = useState<Lane[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const snap = await api.graph();
        const keys = new Map<string, LaneKey & { entityName: string }>();
        for (const f of snap.facts) {
          const k = { entity: f.entity_name, entityName: f.entity_name, predicate: f.predicate, context: f.context };
          keys.set(laneKeyOf(k), k);
        }
        const list = [...keys.values()];
        const rows = await Promise.all(list.map((k) => api.history(k.entity, k.predicate, k.context)));
        const entities = new Set(list.map((k) => k.entity));
        const every = rows.flat();
        const draft = list.map((k, i) => buildLane(k, rows[i], 0, entities.size > 1, every));
        const [, end] = domain(draft);
        setLanes(list.map((k, i) => buildLane(k, rows[i], end, entities.size > 1, every)));
      } catch {
        setError("Could not reach the memory server.");
      }
    })();
  }, []);

  const range = useMemo<[number, number]>(() => (lanes ? domain(lanes) : [0, 1]), [lanes]);
  const [lo, hi] = range;
  const pct = (ms: number) => Math.min(100, Math.max(0, ((ms - lo) / (hi - lo)) * 100));
  // The slider stops at today; the axis may run a little past it.
  const max = asOfMax(hi, Date.now());
  const cursor = Math.min(asOf ? asOf.getTime() : max, max);
  // Keep the pill inside the card at both ends.
  const pillAt = Math.min(88, Math.max(12, pct(cursor)));

  // The headline lane is the first one, usually the Python version.
  const head = lanes?.find((l) => l.noun === "Python") ?? lanes?.[0];
  const headValue = head ? valueAt(head, cursor) : null;

  return (
    <div className="mx-auto flex max-w-[1120px] flex-col gap-6 pb-12 pl-6 pr-20">
      <div className="flex items-end gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="text-[26px] font-semibold tracking-tight">Timeline</h1>
          <p className="text-muted">What was true about payments-api, and when.</p>
        </div>
        <div className="grow" />
        <div role="group" aria-label="Time" className="flex h-8 rounded-full bg-surface p-[3px] ring-1 ring-ring-soft">
          {(["valid", "learned"] as const).map((m) => (
            <button
              key={m}
              aria-pressed={mode === m}
              onClick={() => setMode(m)}
              className={cn("rounded-full px-3 text-xs", mode === m ? "bg-ink font-medium text-[#fbfaf6]" : "text-muted")}
            >
              {m === "valid" ? "When true" : "When learned"}
            </button>
          ))}
        </div>
      </div>

      {error && <p className="text-sm text-[#9a4407]">{error}</p>}
      {!lanes && !error && <p className="text-muted">Loading…</p>}
      {lanes && lanes.length === 0 && <p className="text-muted">Nothing remembered yet.</p>}

      {lanes && lanes.length > 0 && (
        <div className="flex flex-col gap-1.5 rounded-[14px] bg-surface px-6 pb-7 pt-5 ring-1 ring-ring-soft">
          <div className="grid grid-cols-[150px_minmax(0,1fr)]">
            <span />
            <div className="relative h-[22px] font-mono text-[11px] text-[#8e8a80]">
              {monthTicks(range).map((m) => (
                <span key={m.at} className="absolute" style={{ left: `${pct(m.at)}%` }}>
                  {m.label}
                </span>
              ))}
            </div>
          </div>

          {lanes.map((lane) => {
            const side = mode === "valid" ? lane.valid : lane.learned;
            return (
              <div key={lane.key} className="grid h-14 grid-cols-[150px_minmax(0,1fr)] items-center">
                <span className="text-[13px] text-[#4a4740]">{lane.name}</span>
                <div
                  className="relative h-14"
                  style={{
                    backgroundImage: "linear-gradient(90deg, #F0EDE5 1px, transparent 1px)",
                    backgroundSize: "25% 100%",
                  }}
                >
                  {side.bands.map((d) => (
                    <span
                      key={`${d.label}${d.from}`}
                      title={`${d.label} ${dayLabel(d.from)} – ${dayLabel(d.to)}`}
                      className="absolute inset-y-1 rounded-sm bg-[#E0A526]/20 ring-1 ring-[#E0A526]/50"
                      style={{ left: `${pct(d.from)}%`, width: `${Math.max(pct(d.to) - pct(d.from), 0.8)}%` }}
                    />
                  ))}
                  {side.bars.map((b: Bar) => {
                    const [bg, fg] = BAR_COLORS[b.kind];
                    const wide = pct(b.to) - pct(b.from) > 7; // narrow bars show the label on hover only
                    const open = b.to >= hi;
                    return (
                      <div
                        key={b.id}
                        className="group absolute top-3.5 h-7 px-px"
                        style={{ left: `${pct(b.from)}%`, width: `${Math.max(pct(b.to) - pct(b.from), 0.6)}%` }}
                      >
                        <div
                          className="flex h-full items-center overflow-hidden rounded-md px-2"
                          style={{ background: bg }}
                        >
                          {wide && (
                            <span className="whitespace-nowrap font-mono text-xs font-medium" style={{ color: fg }}>
                              {b.label}
                              {open && mode === "valid" ? " → today" : ""}
                            </span>
                          )}
                        </div>
                        <Tip>{b.tip}</Tip>
                      </div>
                    );
                  })}
                  {side.marks.map((k) => (
                    <span
                      key={k.id}
                      className="group absolute top-0 -translate-x-1/2"
                      style={{ left: `${pct(k.at)}%` }}
                    >
                      <span
                        aria-label={k.tip}
                        className={cn("block size-2.5 rotate-45 border-[1.5px] bg-surface", k.kind === "correction" ? "border-[#2B59C3]" : "border-[#a3324a]")}
                      />
                      <Tip>{k.tip}</Tip>
                    </span>
                  ))}
                  {mode === "valid" && (
                    <span
                      className="pointer-events-none absolute inset-y-0 w-px bg-ink/40"
                      style={{ left: `${pct(cursor)}%` }}
                    />
                  )}
                </div>
              </div>
            );
          })}

          <div className="mt-3.5 grid grid-cols-[150px_minmax(0,1fr)]">
            <span className="self-center text-xs text-muted">As of</span>
            <div className="relative h-6">
              <span className="absolute inset-x-0 top-2.5 h-1 rounded-sm bg-[#ece9e1]" />
              <span
                className="absolute left-0 top-2.5 h-1 rounded-sm bg-ink"
                style={{ width: `${pct(cursor)}%` }}
              />
              <span
                className="pointer-events-none absolute top-0 flex h-6 -translate-x-1/2 items-center whitespace-nowrap rounded-full bg-ink px-2.5 font-mono text-[11px] text-[#fbfaf6]"
                style={{ left: `${pillAt}%` }}
              >
                {dayLabel(cursor)}
                {head && headValue ? ` · ${head.noun} ${headValue}` : ""}
              </span>
              <input
                type="range"
                aria-label="As of"
                min={lo}
                max={max}
                step={DAY}
                value={cursor}
                onChange={(e) => setAsOf(new Date(Number(e.target.value)))}
                className="absolute inset-0 h-6 w-full cursor-pointer opacity-0"
              />
            </div>
          </div>
        </div>
      )}
      <p className="text-xs text-muted">
        Hover a bar for details · red ◇ is a claim memory refused · blue ◇ is history corrected later
        {asOf && (
          <>
            {" · "}
            <button className="underline" onClick={() => setAsOf(null)}>
              back to now
            </button>
          </>
        )}
      </p>
    </div>
  );
}
