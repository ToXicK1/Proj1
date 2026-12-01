import { describe, expect, it } from "vitest";
import { type BoardDto, type LibraryCase, STEP_KEYS, allowedResults, approvable, filterCases, movesFor, runnable } from "./qaApi";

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

describe("the test library's filters", () => {
  const c = (key: string, extra: Partial<LibraryCase> = {}): LibraryCase => ({
    id: key, key, title: `Case ${key}`, provenance: "confirmed", version: 1, test_type: "functional", priority: "high", automation: "manual",
    automated_ref: null, steps: 2, requirements: [], last: null, state: "reviewed", scenario: null, provenance_detail: {}, ...extra,
  });
  const cases = [
    c("TC-001", { last: { status: "passed", run: 1, kind: "manual", commit_sha: "a" }, requirements: [{ id: "r", key: "REQ-001", title: "x", link_id: "l" }] }),
    c("TC-002", { automation: "automated", automated_ref: "tests/test_api.py::test_slots", test_type: "api" }),
    c("TC-003", { last: { status: "failed", run: 2, kind: "manual", commit_sha: "b" } }),
  ];
  it("combines every chosen filter", () => {
    expect(filterCases(cases, {}).map((x) => x.key)).toEqual(["TC-001", "TC-002", "TC-003"]);
    expect(filterCases(cases, { text: "test_slots" }).map((x) => x.key)).toEqual(["TC-002"]);
    expect(filterCases(cases, { automation: "manual", last: "failed" }).map((x) => x.key)).toEqual(["TC-003"]);
    expect(filterCases(cases, { last: "never" }).map((x) => x.key)).toEqual(["TC-002"]);
    expect(filterCases(cases, { coverage: "linked" }).map((x) => x.key)).toEqual(["TC-001"]);
    expect(filterCases(cases, { coverage: "unlinked", type: "api" }).map((x) => x.key)).toEqual(["TC-002"]);
  });
  it("maps the runner's keys to step results", () => {
    expect(STEP_KEYS).toEqual({ p: "passed", f: "failed", b: "blocked", n: "not_run" });
  });
});

describe("case review states", () => {
  it("runs only reviewed and approved cases, and approves only drafts", () => {
    expect((["ai_draft", "ba_proposal", "reviewed", "approved", "rejected", "draft"] as const).filter(runnable)).toEqual(["reviewed", "approved"]);
    expect((["ai_draft", "ba_proposal", "reviewed", "approved", "rejected", "draft"] as const).filter(approvable)).toEqual(["ai_draft", "ba_proposal"]);
  });
});

