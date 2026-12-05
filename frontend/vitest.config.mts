import { defineConfig } from "vitest/config";

// Pure logic only (frontend/lib); no DOM needed.
export default defineConfig({ test: { include: ["lib/**/*.test.ts"], environment: "node" } });
