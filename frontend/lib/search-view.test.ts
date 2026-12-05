import { describe, expect, it } from "vitest";
import { buildChips, leadValue, stripMarkers } from "./search-view";
import { prodCited, stagingCited } from "./seed-fixture";

describe("stripMarkers", () => {
  // @case UI-SEARCH-MARKERS-STRIPPED
  it("removes a marker in the middle of the text and keeps single spacing", () => {
    expect(stripMarkers("Python is 3.12.4 [F1] in prod")).toBe("Python is 3.12.4 in prod");
  });

  // @case UI-SEARCH-MARKERS-STRIPPED
  it("removes adjacent markers", () => {
    expect(stripMarkers("Python is 3.12.4 [F1] [F2] today")).toBe("Python is 3.12.4 today");
  });

  // @case UI-SEARCH-MARKERS-STRIPPED
  it("removes a trailing marker and trailing space", () => {
    expect(stripMarkers("Python is 3.12.4 [F12]")).toBe("Python is 3.12.4");
  });
});

describe("buildChips", () => {
  // @case UI-SEARCH-CHIP-DATE-PAIRING
  it("pairs each value with its own source and date, never swapped", () => {
    const chips = buildChips([prodCited, stagingCited]);
    expect(chips.map((c) => c.label)).toEqual(["3.12.4 ← deploy_log Mar 12", "3.13 ← health_check Mar 5"]);
    expect(chips[0]).toMatchObject({ source: "deploy_log", date: "Mar 12" });
    expect(chips[1]).toMatchObject({ source: "health_check", date: "Mar 5" });
  });
});

describe("leadValue", () => {
  // @case UI-SEARCH-CHIP-DATE-PAIRING
  // (proposed case id UI-SEARCH-LEAD-PROD-VALUE; marker reused as instructed)
  it("leads with the first prod value even when a staging fact is cited first", () => {
    expect(leadValue([stagingCited, prodCited], "3.13")).toBe("3.12.4");
  });

  // @case UI-SEARCH-CHIP-DATE-PAIRING
  it("falls back to the first cited fact when none is prod", () => {
    expect(leadValue([stagingCited], "x")).toBe("3.13");
  });

  // @case UI-SEARCH-CHIP-DATE-PAIRING
  it("falls back to the answer value when nothing is cited", () => {
    expect(leadValue([], "3.12.4")).toBe("3.12.4");
    expect(leadValue([], null)).toBeNull();
  });
});
