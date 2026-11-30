import { request, uploadFile } from "../api";

// Project standards: the documents an administrator gives for a project (per area), read by the worker, turned into
// rules by the AI, reviewed and approved by the administrator, and followed by every AI step of that role.

export type StandardArea = "general" | "project_manager" | "business_analyst" | "solution_architect" | "ui_ux_designer"
  | "software_developer" | "qa_security" | "devops_release";
export interface StandardRule { title: string; rule: string; kind: "mandatory" | "recommended" }
export interface StandardDto {
  id: string; area: StandardArea; area_label: string; version: number;
  status: "reading" | "drafting" | "review" | "approved" | "superseded" | "failed";
  filename: string; size_bytes: number; pages: number | null; text_chars: number; text_truncated: boolean; failure: string;
  drafted_rules: StandardRule[]; rules: StandardRule[]; approved_at: string | null; created_at: string | null; text?: string;
}
export interface StandardsOverviewDto {
  project: { id: string; name: string };
  readiness: { required: StandardArea[]; approved: StandardArea[]; missing: StandardArea[]; enforced: boolean };
  areas: { area: StandardArea; label: string; required: boolean; latest: StandardDto | null; approved: StandardDto | null }[];
}

export const AREA_LABELS: Record<StandardArea, string> = {
  general: "All steps", project_manager: "Project management", business_analyst: "Requirements",
  solution_architect: "Architecture", ui_ux_designer: "Design", software_developer: "Development",
  qa_security: "Testing and security", devops_release: "DevOps and release",
};
export const AREAS = Object.keys(AREA_LABELS) as StandardArea[];
export const ACCEPT = ".pdf,.docx,.md,.txt";

const base = (p: string) => `/api/v1/projects/${encodeURIComponent(p)}/standards`;
export const standardsApi = {
  overview: (p: string) => request<StandardsOverviewDto>("GET", base(p)),
  upload: (p: string, area: StandardArea, file: File) =>
    uploadFile<StandardDto>(`${base(p)}?area=${encodeURIComponent(area)}&filename=${encodeURIComponent(file.name)}`, file),
  document: (p: string, id: string) => request<StandardDto>("GET", `${base(p)}/${encodeURIComponent(id)}`),
  setRules: (p: string, id: string, rules: StandardRule[]) =>
    request<StandardDto>("PUT", `${base(p)}/${encodeURIComponent(id)}/rules`, { rules }),
  approve: (p: string, id: string) => request<StandardDto>("POST", `${base(p)}/${encodeURIComponent(id)}/approve`),
};

/** Which areas are still needed before the project can start: the kind's required areas without a chosen file. */
export function missingAreas(required: StandardArea[], chosen: Partial<Record<StandardArea, File | null>>): StandardArea[] {
  return required.filter((a) => !chosen[a]);
}
