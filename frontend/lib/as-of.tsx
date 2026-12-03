"use client";

import { createContext, useContext, useMemo, useState } from "react";

// The app-wide "as of" moment (null = now). The timeline slider sets it; search sends it as `as_of`.
interface AsOf {
  asOf: Date | null;
  setAsOf: (d: Date | null) => void;
}

const Ctx = createContext<AsOf>({ asOf: null, setAsOf: () => {} });

export function AsOfProvider({ children }: { children: React.ReactNode }) {
  const [asOf, setAsOf] = useState<Date | null>(null);
  const value = useMemo(() => ({ asOf, setAsOf }), [asOf]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useAsOf = () => useContext(Ctx);
