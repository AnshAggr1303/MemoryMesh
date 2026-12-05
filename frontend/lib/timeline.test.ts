import { describe, expect, it } from "vitest";
import { asOfMax, buildLane, laneName, valueAt } from "./timeline";
import { allRows, ENTITY, fooRows, ms, postgresRows, pythonRows } from "./seed-fixture";

const key = (predicate: string) => ({ entity: ENTITY, predicate, context: "prod" });
const END = ms("12-04");

describe("asOfMax", () => {
  // @case UI-TIMELINE-ASOF-MAX-TODAY
  it("caps a future domain end at now", () => {
    const now = ms("12-04");
    expect(asOfMax(ms("12-20"), now)).toBe(now);
  });

  // @case UI-TIMELINE-ASOF-MAX-TODAY
  it("keeps the domain end when it is already in the past", () => {
    expect(asOfMax(ms("04-02"), ms("12-04"))).toBe(ms("04-02"));
  });
});

describe("valueAt", () => {
  const lane = buildLane(key("runs_python"), pythonRows, END, false);

  // @case UI-TIMELINE-ASOF-VALUE-VALID-ONLY
  it("reads 3.12.4 today, ignoring the refined 3.12 and the rejected 3.10", () => {
    expect(valueAt(lane, ms("12-04"))).toBe("3.12.4");
  });

  // @case UI-TIMELINE-ASOF-VALUE-VALID-ONLY
  it("reads the backfilled 3.11 on Feb 17", () => {
    expect(valueAt(lane, ms("02-17"))).toBe("3.11");
  });
});

describe("learned lane", () => {
  const lane = buildLane(key("runs_python"), pythonRows, END, false);

  // @case UI-TIMELINE-LEARNED-BELIEF
  it("shows the current belief over recorded time: 3.10, 3.12, 3.12.4 open to the end", () => {
    expect(lane.learned.bars.map((b) => [b.value, b.from])).toEqual([
      ["3.10", ms("01-05")],
      ["3.12", ms("03-02")],
      ["3.12.4", ms("03-12")],
    ]);
    expect(lane.learned.bars[2].to).toBe(END);
  });

  // @case UI-TIMELINE-LEARNED-BELIEF
  it("has exactly one correction mark on Apr 2 for the backfilled 3.11", () => {
    const corr = lane.learned.marks.filter((m) => m.kind === "correction");
    expect(corr).toHaveLength(1);
    expect(corr[0]).toMatchObject({ at: ms("04-02"), tip: "corrected history: 3.11 in Feb" });
  });

  // @case UI-TIMELINE-LEARNED-BELIEF
  it("marks the rejected fact with kind rejected", () => {
    const rej = lane.learned.marks.filter((m) => m.kind === "rejected");
    expect(rej.map((m) => m.id)).toEqual(["py310i"]);
  });
});

describe("foo lane", () => {
  // @case UI-TIMELINE-FOO-REVIEW-SPLIT
  it("splits into verified until the 3.10 replacement and needs review after", () => {
    const lane = buildLane(key("verified_compatible"), fooRows, END, false, allRows);
    expect(lane.valid.bars.map((b) => ({ label: b.label, kind: b.kind, from: b.from, to: b.to }))).toEqual([
      { label: "verified", kind: "past", from: ms("01-20"), to: ms("03-02") },
      { label: "needs review", kind: "rev", from: ms("03-02"), to: END },
    ]);
  });
});

describe("postgres lane", () => {
  // @case UI-TIMELINE-DISPUTE-BAND
  it("has a dispute band from the DISPUTE to the RESOLVE decision", () => {
    const lane = buildLane(key("runs_postgres"), postgresRows, END, false);
    expect(lane.valid.bands).toEqual([{ from: ms("03-20"), to: ms("03-22"), label: "dispute" }]);
  });
});

describe("laneName", () => {
  // @case UI-TIMELINE-LANE-LABEL-CONTEXT
  it("includes the prod context", () => {
    expect(laneName(key("runs_python"), false)).toBe("Python · prod");
  });

  // @case UI-TIMELINE-LANE-LABEL-CONTEXT
  it("prefixes the entity when asked, still with context", () => {
    expect(laneName(key("runs_python"), true)).toBe("payments-api Python · prod");
  });
});
