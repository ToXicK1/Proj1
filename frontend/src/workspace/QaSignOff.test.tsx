import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import { ClientUat } from "../portal/ClientUat";
import { PerformanceReport } from "./QaAutomated";
import { QaSignOff } from "./QaSignOff";
import { type QualityReportDto, type SignOffDto, type UatDto, qaApi } from "./qaApi";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const report: QualityReportDto = {
  commit_sha: "a".repeat(40), commit_source: "main", blocked: ["defects"],
  gates: [
    { key: "defects", label: "No open critical or high defect", passed: false, blocking: true, detail: "DEF-001 (critical)" },
    { key: "security", label: "No open critical or high security finding", passed: true, blocking: true, detail: "none open" },
  ],
  data: { commit_sha: "a".repeat(40), runs: [], results: { passed: 1, failed: 0, blocked: 0, skipped: 0 }, cases_with_results: 1,
    pass_rate: 100, coverage: [], open_defects: [], open_findings: [], performance: null, uat: null },
};
const signoff: SignOffDto = {
  id: "s1", number: 1, status: "awaiting_decision", commit_sha: "a".repeat(40), report: { ...report, number: 1, sha256: "f".repeat(64) },
  ai_recommendation: { verdict: "ship", reasons: ["All tests passed"] }, requested_by: "Quinn", decided_by: null, decision_note: "",
  decided_at: null, created_at: null,
};

describe("Sign-off", () => {
  it("shows the gates, keeps the AI's advice apart, and shows why approval is refused", async () => {
    vi.spyOn(qaApi, "qualityReport").mockResolvedValue(report);
    vi.spyOn(qaApi, "signoffs").mockResolvedValue({ items: [signoff], can_sign: true });
    vi.spyOn(qaApi, "decideSignoff").mockRejectedValue(new ApiError(409, "sign_off_blocked",
      "The commit cannot be signed off while a blocking gate fails", ["No open critical or high defect: DEF-001 (critical)"]));
    render(<QaSignOff projectId="p1" />);
    await act(async () => { await Promise.resolve(); });
    expect(screen.getAllByRole("list", { name: "Sign-off gates" })[0]).toHaveTextContent("Blocks sign-off");
    expect(screen.getByLabelText("AI recommendation")).toHaveTextContent("advice only");
    expect(screen.getByRole("button", { name: "Do not sign off" })).toBeDisabled(); // a reason first
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Sign off the commit" })); });
    expect(screen.getByRole("alert")).toHaveTextContent("DEF-001 (critical)");
  });
});

describe("Performance", () => {
  it("shows Locust's numbers for every endpoint and the targets", () => {
    const row = { name: "/api/slots", method: "GET", requests: 400, failures: 2, error_rate: 0.5, median_ms: 12, p95_ms: 40, p99_ms: 120, avg_ms: 15.3, rps: 13.3 };
    render(<PerformanceReport perf={{ users: 50, spawn_rate: 5, seconds: 120, capped: ["users"], targets: { p95_ms: 300 },
      endpoints: [row], total: { ...row, name: "Aggregated", method: "" } }} />);
    expect(screen.getByLabelText("Performance")).toHaveTextContent("capped by the platform: users");
    expect(screen.getByRole("table", { name: "Load test results" })).toHaveTextContent("All requests");
  });
});

describe("The client's acceptance testing", () => {
  it("asks for a comment before not accepting, and sends the client's own answer", async () => {
    const uat: UatDto = {
      id: "r1", number: 1, title: "Release 1", status: "in_progress", commit_sha: "a".repeat(40), answered: 0, total: 1,
      preview: { id: "p1", status: "ready", expires_at: new Date(Date.now() + 3600e3).toISOString(), failure: "", open_url: "http://localhost:8090/__aidlc_uat/open/p1" },
      scenarios: [{ id: "x1", key: "TC-001", title: "Book an appointment", why: "A patient can book", before: null,
        steps: [{ action: "Choose a slot", expected: "It is held" }], expected: "Booked", answer: null, comment: "" }],
    };
    vi.spyOn(qaApi, "clientUat").mockResolvedValue({ items: [uat] });
    const answer = vi.spyOn(qaApi, "answerUat").mockResolvedValue({ ...uat, answered: 1 });
    render(<ClientUat projectId="p1" tick={0} />);
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByRole("link", { name: "Open the app to test" })).toHaveAttribute("href", uat.preview!.open_url);
    expect(screen.getByRole("button", { name: "Not accepted" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Your comment"), { target: { value: "The slot stays taken" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Not accepted" })); });
    expect(answer).toHaveBeenCalledWith("p1", "r1", "x1", { accepted: false, comment: "The slot stays taken", report_problem: true });
  });
});
