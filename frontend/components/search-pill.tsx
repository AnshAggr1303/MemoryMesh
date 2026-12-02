import Link from "next/link";
import { Search } from "lucide-react";

// Links to /search; the real input lives there (task 8.4).
export function SearchPill() {
  return (
    <Link
      href="/search"
      aria-label="Ask memory"
      className="absolute left-1/2 top-4 z-10 flex h-[42px] w-[440px] max-w-[calc(100vw-420px)] -translate-x-1/2 items-center gap-2.5 rounded-full bg-surface px-3.5 shadow-[0_0_0_1px_#e3dfd5,0_6px_20px_rgba(28,27,24,0.06)]"
    >
      <Search size={15} className="text-muted" />
      <span className="grow text-sm text-muted">Ask anything about payments-api</span>
      <span className="font-mono text-[11px] text-muted">⌘K</span>
    </Link>
  );
}
