import Link from "next/link";
import { Network } from "lucide-react";
import { Rail } from "./rail";
import { ScopeSwitch } from "./scope-switch";
import { SearchPalette } from "./search-palette";

export function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="dot-grid relative h-screen overflow-hidden">
      <Link href="/" className="absolute left-5 top-[18px] z-10 flex items-center gap-2.5">
        <Network size={22} strokeWidth={1.6} />
        <span className="text-[17px] font-semibold tracking-tight">MemoryMesh</span>
      </Link>
      <SearchPalette />
      <ScopeSwitch />
      <Rail />
      <main className="absolute inset-0 overflow-y-auto pl-[72px] pt-[76px]">{children}</main>
    </div>
  );
}
