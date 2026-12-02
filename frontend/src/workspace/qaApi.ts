import { request, uploadFile } from "../api";

// QA & Security (Phase 3a): manual test runs bound to a commit, recorded results with evidence, and the defect board.
// Every rule (who may move a defect, honest results, frozen runs) is enforced on the server; these are the calls.

export type ResultStatus = "not_run" | "passed" | "failed" | "blocked" | "skipped";
export type StepStatus = "passed" | "failed" | "blocked" | "not_run";
export interface TestStep { action: string; expected?: string }
export interface EvidenceDto { id: string; filename: string; content_type: string; size_bytes: number; sha256: string; created_at: string | null }
export interface ResultDto {
  id: string; case_id: string; case_key: string; case_title: string; case_version: number; case_steps: TestStep[];
  expected_result: string; preconditions: string; status: ResultStatus; steps: { actual: string; status: StepStatus }[];
  notes: string; executed_by: string | null; executed_at: string | null; evidence: EvidenceDto[];
}
export interface ReportedTest { suite: string; id: string; name: string; file: string; status: "passed" | "failed" | "error" | "skipped"; seconds: number; message: string }
export interface SuiteReport { state: "ran" | "not_run" | "not_requested" | "none_declared"; exit_code?: number | null; timed_out?: boolean; reason?: string; output?: string }
export interface AutomatedDto {
  suites_requested: string[]; suites: Record<string, SuiteReport> | null; preview: { declared?: boolean; reachable?: boolean; waited_ms?: number } | null;
  job_status: string | null; error: string | null; unlinked: string[] | null; locks: Record<string, string> | null;
  image: string | null; limits: Record<string, unknown> | null; files_note: string | null; cases_bound: number; tests?: ReportedTest[];
  performance?: PerformanceDto | null;
}
export interface LoadStats { name: string; method: string; requests: number; failures: number; error_rate: number; median_ms: number; p95_ms: number; p99_ms: number; avg_ms: number; rps: number }
export interface PerformanceDto {
  users?: number; spawn_rate?: number; seconds?: number; capped?: string[]; targets?: { p95_ms?: number; error_rate?: number };
  endpoints?: LoadStats[]; total?: LoadStats | null;
}
export interface Gate { key: string; label: string; passed: boolean; blocking: boolean; detail: string }
export interface ReportData {
  commit_sha: string; runs: { number: number; kind: string; title: string; summary: Record<string, number> }[];
  results: Record<"passed" | "failed" | "blocked" | "skipped", number>; cases_with_results: number; pass_rate: number | null;
  coverage: { key: string; title: string; cases: number; passing: number }[];
  open_defects: { key: string; title: string; severity: string; state: string }[];
  open_findings: { key: string; title: string; severity: string; tool: string }[];
  performance: { run: number; users: number; seconds: number; total: LoadStats; checks: { name: string; status: string; message: string }[] } | null;
  uat: { run: number; scenarios: number; accepted: number; not_accepted: { case: string; comment: string }[]; not_answered: number } | null;
}
export interface QualityReportDto { commit_sha: string; commit_source: string; data: ReportData; gates: Gate[]; blocked: string[]; id?: string; number?: number; sha256?: string }
export interface SignOffDto {
  id: string; number: number; status: "reviewing" | "awaiting_decision" | "approved" | "rejected"; commit_sha: string;
  report: QualityReportDto; ai_recommendation: { verdict?: string; reasons?: string[]; error?: string; agent?: string };
  requested_by: string | null; decided_by: string | null; decision_note: string; decided_at: string | null; created_at: string | null;
}
export interface UatScenario {
  id: string; key: string; title: string; why: string | null; before: string | null; steps: TestStep[]; expected: string | null;
  answer: "accepted" | "not_accepted" | null; comment: string;
}
export interface UatDto {
  id: string; number: number; title: string; status: "in_progress" | "completed" | "aborted"; commit_sha: string;
  preview: { id: string; status: "starting" | "ready" | "stopped" | "failed" | "expired"; expires_at: string; failure: string; open_url: string | null } | null;
  scenarios: UatScenario[]; answered: number; total: number;
}
export interface RunDto {
  id: string; number: number; kind: "manual" | "automated" | "uat"; title: string; status: "in_progress" | "completed" | "aborted";
  commit_sha: string; commit_source: string; summary: Partial<Record<ResultStatus | "total" | "tests", number>>;
  started_by: string | null; started_at: string | null; finished_at: string | null; results?: ResultDto[];
  automated?: AutomatedDto; evidence?: EvidenceDto[];
}
export interface FetchDto {
  id: string; number: number; status: "requested" | "queued" | "succeeded" | "failed" | "declined"; commit_sha: string;
  commit_source: string; reason: string; requested_by: string | null; decided_by: string | null; decision_note: string;
  locks: Record<string, string>; packages: { ecosystem: string; name: string; version: string; hash: string }[];
  failure: string; created_at: string | null; finished_at: string | null;
}
export type DefectState = "new" | "triaged" | "assigned" | "in_progress" | "fixed" | "ready_for_retest" | "retesting" | "closed" | "reopened";
export interface DefectDto {
  id: string; key: string; title: string; state: DefectState; state_label: string; severity: string | null;
  priority: string | null; assignee_id: string | null; assignee: string | null; fixed_by: string | null;
  fixed_in_sha: string; fixed_in_change_set: number | null; source: Record<string, unknown>; updated_at: string | null;
  body?: Record<string, string>; version?: number; found_in_run?: number | null; retest_run?: number | null;
  history?: { from: string; to: string; by: string; note: string; sha: string; at: string | null }[];
}
export interface BoardDto {
  states: { key: DefectState; label: string }[]; defects: DefectDto[];
  transitions: { from: DefectState; to: DefectState; by: "qa" | "assignee" | "either"; note: boolean }[];
  developers: { id: string; name: string }[]; you: { qa: boolean; developer: boolean; id: string };
}
export interface MoveIn { to: DefectState; note?: string; assignee?: string; change_set_id?: string; result_id?: string }

export interface DashboardDto {
  runs: { id: string; number: number; kind: "manual" | "automated"; title: string; status: string; commit_sha: string;
    commit_source: string; summary: RunDto["summary"]; pass_rate: number | null; finished_at: string | null }[];
  running: { id: string; number: number; kind: string; title: string }[];
  defects: { open: number; by_state: Partial<Record<DefectState, number>>; by_severity: Record<string, number> };
  cases: { total: number; automated: number; never_run: number };
  coverage: { requirements: number; passing: number; failing: number; not_run: number; not_covered: number;
    items: { id: string; key: string; title: string; kind: string; cases: number; state: "passing" | "failing" | "not_run" | "not_covered" }[] };
}
export interface LibraryCase {
  id: string; key: string; title: string; provenance: string; version: number; test_type: string | null; priority: string | null;
  automation: "manual" | "automated"; automated_ref: string | null; steps: number; state: CaseState; scenario: string | null;
  provenance_detail: { created_by?: string | null; agent?: string | null; generation?: number; brd_version?: number; requirement?: string;
    requirement_version?: number; models?: string[]; agent_version_id?: string; revision_of?: string; proposed_by?: string; trigger?: string };
  requirements: { id: string; key: string; title: string; link_id: string }[];
  last: { status: ResultStatus; run: number; kind: string; commit_sha: string } | null;
}
export type CaseState = "ai_draft" | "ba_proposal" | "reviewed" | "approved" | "rejected" | "draft";
export interface GenerationMetrics {
  generated: number; ai_draft: number; ba_proposal: number; reviewed: number; approved: number; rejected: number; draft: number;
  acceptance_rate: number | null; edited_before_acceptance: number; duplicate_rate: number | null; completeness: number | null;
  traceability: number | null; requirement_coverage: number | null;
}
export interface AnalysisEntry { requirement: string; clarity: "clear" | "ambiguous" | "incomplete" | "contradictory"; testable: boolean; issues: string[]; questions: string[]; dependencies: string[]; not_analysed?: boolean }
export interface GenerationDto {
  id: string; number: number; trigger: "ba_approval" | "on_demand" | "revision" | "impact";
  status: "pending" | "analysing" | "generating" | "completed" | "failed";
  params: { package?: number; requirements?: string[]; categories?: string[]; case?: string; comment?: string; from_package?: number };
  requested_by: string | null; agent: string; agent_version_id: string | null; runs: number; failure: string;
  created_at: string | null; finished_at: string | null; summary: { drafted: number; held: number; questions: number };
  analysis?: AnalysisEntry[]; metrics?: GenerationMetrics;
  report?: {
    package?: number; drafted?: { key: string; title: string; requirement: string; scenario: string | null; complete: boolean }[];
    dropped?: Record<string, number>; duplicates?: { title: string; requirement: string; duplicate_of: string }[];
    gaps?: string[]; under_covered?: string[]; held_for_clarification?: string[]; questions_posted?: number; analysed?: number;
    impact?: { new: { key: string; title: string }[]; modified: { key: string; title: string; from_version: number; to_version: number; changed: string[] }[];
      removed: { key: string; title: string }[]; affected_cases: { case: string; title: string; requirement: string; reason: string }[] };
  };
}
export interface GenerationsDto {
  items: GenerationDto[]; categories: string[]; metrics: GenerationMetrics; can_generate: boolean;
  packages: { id: string; number: number; title: string; decided_at: string | null; requirements: { id: string; key: string; title: string; kind: string }[] }[];
}
export interface LibraryDto { cases: LibraryCase[]; requirements: { id: string; key: string; title: string; kind: string }[]; can_edit: boolean }

export type Severity = "critical" | "high" | "medium" | "low" | "info" | "unknown";
export type FindingStatus = "open" | "confirmed" | "false_positive" | "accepted_risk" | "fixed";
export interface FindingDto {
  id: string; key: string; tool: "trivy" | "zap" | "manual"; category: "vulnerability" | "secret" | "web" | "other";
  rule_id: string; title: string; severity: Severity; location: string; fixed_version: string; description: string;
  references: string[]; status: FindingStatus; triage_note: string; triaged_by: string | null; defect: string | null;
  seen_in_latest: boolean; updated_at: string | null;
}
export interface ScanDto {
  id: string; number: number; status: "running" | "completed" | "failed"; commit_sha: string; commit_source: string;
  kinds: string[]; active: boolean; active_reason: string; authorised_by: string | null; started_by: string | null;
  database: Record<string, unknown>; summary: { findings?: number; new?: number; reopened?: number; by_severity?: Record<string, number>; by_tool?: Record<string, number> };
  report: { web?: { status?: string; mode?: string; error?: string }; job_status?: string }; failure: string;
  started_at: string | null; finished_at: string | null;
}
export interface DbUpdateDto { id: string; status: "queued" | "succeeded" | "failed"; metadata: Record<string, unknown>; failure: string; created_at: string | null; finished_at: string | null }
export interface SecurityDto {
  findings: FindingDto[]; scans: ScanDto[]; database: DbUpdateDto | null; open_by_severity: Record<Severity, number>; can_scan: boolean;
}

const base = (p: string) => `/api/v1/projects/${encodeURIComponent(p)}/qa`;
const id = encodeURIComponent;
export const qaApi = {
  security: (p: string) => request<SecurityDto>("GET", `${base(p)}/security`),
  startScan: (p: string, body: { kinds: string[]; active: boolean; reason: string }) => request<ScanDto>("POST", `${base(p)}/security/scans`, body),
  triage: (p: string, f: string, status: FindingStatus, note: string) => request<FindingDto>("POST", `${base(p)}/security/findings/${id(f)}/triage`, { status, note }),
  findingDefect: (p: string, f: string) => request<FindingDto>("POST", `${base(p)}/security/findings/${id(f)}/defect`),
  recordFinding: (p: string, body: { title: string; severity: Severity; category: string; location: string; description: string }) =>
    request<FindingDto>("POST", `${base(p)}/security/findings`, body),
  database: (p: string) => request<{ current: DbUpdateDto | null; latest: DbUpdateDto | null; can_update: boolean }>("GET", `${base(p)}/security/database`),
  updateDatabase: (p: string) => request<DbUpdateDto>("POST", `${base(p)}/security/database`),
  generations: (p: string) => request<GenerationsDto>("GET", `${base(p)}/generations`),
  generation: (p: string, g: string) => request<GenerationDto>("GET", `${base(p)}/generations/${id(g)}`),
  generate: (p: string, body: { package_id?: string; requirement_ids: string[]; categories: string[] }) =>
    request<GenerationDto>("POST", `${base(p)}/generations`, body),
  approveCases: (p: string, caseIds: string[], note = "") => request("POST", `${base(p)}/cases/approve`, { case_ids: caseIds, note }),
  rejectCase: (p: string, c: string, reason: string) => request("POST", `${base(p)}/cases/${id(c)}/reject`, { reason }),
  reviseCase: (p: string, c: string, comment: string) => request<GenerationDto>("POST", `${base(p)}/cases/${id(c)}/revise`, { comment }),
  dashboard: (p: string) => request<DashboardDto>("GET", `${base(p)}/workbench/dashboard`),
  library: (p: string) => request<LibraryDto>("GET", `${base(p)}/workbench/library`),
  runs: (p: string) => request<{ items: RunDto[] }>("GET", `${base(p)}/runs`),
  run: (p: string, r: string) => request<RunDto>("GET", `${base(p)}/runs/${id(r)}`),
  startRun: (p: string, body: { title: string; suite_id?: string; case_ids?: string[]; change_set_id?: string }) =>
    request<RunDto>("POST", `${base(p)}/runs`, body),
  record: (p: string, r: string, res: string, body: { status: ResultStatus; steps: { actual: string; status: StepStatus }[]; notes: string }) =>
    request<RunDto>("PUT", `${base(p)}/runs/${id(r)}/results/${id(res)}`, body),
  evidence: (p: string, r: string, res: string, file: File) =>
    uploadFile<EvidenceDto>(`${base(p)}/runs/${id(r)}/results/${id(res)}/evidence?filename=${id(file.name)}`, file),
  evidenceUrl: (p: string, e: string) => `${base(p)}/evidence/${id(e)}`,
  startAutomated: (p: string, body: { title: string; suites: string[] }) => request<RunDto>("POST", `${base(p)}/runs/automated`, body),
  fetches: (p: string) => request<{ items: FetchDto[]; can_approve: boolean; can_request: boolean }>("GET", `${base(p)}/dependencies`),
  requestFetch: (p: string, reason: string) => request<FetchDto>("POST", `${base(p)}/dependencies`, { reason }),
  decideFetch: (p: string, f: string, approve: boolean, note: string) =>
    request<FetchDto>("POST", `${base(p)}/dependencies/${id(f)}/decision`, { approve, note }),
  complete: (p: string, r: string) => request<RunDto>("POST", `${base(p)}/runs/${id(r)}/complete`),
  abort: (p: string, r: string) => request<RunDto>("POST", `${base(p)}/runs/${id(r)}/abort`),
  qualityReport: (p: string) => request<QualityReportDto>("GET", `${base(p)}/report`),
  signoffs: (p: string) => request<{ items: SignOffDto[]; can_sign: boolean }>("GET", `${base(p)}/signoffs`),
  prepareSignoff: (p: string) => request<SignOffDto>("POST", `${base(p)}/signoffs`, {}),
  decideSignoff: (p: string, s: string, decision: "approve" | "reject", note: string) =>
    request<SignOffDto>("POST", `${base(p)}/signoffs/${id(s)}/decision`, { decision, note }),
  startUat: (p: string, body: { title: string; case_ids?: string[]; suite_id?: string; hours: number }) => request<UatDto>("POST", `${base(p)}/uat`, body),
  uat: (p: string, r: string) => request<UatDto>("GET", `${base(p)}/uat/${id(r)}`),
  stopUat: (p: string, r: string) => request("POST", `${base(p)}/uat/${id(r)}/stop`),
  clientUat: (p: string) => request<{ items: UatDto[] }>("GET", `/api/v1/portal/projects/${id(p)}/uat`),
  answerUat: (p: string, r: string, s: string, body: { accepted: boolean; comment: string; report_problem: boolean }) =>
    request<UatDto>("PUT", `/api/v1/portal/projects/${id(p)}/uat/${id(r)}/scenarios/${id(s)}`, body),
  board: (p: string, mine = false) => request<BoardDto>("GET", `${base(p)}/defects${mine ? "?mine=true" : ""}`),
  defect: (p: string, d: string) => request<DefectDto>("GET", `${base(p)}/defects/${id(d)}`),
  report: (p: string, body: { title: string; body: Record<string, string>; from_result_id?: string }) =>
    request<DefectDto>("POST", `${base(p)}/defects`, body),
  move: (p: string, d: string, body: MoveIn) => request<DefectDto>("POST", `${base(p)}/defects/${id(d)}/move`, body),
};

/** The moves this person may make from a defect's state: QA's, the assignee's, or either. The server decides. */
export function movesFor(board: Pick<BoardDto, "transitions" | "you">, defect: Pick<DefectDto, "state" | "assignee_id">) {
  const assignee = defect.assignee_id === board.you.id;
  return board.transitions.filter((t) => t.from === defect.state && (
    t.by === "qa" ? board.you.qa : t.by === "assignee" ? assignee : board.you.qa || assignee));
}

/** A result's overall status as recorded steps allow it: a pass needs every step passed. */
export function allowedResults(steps: { status: StepStatus }[]): ResultStatus[] {
  const allPassed = steps.every((s) => s.status === "passed");
  return (["passed", "failed", "blocked", "skipped", "not_run"] as ResultStatus[]).filter((s) => s !== "passed" || allPassed);
}

export const STATE_TONE: Record<DefectState, "neutral" | "info" | "pending" | "success" | "error" | "warning"> = {
  new: "warning", triaged: "info", assigned: "info", in_progress: "pending", fixed: "pending",
  ready_for_retest: "pending", retesting: "pending", closed: "success", reopened: "error",
};
export const SEVERITY_TONE: Record<string, "error" | "warning" | "info" | "neutral"> = {
  critical: "error", high: "error", medium: "warning", low: "neutral",
};

/** Library filters: every chosen filter must match; text matches the key, title or automated ref. */
export function filterCases(cases: LibraryCase[], f: { text?: string; type?: string; automation?: string; last?: string; coverage?: string }) {
  const text = (f.text ?? "").trim().toLowerCase();
  return cases.filter((c) =>
    (!text || `${c.key} ${c.title} ${c.automated_ref ?? ""}`.toLowerCase().includes(text))
    && (!f.type || c.test_type === f.type)
    && (!f.automation || c.automation === f.automation)
    && (!f.last || (f.last === "never" ? c.last === null : c.last?.status === f.last))
    && (!f.coverage || (f.coverage === "linked" ? c.requirements.length > 0 : c.requirements.length === 0)));
}

/** The focused runner's step keys: P pass, F fail, B block, N not run. */
export const STEP_KEYS: Record<string, StepStatus> = { p: "passed", f: "failed", b: "blocked", n: "not_run" };

export const CASE_STATE: Record<CaseState, [string, "info" | "pending" | "success" | "neutral" | "warning"]> = {
  ai_draft: ["AI draft", "info"], ba_proposal: ["BA proposal", "pending"], reviewed: ["Reviewed", "success"],
  approved: ["Approved", "success"], rejected: ["Rejected", "neutral"], draft: ["Draft", "warning"],
};
/** Only reviewed and approved cases run; AI drafts and BA proposals wait for QA's approval. */
export const runnable = (state: CaseState) => state === "reviewed" || state === "approved";
export const approvable = (state: CaseState) => state === "ai_draft" || state === "ba_proposal";

/** Findings worth attention first: open or confirmed, then by severity. */
export const SEVERITY_ORDER: Severity[] = ["critical", "high", "medium", "low", "info", "unknown"];
export const NEEDS_REASON: FindingStatus[] = ["false_positive", "accepted_risk"];

