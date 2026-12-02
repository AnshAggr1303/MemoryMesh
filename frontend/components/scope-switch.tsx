"use client";

import { useState } from "react";
import type { Scope } from "@/lib/api";
import { cn } from "@/lib/utils";

const SCOPES: { id: Scope; label: string }[] = [
  { id: "session", label: "Session" },
  { id: "user", label: "User" },
  { id: "org", label: "Org" },
];

export function ScopeSwitch() {
  const [scope, setScope] = useState<Scope>("user");
  return (
    <div
      role="group"
      aria-label="Memory scope"
      className="absolute right-5 top-5 z-10 flex h-[34px] rounded-full bg-surface p-[3px] ring-1 ring-ring-soft"
    >
      {SCOPES.map((s) => (
        <button
          key={s.id}
          aria-pressed={scope === s.id}
          onClick={() => setScope(s.id)}
          className={cn(
            "rounded-full px-3 text-xs",
            scope === s.id ? "bg-ink font-medium text-[#fbfaf6]" : "text-muted",
          )}
        >
          {s.label}
        </button>
      ))}
    </div>
  );
}
