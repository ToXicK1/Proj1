import { describe, expect, it } from "vitest";
import { databaseLine } from "./QaSecurity";
import { NEEDS_REASON, SEVERITY_ORDER } from "./qaApi";

describe("security screens", () => {
  it("say plainly when the vulnerability database is missing, and how old it is otherwise", () => {
    expect(databaseLine(null)).toMatch(/administrator downloads it/);
    expect(databaseLine({ id: "1", status: "succeeded", metadata: { UpdatedAt: "2026-12-01T06:00:00Z" }, failure: "",
      created_at: null, finished_at: "2026-12-01T09:00:00Z" })).toBe("Vulnerability database built 2026-12-01, downloaded 2026-12-01.");
  });
  it("ask for a reason before calling a finding a false positive or an accepted risk", () => {
    expect(NEEDS_REASON).toEqual(["false_positive", "accepted_risk"]);
    expect(SEVERITY_ORDER.slice(0, 2)).toEqual(["critical", "high"]);
  });
});
