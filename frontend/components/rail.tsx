"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { AlignLeft, BarChart3, GanttChart } from "lucide-react";
import { cn } from "@/lib/utils";

const ITEMS = [
  { href: "/episodes", label: "Episodes", Icon: AlignLeft },
  { href: "/timeline", label: "Timeline", Icon: GanttChart },
  { href: "/evaluation", label: "Evaluation", Icon: BarChart3 },
];

export function Rail() {
  const path = usePathname();
  return (
    <nav
      aria-label="Pages"
      className="absolute left-4 top-1/2 z-10 flex -translate-y-1/2 flex-col gap-1 rounded-xl bg-surface p-1 ring-1 ring-ring-soft"
    >
      {ITEMS.map(({ href, label, Icon }) => (
        <Link
          key={href}
          href={href}
          aria-label={label}
          title={label}
          aria-current={path.startsWith(href) ? "page" : undefined}
          className={cn(
            "flex size-10 items-center justify-center rounded-lg",
            path.startsWith(href) ? "bg-canvas" : "hover:bg-canvas",
          )}
        >
          <Icon size={18} strokeWidth={1.7} />
        </Link>
      ))}
    </nav>
  );
}
