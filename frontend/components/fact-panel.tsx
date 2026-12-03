"use client";

import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { api, type ExplainDecision } from "@/lib/api";
import type { FactView } from "@/lib/graph-store";
import { humanize, type Kind } from "@/lib/graph-view";

// Pill colours per node kind, from docs/ui/Main.dc.html.
const PILL: Record<Kind, { label: string; bg: string; fg: string }> = {
  entity: { label: "entity", bg: "#EFEDE7", fg: "#5F5C54" },
  cur: { label: "current", bg: "#E8EEFB", fg: "#2B59C3" },
  stg: { label: "current", bg: "#E2F2EA", fg: "#2E8A63" },
  rev: { label: "needs review", bg: "#FAF0D2", fg: "#8A6400" },
  past: { label: "past", bg: "#EFEDE7", fg: "#5F5C54" },
  rej: { label: "rejected", bg: "#F8E6E9", fg: "#B06070" },
};

// UTC so a decision near midnight shows the same day for everyone.
const when = (iso: string) =>
  new Date(iso).toLocaleDateString("en", { month: "short", day: "2-digit", timeZone: "UTC" });

export function FactPanel({ fact, kind, onClose }: { fact: FactView; kind: Kind; onClose: () => void }) {
  const [trail, setTrail] = useState<ExplainDecision[] | null>(null);
  const [confidence, setConfidence] = useState(fact.confidence);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let live = true;
    setFailed(false);
    api
      .explain(fact.id)
      .then((r) => {
        if (!live) return;
        setTrail([...r.decisions].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at) || a.seq - b.seq));
        setConfidence(r.effective_confidence);
      })
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [fact.id, fact.confidence, fact.status]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const pill = PILL[kind];
  const why = trail?.length ? trail[trail.length - 1].reason : failed ? "Could not load the reasoning." : "Loading…";
  const ctx = fact.context && fact.context !== "prod" ? ` · ${fact.context}` : "";

  return (
    <aside
      aria-label={`Fact: ${humanize(fact.predicate)} ${fact.value}`}
      className="absolute right-4 top-[76px] z-20 flex w-[320px] flex-col gap-3.5 rounded-[14px] bg-surface p-[18px] shadow-[0_0_0_1px_#E3DFD5,0_16px_40px_rgba(28,27,24,0.10)]"
    >
      <div className="flex items-start justify-between">
        <span className="text-xs text-muted">{humanize(fact.predicate) + ctx}</span>
        <button type="button" onClick={onClose} aria-label="Close" className="-mr-2 -mt-2 flex size-8 items-center justify-center rounded-lg">
          <X size={14} className="text-muted" />
        </button>
      </div>
      <div className="flex items-center gap-2.5">
        <span className="font-mono text-[32px] font-semibold tracking-tight">{fact.value}</span>
        <span className="rounded-full px-[9px] py-[3px] text-[11.5px] font-medium" style={{ background: pill.bg, color: pill.fg }}>
          {pill.label}
        </span>
      </div>
      <p className="m-0 text-[15px] leading-[1.45] text-[#2E2C27]">{why}</p>
      <div className="flex items-center gap-2.5">
        <span
          role="progressbar"
          aria-label="Confidence"
          aria-valuemin={0}
          aria-valuemax={1}
          aria-valuenow={confidence}
          className="h-1 flex-grow overflow-hidden rounded-sm bg-[#ECE9E1]"
        >
          <span className="block h-full" style={{ width: `${Math.round(confidence * 100)}%`, background: pill.fg }} />
        </span>
        <span className="font-mono text-xs text-[#4A4740]">{confidence.toFixed(2)}</span>
      </div>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex h-10 cursor-pointer items-center justify-between rounded-lg border border-ring-soft bg-[#FBFAF6] px-3"
      >
        How memory decided
        <span className="font-mono text-[11px] text-muted">{open ? "hide" : trail ? `${trail.length} steps` : "…"}</span>
      </button>
      {open && (
        <ol className="m-0 flex list-none flex-col gap-2 p-0">
          {!trail && (
            <li className="text-muted">{failed ? "Could not load the trail." : "Loading…"}</li>
          )}
          {(trail ?? []).map((d) => (
            <li key={d.id} className="flex items-baseline gap-2.5">
              <span className="w-[46px] shrink-0 font-mono text-[11px] text-muted">{when(d.created_at)}</span>
              <span className="leading-[1.4]">{d.reason}</span>
            </li>
          ))}
        </ol>
      )}
    </aside>
  );
}
