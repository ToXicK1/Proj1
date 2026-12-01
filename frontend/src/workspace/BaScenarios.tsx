import { useCallback, useEffect, useState } from "react";
import { ApiError, request } from "../api";
import { EmptyState, Skeleton, StatusPill } from "../components/ui";
import { CASE_STATE, type CaseState } from "./qaApi";

// The Business Analyst's side of testing (your brief of 2026-12-01): the BA defines WHAT the system should do and may
// suggest test scenarios for their requirements; QA designs and approves the test cases. A suggestion lands in QA's
// test library as a "BA proposal"; the BA can never approve a test case.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");
interface BaViewDto {
  requirements: { id: string; key: string; title: string }[];
  suggestions: { id: string; key: string; title: string; state: CaseState; requirement: string | null }[];
}

export function BaScenarios({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const [lib, setLib] = useState<BaViewDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [form, setForm] = useState({ requirement: "", title: "", objective: "", steps: "" });
  const load = useCallback(() => {
    request<BaViewDto>("GET", `/api/v1/projects/${encodeURIComponent(projectId)}/qa/cases/proposals`).then(setLib).catch((e) => setError(problem(e)));
  }, [projectId]);
  useEffect(load, [load]);
  if (error && !lib) {
    return <p className="muted">Test scenarios can be suggested once QA works on this project ({error}).</p>;
  }
  if (!lib) return <Skeleton />;
  const submit = async () => {
    setError(null); setDone(null);
    const steps = form.steps.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
      const [action, expected = ""] = l.split(/\s*=>\s*/, 2);
      return { action, expected };
    });
    try {
      await request("POST", `/api/v1/projects/${encodeURIComponent(projectId)}/qa/cases/proposals`, {
        requirement_id: form.requirement, title: form.title,
        body: { objective: form.objective || form.title, steps, test_type: "functional" },
      });
      setDone(`Sent to QA: “${form.title}”.`);
      setForm({ requirement: form.requirement, title: "", objective: "", steps: "" });
      load();
    } catch (e) { setError(problem(e)); }
  };
  const mine = lib.suggestions;
  return (
    <div className="stack">
      <p className="muted">You define what the system must do; QA designs how to test it. You can suggest a scenario for one of your approved
        requirements. QA reviews it and decides; questions from QA's test design AI appear as comments on your requirements.</p>
      {canEdit && (lib.requirements.length === 0 ? <EmptyState title="No approved requirements yet.">Scenarios are suggested for approved requirements.</EmptyState> : (
        <form className="stack-sm qa-start" aria-label="Suggest a test scenario" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
          <label>Requirement
            <select aria-label="Requirement" value={form.requirement} onChange={(e) => setForm({ ...form, requirement: e.target.value })}>
              <option value="">Choose a requirement</option>
              {lib.requirements.map((r) => <option key={r.id} value={r.id}>{r.key} {r.title}</option>)}
            </select>
          </label>
          <label>Scenario<input value={form.title} maxLength={300} placeholder="e.g. A parent books for a child" onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
          <label>Why it matters<input value={form.objective} maxLength={2000} onChange={(e) => setForm({ ...form, objective: e.target.value })} /></label>
          <label>Steps <span className="muted small">(one per line: action =&gt; expected result)</span>
            <textarea rows={4} value={form.steps} onChange={(e) => setForm({ ...form, steps: e.target.value })} /></label>
          <span className="actions"><button type="submit" disabled={!form.requirement || !form.title.trim() || !form.steps.trim()}>Suggest to QA</button></span>
        </form>
      ))}
      {done && <p className="small" role="status">{done}</p>}
      {error && <p role="alert" className="error small">{error}</p>}
      {mine.length > 0 && (
        <section aria-label="Your suggestions">
          <h3>Your suggestions</h3>
          <ul className="list small">
            {mine.map((c) => <li key={c.id}><StatusPill label={CASE_STATE[c.state][0]} tone={CASE_STATE[c.state][1]} /> <strong>{c.key}</strong> {c.title}
              <span className="muted"> · {c.requirement}</span></li>)}
          </ul>
        </section>
      )}
    </div>
  );
}
