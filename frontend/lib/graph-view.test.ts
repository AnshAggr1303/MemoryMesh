import { describe, expect, it } from "vitest";
import { deriveView } from "./graph-view";
import { seedGraph } from "./seed-fixture";

const view = deriveView(seedGraph);
const edge = (s: string, t: string) => view.edges.find((e) => e.source === s && e.target === t && !e.id.startsWith("about|"));

describe("seed graph view", () => {
  // @case UI-GRAPH-SPLIT-COPY-LABEL
  it("labels the 3.10 copy valid from Feb 20 as after 3.11 and leaves the original", () => {
    const label = (id: string) => view.nodes.find((n) => n.id === id)?.label;
    expect(label("py310b")).toBe("Python 3.10 (after 3.11)");
    expect(label("py310")).toBe("Python 3.10");
  });

  // @case UI-GRAPH-REFINE-CHAIN
  it("draws one history chain 3.12.4 > 3.12 > 3.10 copy > 3.11 > 3.10", () => {
    expect(edge("py3124", "py312")?.label).toBe("refined from");
    expect(edge("py312", "py310b")?.label).toBe("replaced");
    expect(edge("py310b", "py311")?.label).toBe("replaced");
    expect(edge("py311", "py310")?.label).toBe("replaced");
  });

  // @case UI-GRAPH-REFINE-CHAIN
  it("has no direct 3.12.4 to 3.10 copy link", () => {
    expect(edge("py3124", "py310b")).toBeUndefined();
  });

  // @case UI-GRAPH-RESOLVED-WON-OVER
  it("draws 16 won over 15, not disputes", () => {
    expect(edge("pg16", "pg15")?.label).toBe("won over");
    const between = view.edges.filter((e) => e.label === "disputes" && [e.source, e.target].every((x) => x === "pg15" || x === "pg16"));
    expect(between).toEqual([]);
  });
});
