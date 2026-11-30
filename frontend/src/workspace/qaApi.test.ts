import { describe, expect, it } from "vitest";
import { type BoardDto, allowedResults, movesFor } from "./qaApi";

const transitions: BoardDto["transitions"] = [
  { from: "new", to: "triaged", by: "qa", note: false },
  { from: "assigned", to: "in_progress", by: "assignee", note: false },
  { from: "fixed", to: "ready_for_retest", by: "either", note: false },
  { from: "retesting", to: "reopened", by: "qa", note: true },
];

describe("the defect board's moves on screen", () => {
  const qa = { transitions, you: { qa: true, developer: false, id: "q" } };
  const dev = { transitions, you: { qa: false, developer: true, id: "d" } };
  it("offers QA's moves to QA only", () => {
    expect(movesFor(qa, { state: "new", assignee_id: null }).map((m) => m.to)).toEqual(["triaged"]);
    expect(movesFor(dev, { state: "new", assignee_id: null })).toEqual([]);
  });
  it("offers the assignee's moves to the assigned developer only", () => {
    expect(movesFor(dev, { state: "assigned", assignee_id: "d" }).map((m) => m.to)).toEqual(["in_progress"]);
    expect(movesFor(dev, { state: "assigned", assignee_id: "someone else" })).toEqual([]);
    expect(movesFor(qa, { state: "assigned", assignee_id: "d" })).toEqual([]);
  });
  it("offers a shared move to either", () => {
    expect(movesFor(qa, { state: "fixed", assignee_id: "d" })).toHaveLength(1);
    expect(movesFor(dev, { state: "fixed", assignee_id: "d" })).toHaveLength(1);
  });
});

describe("a result as its steps allow it", () => {
  it("offers a pass only when every step passed", () => {
    expect(allowedResults([{ status: "passed" }, { status: "failed" }])).not.toContain("passed");
    expect(allowedResults([{ status: "passed" }, { status: "passed" }])).toContain("passed");
    expect(allowedResults([{ status: "passed" }, { status: "not_run" }])).toEqual(["failed", "blocked", "skipped", "not_run"]);
  });
});
