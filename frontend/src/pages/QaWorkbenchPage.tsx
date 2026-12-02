import { type KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { EmptyState, PageHeader, Skeleton, StatusPill, type Tone } from "../components/ui";
import { DefectBoard } from "../workspace/DefectBoard";
import { DependencyFetches } from "../workspace/QaAutomated";
import { QaSecurity } from "../workspace/QaSecurity";
import { QaSignOff, QaUat } from "../workspace/QaSignOff";
import { QaRuns } from "../workspace/QaRuns";
import { GeneratePanel, GenerationMetricsRow } from "../workspace/QaGeneration";
import { type ItemDto, workApi } from "../workspace/workApi";
import {
  CASE_STATE, type CaseState, type DashboardDto, type GenerationsDto, type LibraryCase, type LibraryDto, type ResultDto, type ResultStatus, type RunDto, STEP_KEYS,
  type StepStatus, SEVERITY_TONE, allowedResults, approvable, filterCases, qaApi, runnable,
} from "../workspace/qaApi";

// The QA Workbench: QA & Security's own tool (like the Developer's IDE). A dashboard computed from recorded results, a
// test library with requirement coverage, a focused runner for manual runs, the runs, the defect board and the
// dependency fetches. Every rule (who may run, honest results, the board's moves) is enforced on the server.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");
const human = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const RESULT_TONE: Record<ResultStatus, Tone> = { passed: "success", failed: "error", blocked: "warning", skipped: "neutral", not_run: "neutral" };
const COVERAGE: Record<string, [string, Tone]> = {
  passing: ["Passing", "success"], failing: ["Failing", "error"], not_run: ["Not run yet", "pending"], not_covered: ["No test", "warning"],
};
const TABS = [
  ["dashboard", "Dashboard"], ["library", "Test library"], ["runner", "Runner"], ["runs", "Runs"], ["defects", "Defects"],
  ["security", "Security"], ["uat", "Acceptance (UAT)"], ["signoff", "Sign-off"], ["dependencies", "Dependencies"],
] as const;
type Tab = (typeof TABS)[number][0];

function Tile({ label, value, note, tone }: { label: string; value: string; note?: string; tone?: Tone }) {
  return (
    <div className={`qw-tile${tone ? ` qw-${tone}` : ""}`}>
      <span className="qw-tile-label">{label}</span>
      <strong className="qw-tile-value">{value}</strong>
      {note && <span className="small muted">{note}</span>}
    </div>
  );
}

function Dashboard({ projectId, go }: { projectId: string; go: (t: Tab) => void }) {
  const [d, setD] = useState<DashboardDto | null>(null);
  const [gens, setGens] = useState<GenerationsDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    qaApi.dashboard(projectId).then(setD).catch((e) => setError(problem(e)));
    qaApi.generations(projectId).then(setGens).catch(() => undefined);
  }, [projectId]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!d) return <Skeleton lines={6} />;
  const latest = d.runs[d.runs.length - 1];
  const cov = d.coverage;
  const covered = cov.requirements ? Math.round(100 * (cov.requirements - cov.not_covered) / cov.requirements) : null;
  const severe = (d.defects.by_severity.critical ?? 0) + (d.defects.by_severity.high ?? 0);
  return (
    <div className="stack" aria-label="Quality dashboard">
      <div className="qw-tiles">
        <Tile label="Latest run" value={latest?.pass_rate != null ? `${latest.pass_rate}%` : "—"}
          note={latest ? `run ${latest.number} · ${latest.commit_source} ${latest.commit_sha.slice(0, 8)}` : "no finished run yet"}
          tone={latest?.pass_rate == null ? undefined : latest.pass_rate >= 90 ? "success" : latest.pass_rate >= 70 ? "warning" : "error"} />
        <Tile label="Open defects" value={String(d.defects.open)} note={`${severe} critical or high`} tone={severe ? "error" : d.defects.open ? "warning" : "success"} />
        <Tile label="Requirement coverage" value={covered == null ? "—" : `${covered}%`}
          note={cov.requirements ? `${cov.requirements - cov.not_covered} of ${cov.requirements} approved requirements have a test` : "no approved requirements yet"}
          tone={covered == null ? undefined : covered >= 90 ? "success" : covered >= 60 ? "warning" : "error"} />
        <Tile label="Test cases" value={String(d.cases.total)} note={`${d.cases.automated} automated · ${d.cases.never_run} never run`} />
      </div>
      {d.running.length > 0 && <p className="small" role="status">Running now: {d.running.map((r) => `run ${r.number} (${r.kind})`).join(", ")}.</p>}
      <section aria-label="Pass rate by run">
        <h3>Pass rate by run</h3>
        {d.runs.length === 0 ? <EmptyState title="No finished runs yet.">Start a manual run from the library, or an automated one from Runs.</EmptyState> : (
          <div className="qw-bars" role="list">
            {d.runs.map((r) => {
              const total = (r.summary.passed ?? 0) + (r.summary.failed ?? 0) + (r.summary.blocked ?? 0) || 1;
              return (
                <div key={r.id} className="qw-bar" role="listitem"
                  aria-label={`Run ${r.number}: ${r.pass_rate == null ? "nothing decided" : `${r.pass_rate}% passed`}, ${r.summary.passed ?? 0} passed, ${r.summary.failed ?? 0} failed`}
                  title={`Run ${r.number} (${r.kind}) · ${r.commit_sha.slice(0, 10)} · ${r.summary.passed ?? 0} passed, ${r.summary.failed ?? 0} failed, ${r.summary.blocked ?? 0} blocked, ${r.summary.not_run ?? 0} not run`}>
                  <span className="qw-bar-stack">
                    <span className="qw-seg-failed" style={{ height: `${(100 * (r.summary.failed ?? 0)) / total}%` }} />
                    <span className="qw-seg-blocked" style={{ height: `${(100 * (r.summary.blocked ?? 0)) / total}%` }} />
                    <span className="qw-seg-passed" style={{ height: `${(100 * (r.summary.passed ?? 0)) / total}%` }} />
                  </span>
                  <span className="small">{r.number}</span>
                </div>
              );
            })}
          </div>
        )}
        <p className="small muted">Each bar is one finished run: green passed, amber blocked, red failed (cases never run are not counted).</p>
      </section>
      {gens && gens.items.length > 0 && (
        <section aria-label="AI test design">
          <h3>AI test design</h3>
          <p className="small muted">{gens.items.length} generation(s) by the Test Case Generation agent; how reviewers received its drafts.</p>
          <GenerationMetricsRow m={gens.metrics} />
          {gens.metrics.ai_draft + gens.metrics.ba_proposal > 0 && (
            <button type="button" className="secondary small" onClick={() => go("library")}>Review {gens.metrics.ai_draft + gens.metrics.ba_proposal} draft(s)</button>)}
        </section>
      )}
      <div className="qw-two">
        <section aria-label="Requirement coverage">
          <h3>Requirement coverage</h3>
          {cov.items.length === 0 ? <p className="muted small">Coverage appears once the Business Analyst's requirements are approved.</p> : (
            <ul className="list small">
              {cov.items.map((r) => <li key={r.id}><StatusPill label={COVERAGE[r.state][0]} tone={COVERAGE[r.state][1]} /> <strong>{r.key}</strong> {r.title}
                <span className="muted"> · {r.cases} case(s)</span></li>)}
            </ul>
          )}
          {cov.not_covered > 0 && <button type="button" className="secondary small" onClick={() => go("library")}>Link tests in the library</button>}
        </section>
        <section aria-label="Open defects by severity">
          <h3>Open defects</h3>
          {d.defects.open === 0 ? <p className="muted small">No open defects.</p> : (
            <>
              <p className="small">{Object.entries(d.defects.by_severity).map(([s, n]) => <span key={s}><StatusPill label={`${s} ${n}`} tone={SEVERITY_TONE[s]} /> </span>)}</p>
              <p className="small muted">{Object.entries(d.defects.by_state).map(([s, n]) => `${human(s)} ${n}`).join(" · ")}</p>
            </>
          )}
          <button type="button" className="secondary small" onClick={() => go("defects")}>Open the defect board</button>
        </section>
      </div>
    </div>
  );
}

function Library({ projectId, onRun }: { projectId: string; onRun: (run: RunDto) => void }) {
  const [lib, setLib] = useState<LibraryDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [filters, setFilters] = useState({ text: "", type: "", automation: "", last: "", coverage: "", state: "" });
  const [chosen, setChosen] = useState<string[]>([]);
  const [generating, setGenerating] = useState(false);
  const [suites, setSuites] = useState<ItemDto[]>([]);
  const [suite, setSuite] = useState("");
  const load = useCallback(() => {
    qaApi.library(projectId).then(setLib).catch((e) => setError(problem(e)));
    void workApi.items(projectId, "qa_security", { kind: "test_suite" }).then((r) => setSuites(r.items)).catch(() => undefined);
  }, [projectId]);
  useEffect(load, [load]);
  const shown = useMemo(() => (lib ? filterCases(lib.cases, filters).filter((c) => !filters.state || c.state === filters.state) : []), [lib, filters]);
  if (error && !lib) return <p role="alert" className="error">{error}</p>;
  if (!lib) return <Skeleton lines={6} />;
  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setError(null); setNotice(null);
    try { await fn(); setChosen([]); if (done) setNotice(done); load(); } catch (e) { setError(problem(e)); }
  };
  const set = (k: keyof typeof filters) => (e: { target: { value: string } }) => setFilters((f) => ({ ...f, [k]: e.target.value }));
  const types = [...new Set(lib.cases.map((c) => c.test_type).filter(Boolean))] as string[];
  const picked = lib.cases.filter((c) => chosen.includes(c.id));
  const toApprove = picked.filter((c) => approvable(c.state));
  const toRun = picked.filter((c) => runnable(c.state) && c.automation === "manual");
  const toSuite = picked.filter((c) => runnable(c.state));
  const waiting = lib.cases.filter((c) => approvable(c.state)).length;
  const addToSuite = async () => {
    const item = await workApi.item(projectId, suite);
    const keys = [...new Set([...((item.body.cases as string[]) ?? []), ...toSuite.map((c) => c.key)])];
    await workApi.edit(projectId, suite, { expected_version: item.latest_version, body: { ...item.body, cases: keys }, reason: "cases added from the Test Workbench" });
  };
  const source = (c: LibraryCase) => {
    const p = c.provenance_detail;
    if (p.generation) return `Generated by ${p.agent ?? "the AI"} (generation ${p.generation}) from ${p.requirement} v${p.requirement_version}, BRD version ${p.brd_version}${p.models?.length ? `, model ${p.models.join(", ")}` : ""}${p.revision_of ? `, revising ${p.revision_of}` : ""}`;
    if (p.proposed_by) return `Suggested by the Business Analyst for ${p.requirement}`;
    return p.created_by === "ai" ? "Proposed by the AI" : "Written by QA";
  };
  return (
    <div className="stack-sm" aria-label="Test library">
      {lib.can_edit && (
        <div className="row-between">
          <span className="small">{waiting > 0 ? <strong>{waiting} draft(s) wait for your review.</strong> : "No drafts waiting for review."}</span>
          <button type="button" className="secondary" onClick={() => setGenerating((x) => !x)} aria-expanded={generating}>
            {generating ? "Hide test generation" : "Generate test cases from BRD"}</button>
        </div>
      )}
      {generating && <div className="qw-panel"><GeneratePanel projectId={projectId} onChange={load} /></div>}
      <div className="qw-filters">
        <input aria-label="Search test cases" placeholder="Search key, title or automated ref" value={filters.text} onChange={set("text")} />
        <select aria-label="Review state" value={filters.state} onChange={set("state")}><option value="">Every state</option>
          {(["ai_draft", "ba_proposal", "reviewed", "approved"] as CaseState[]).map((s) => <option key={s} value={s}>{CASE_STATE[s][0]}</option>)}</select>
        <select aria-label="Test type" value={filters.type} onChange={set("type")}><option value="">Every type</option>{types.map((t) => <option key={t} value={t}>{human(t)}</option>)}</select>
        <select aria-label="Automation" value={filters.automation} onChange={set("automation")}><option value="">Manual and automated</option><option value="manual">Manual</option><option value="automated">Automated</option></select>
        <select aria-label="Last result" value={filters.last} onChange={set("last")}><option value="">Any last result</option>
          {(["passed", "failed", "blocked", "skipped"] as ResultStatus[]).map((s) => <option key={s} value={s}>{human(s)}</option>)}<option value="never">Never run</option></select>
        <select aria-label="Requirement links" value={filters.coverage} onChange={set("coverage")}><option value="">Linked or not</option><option value="linked">Linked to a requirement</option><option value="unlinked">Not linked</option></select>
      </div>
      <div className="row-between">
        <span className="small muted">{shown.length} of {lib.cases.length} case(s){chosen.length ? ` · ${chosen.length} selected` : ""}</span>
        {lib.can_edit && (
          <span className="actions">
            <button type="button" disabled={toApprove.length === 0}
              onClick={() => void act(() => qaApi.approveCases(projectId, toApprove.map((c) => c.id)), `Approved ${toApprove.map((c) => c.key).join(", ")}.`)}>
              Approve {toApprove.length || ""} draft(s)</button>
            <button type="button" className="secondary" disabled={toRun.length === 0}
              onClick={() => void act(async () => onRun(await qaApi.startRun(projectId, { title: "", case_ids: toRun.map((c) => c.id) })))}>
              Run {toRun.length || ""} manually</button>
            <select aria-label="Suite to add to" value={suite} onChange={(e) => setSuite(e.target.value)}>
              <option value="">Add to suite…</option>{suites.map((s) => <option key={s.id} value={s.id}>{s.key} {s.title}</option>)}</select>
            <button type="button" className="secondary" disabled={!suite || toSuite.length === 0}
              onClick={() => void act(addToSuite, `Added ${toSuite.length} case(s) to the suite.`)}>Add</button>
            <Link className="button secondary" to={`/projects/${encodeURIComponent(projectId)}/work/qa?m=cases`}>New test case</Link>
          </span>
        )}
      </div>
      {notice && <p className="small" role="status">{notice}</p>}
      {error && <p role="alert" className="error small">{error}</p>}
      {lib.cases.length === 0 ? <EmptyState title="No test cases yet.">Generate them from the approved BRD, or write them in Test Cases.</EmptyState> : (
        <div className="qw-table-wrap">
          <table className="table small qw-table" aria-label="Test cases">
            <thead><tr><th aria-label="Select" /><th>Case</th><th>State</th><th>Type</th><th>Automation</th><th>Requirements</th><th>Last result</th></tr></thead>
            <tbody>
              {shown.map((c: LibraryCase) => (
                <tr key={c.id} className={c.state === "ai_draft" || c.state === "ba_proposal" ? "qw-row-draft" : ""}>
                  <td><input type="checkbox" aria-label={`Select ${c.key}`}
                    checked={chosen.includes(c.id)} onChange={(e) => setChosen((x) => (e.target.checked ? [...x, c.id] : x.filter((y) => y !== c.id)))} /></td>
                  <td><strong>{c.key}</strong> {c.title}
                    <div className="small muted" title={source(c)}>{source(c)}</div>
                    {lib.can_edit && approvable(c.state) && (
                      <div className="actions small">
                        <Link to={`/projects/${encodeURIComponent(projectId)}/work/qa?m=cases`}>Review and edit</Link>
                        <button type="button" className="link-button" aria-label={`Reject ${c.key}`} onClick={() => {
                          const reason = window.prompt(`Why is ${c.key} rejected?`);
                          if (reason?.trim()) void act(() => qaApi.rejectCase(projectId, c.id, reason), `Rejected ${c.key}.`);
                        }}>Reject</button>
                        <button type="button" className="link-button" aria-label={`Ask the AI to revise ${c.key}`} onClick={() => {
                          const comment = window.prompt(`What should the AI change in ${c.key}?`);
                          if (comment?.trim()) void act(() => qaApi.reviseCase(projectId, c.id, comment), `The AI is revising ${c.key}; the revision arrives as a new draft.`);
                        }}>Ask AI to revise</button>
                      </div>
                    )}</td>
                  <td><StatusPill label={CASE_STATE[c.state][0]} tone={CASE_STATE[c.state][1]} /></td>
                  <td>{c.test_type ? human(c.test_type) : ""}{c.scenario ? <div className="muted">{human(c.scenario)}</div> : null}{c.priority ? <div className="muted">{c.priority}</div> : null}</td>
                  <td>{c.automation === "automated" ? <span title={c.automated_ref ?? ""}>Automated</span> : `Manual · ${c.steps} step(s)`}</td>
                  <td>
                    {c.requirements.map((r) => (
                      <span key={r.link_id} className="qw-chip" title={r.title}>{r.key}
                        {lib.can_edit && <button type="button" className="link-button" aria-label={`Unlink ${r.key} from ${c.key}`}
                          onClick={() => void act(() => workApi.unlink(projectId, r.link_id))}>×</button>}</span>
                    ))}
                    {lib.can_edit && (
                      <select aria-label={`Link ${c.key} to a requirement`} value="" onChange={(e) => {
                        const to = e.target.value;
                        if (to) void act(() => workApi.link(projectId, c.id, to, "tests"));
                      }}>
                        <option value="">+ link</option>
                        {lib.requirements.filter((r) => !c.requirements.some((x) => x.id === r.id)).map((r) => <option key={r.id} value={r.id}>{r.key} {r.title}</option>)}
                      </select>
                    )}
                  </td>
                  <td>{c.last ? <><StatusPill label={human(c.last.status)} tone={RESULT_TONE[c.last.status]} /> <span className="muted">run {c.last.run}</span></> : <span className="muted">Never run</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="small muted">AI drafts and BA proposals run only after you approve them (the approval is bound to that exact version).
        A case you write or edit yourself counts as reviewed.</p>
    </div>
  );
}

/** One case at a time: P/F/B/N mark the current step and move on; the overall result follows the steps. */
function FocusRunner({ projectId, run, onRun }: { projectId: string; run: RunDto; onRun: (r: RunDto) => void }) {
  const results = run.results ?? [];
  const firstOpen = Math.max(0, results.findIndex((r) => r.status === "not_run"));
  const [index, setIndex] = useState(firstOpen);
  const result: ResultDto | undefined = results[index];
  const [steps, setSteps] = useState(result?.steps ?? []);
  const [current, setCurrent] = useState(0);
  const [notes, setNotes] = useState(result?.notes ?? "");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { setSteps(result?.steps ?? []); setNotes(result?.notes ?? ""); setCurrent(0); setSaved(null); setError(null); }, [result?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!result) return <p className="muted">This run has no cases.</p>;
  const overall: ResultStatus = steps.some((s) => s.status === "failed") ? "failed" : steps.some((s) => s.status === "blocked") ? "blocked"
    : steps.length && steps.every((s) => s.status === "passed") ? "passed" : "not_run";
  const mark = (status: StepStatus, i = current) => {
    setSteps((s) => s.map((x, n) => (n === i ? { ...x, status } : x)));
    setCurrent(Math.min(i + 1, steps.length - 1));
  };
  const onKey = (e: KeyboardEvent) => {
    if ((e.target as HTMLElement).tagName === "INPUT" || (e.target as HTMLElement).tagName === "TEXTAREA") return;
    const status = STEP_KEYS[e.key.toLowerCase()];
    if (status) { e.preventDefault(); mark(status); }
    if (e.key === "ArrowDown") { e.preventDefault(); setCurrent((c) => Math.min(c + 1, steps.length - 1)); }
    if (e.key === "ArrowUp") { e.preventDefault(); setCurrent((c) => Math.max(c - 1, 0)); }
  };
  const record = async (next: boolean) => {
    setError(null);
    try {
      const updated = await qaApi.record(projectId, run.id, result.id, { status: overall, steps, notes });
      onRun(updated);
      setSaved(`Recorded ${result.case_key} as ${human(overall).toLowerCase()}.`);
      if (next && index < results.length - 1) setIndex(index + 1);
      box.current?.focus();
    } catch (e) { setError(problem(e)); }
  };
  const attach = async (file: File | undefined) => {
    if (!file) return;
    try { await qaApi.evidence(projectId, run.id, result.id, file); onRun(await qaApi.run(projectId, run.id)); setSaved(`Attached ${file.name}.`); }
    catch (e) { setError(problem(e)); }
  };
  const done = results.filter((r) => r.status !== "not_run").length;
  return (
    <div ref={box} tabIndex={-1} onKeyDown={onKey} className="qw-runner" aria-label={`Focused runner for run ${run.number}`}>
      <header className="row-between">
        <div>
          <p className="small muted">Run {run.number}: {run.title} · {run.commit_source} <code>{run.commit_sha.slice(0, 10)}</code> · {done} of {results.length} recorded</p>
          <h3>{result.case_key} · {result.case_title} <span className="muted small">version {result.case_version}</span></h3>
        </div>
        <span className="actions">
          <button type="button" className="secondary small" disabled={index === 0} onClick={() => setIndex(index - 1)}>← Previous case</button>
          <button type="button" className="secondary small" disabled={index >= results.length - 1} onClick={() => setIndex(index + 1)}>Next case →</button>
        </span>
      </header>
      {result.preconditions && <p className="small"><strong>Before you start:</strong> {result.preconditions}</p>}
      <p className="small muted">Keys: <kbd>P</kbd> passed · <kbd>F</kbd> failed · <kbd>B</kbd> blocked · <kbd>N</kbd> not run · <kbd>↑</kbd><kbd>↓</kbd> move between steps.</p>
      <ol className="qw-steps">
        {result.case_steps.map((s, i) => (
          <li key={i} className={`qw-step${i === current ? " current" : ""} qw-step-${steps[i]?.status ?? "not_run"}`} onClick={() => setCurrent(i)}>
            <div><strong>{s.action}</strong>{s.expected && <span className="muted"> · expected: {s.expected}</span>}</div>
            <div className="qw-step-entry">
              <input aria-label={`Step ${i + 1} actual result`} placeholder="What actually happened" value={steps[i]?.actual ?? ""} maxLength={4000}
                onChange={(e) => setSteps((x) => x.map((y, n) => (n === i ? { ...y, actual: e.target.value } : y)))} />
              <span className="actions" role="group" aria-label={`Step ${i + 1} result`}>
                {(["passed", "failed", "blocked"] as StepStatus[]).map((st) => (
                  <button key={st} type="button" className={`small ${steps[i]?.status === st ? "" : "secondary"}`} aria-pressed={steps[i]?.status === st}
                    onClick={(e) => { e.stopPropagation(); mark(st, i); }}>{human(st)}</button>
                ))}
              </span>
            </div>
          </li>
        ))}
      </ol>
      <label>Notes<textarea rows={2} value={notes} maxLength={8000} onChange={(e) => setNotes(e.target.value)} /></label>
      <div className="row-between">
        <span className="small">Result from the steps: <StatusPill label={human(overall)} tone={RESULT_TONE[overall]} />
          {!allowedResults(steps).includes("passed") && overall !== "passed" && <span className="muted"> (a pass needs every step passed)</span>}</span>
        <span className="actions">
          <label className="standards-file"><span>Evidence</span>
            <input type="file" accept=".png,.jpg,.jpeg,.pdf,.txt,.csv,.md" aria-label={`Evidence for ${result.case_key}`} onChange={(e) => void attach(e.target.files?.[0])} /></label>
          <button type="button" className="secondary" onClick={() => void record(false)}>Record</button>
          <button type="button" onClick={() => void record(true)}>Record and next</button>
        </span>
      </div>
      {result.evidence.length > 0 && <p className="small">Evidence: {result.evidence.map((e) => <a key={e.id} href={qaApi.evidenceUrl(projectId, e.id)}>{e.filename} </a>)}</p>}
      {saved && <p className="small" role="status">{saved}</p>}
      {error && <p role="alert" className="error small">{error}</p>}
      {done === results.length && (
        <p className="small">Every case is recorded. <button type="button" onClick={() => void qaApi.complete(projectId, run.id).then(onRun).catch((e) => setError(problem(e)))}>Complete the run</button></p>
      )}
    </div>
  );
}

function Runner({ projectId, runId, choose }: { projectId: string; runId: string | null; choose: (id: string | null) => void }) {
  const [open, setOpen] = useState<RunDto[] | null>(null);
  const [run, setRun] = useState<RunDto | null>(null);
  useEffect(() => {
    void qaApi.runs(projectId).then((r) => setOpen(r.items.filter((x) => x.kind === "manual" && x.status === "in_progress")));
  }, [projectId, run?.status]);
  useEffect(() => { if (runId) void qaApi.run(projectId, runId).then(setRun); else setRun(null); }, [projectId, runId]);
  if (!open) return <Skeleton />;
  return (
    <div className="stack-sm" aria-label="Runner">
      <label>Manual run in progress
        <select aria-label="Run to execute" value={runId ?? ""} onChange={(e) => choose(e.target.value || null)}>
          <option value="">Choose a run</option>
          {open.map((r) => <option key={r.id} value={r.id}>Run {r.number}: {r.title}</option>)}
        </select>
      </label>
      {open.length === 0 && !run && <EmptyState title="No manual run in progress.">Select cases in the library and run them, or start one from Runs.</EmptyState>}
      {run && run.status !== "in_progress" && <p className="small">Run {run.number} is finished ({run.status}); its results no longer change.</p>}
      {run && run.status === "in_progress" && <FocusRunner key={run.id} projectId={projectId} run={run} onRun={setRun} />}
    </div>
  );
}

export function QaWorkbenchPage() {
  const { projectId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const tab = (TABS.find(([k]) => k === params.get("tab"))?.[0] ?? "dashboard") as Tab;
  const [who, setWho] = useState<{ qa: boolean; allowed: boolean } | null>(null);
  useEffect(() => {
    api.portalScope(projectId).then((s) => setWho({
      qa: s.kind === "professional" && s.profiles.includes("qa_security"),
      allowed: (s.kind === "professional" && (s.profiles.includes("qa_security") || s.profiles.includes("software_developer"))) || s.kind === "manager",
    })).catch(() => setWho({ qa: false, allowed: false }));
  }, [projectId]);
  const go = (t: Tab, extra: Record<string, string> = {}) => setParams((p) => {
    const n = new URLSearchParams(p); n.set("tab", t); for (const [k, v] of Object.entries(extra)) n.set(k, v); return n;
  });
  if (!who) return <section className="page"><Skeleton lines={6} /></section>;
  const back = { to: `/projects/${encodeURIComponent(projectId)}/work/qa`, label: "QA overview" };
  if (!who.allowed) {
    return (
      <section className="page">
        <PageHeader eyebrow="QA & Security" title="Test Workbench" back={back} />
        <p role="alert" className="error">The Test Workbench is for the project's QA & Security professionals (the Project Manager and the developers can read it).</p>
      </section>
    );
  }
  return (
    <div className="page qw-page">
      <PageHeader eyebrow="QA & Security" title="Test Workbench" back={back}
        meta={who.qa ? "Plan, run and track the project's testing; every result is recorded against a commit." : "You can read QA's work here; QA records it."} />
      <div className="qw-shell">
        <nav className="qw-activity" aria-label="Workbench">
          {TABS.map(([k, label]) => (
            <button key={k} type="button" className={tab === k ? "active" : ""} aria-current={tab === k ? "page" : undefined} onClick={() => go(k)}>{label}</button>
          ))}
        </nav>
        <main className="qw-main">
          {tab === "dashboard" && <Dashboard projectId={projectId} go={go} />}
          {tab === "library" && <Library projectId={projectId} onRun={(r) => go("runner", { run: r.id })} />}
          {tab === "runner" && <Runner projectId={projectId} runId={params.get("run")} choose={(id) => go("runner", id ? { run: id } : {})} />}
          {tab === "runs" && <QaRuns projectId={projectId} canRun={who.qa} />}
          {tab === "defects" && <DefectBoard projectId={projectId} />}
          {tab === "security" && <QaSecurity projectId={projectId} />}
          {tab === "uat" && <QaUat projectId={projectId} canRun={who.qa} />}
          {tab === "signoff" && <QaSignOff projectId={projectId} />}
          {tab === "dependencies" && <DependencyFetches projectId={projectId} />}
        </main>
      </div>
    </div>
  );
}
