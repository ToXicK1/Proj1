import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { EmptyState, Skeleton, StatusPill, type Tone } from "../components/ui";
import { type ItemDto, workApi } from "./workApi";
import { AutomatedReport, DependencyFetches, StartAutomated } from "./QaAutomated";
import { type ResultDto, type ResultStatus, type RunDto, type StepStatus, allowedResults, qaApi } from "./qaApi";

// Test Execution (Phase 3a): a run binds exact case versions to one commit; each step records what was actually seen;
// evidence goes to storage; a completed run never changes. A failed result can be raised as a defect straight away.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");
const RESULT: Record<ResultStatus, [string, Tone]> = {
  not_run: ["Not run", "neutral"], passed: ["Passed", "success"], failed: ["Failed", "error"],
  blocked: ["Blocked", "warning"], skipped: ["Skipped", "neutral"],
};
const RUN: Record<RunDto["status"], [string, Tone]> = {
  in_progress: ["In progress", "pending"], completed: ["Completed", "success"], aborted: ["Aborted", "neutral"],
};
const human = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

export function RunSummary({ run }: { run: RunDto }) {
  const s = run.summary;
  if (!s.total) return null;
  if (run.kind === "uat") return <span className="small muted">{s.passed ?? 0} accepted · {s.failed ?? 0} not accepted · {s.not_run ?? 0} not answered of {s.total}</span>;
  return <span className="small muted">{s.passed ?? 0} passed · {s.failed ?? 0} failed · {s.blocked ?? 0} blocked · {s.not_run ?? 0} not run of {s.total}</span>;
}

function StartRun({ projectId, onStarted }: { projectId: string; onStarted: (r: RunDto) => void }) {
  const [suites, setSuites] = useState<ItemDto[]>([]);
  const [cases, setCases] = useState<ItemDto[]>([]);
  const [title, setTitle] = useState("");
  const [suite, setSuite] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    void workApi.items(projectId, "qa_security", { kind: "test_suite" }).then((r) => setSuites(r.items)).catch(() => undefined);
    void workApi.items(projectId, "qa_security", { kind: "test_case" }).then((r) => setCases(r.items)).catch(() => undefined);
  }, [projectId]);
  const start = async () => {
    setError(null);
    try {
      onStarted(await qaApi.startRun(projectId, { title, ...(suite ? { suite_id: suite } : { case_ids: chosen }) }));
    } catch (e) { setError(problem(e)); }
  };
  return (
    <form className="stack-sm qa-start" aria-label="Start a test run" onSubmit={(e) => { e.preventDefault(); void start(); }}>
      <label>Run title<input value={title} maxLength={200} placeholder="e.g. Booking smoke, sprint 2" onChange={(e) => setTitle(e.target.value)} /></label>
      <label>Suite
        <select value={suite} onChange={(e) => setSuite(e.target.value)}>
          <option value="">Choose cases instead</option>
          {suites.map((s) => <option key={s.id} value={s.id}>{s.key} · {s.title}</option>)}
        </select>
      </label>
      {!suite && (
        <fieldset><legend>Test cases</legend>
          {cases.length === 0 && <p className="muted small">No test cases yet: write them in Test Cases first.</p>}
          {cases.map((c) => (
            <label key={c.id} className="check">
              <input type="checkbox" checked={chosen.includes(c.id)}
                onChange={(e) => setChosen((x) => (e.target.checked ? [...x, c.id] : x.filter((y) => y !== c.id)))} />
              {c.key} · {c.title}{c.provenance === "ai_suggestion" && <span className="muted small"> (AI suggestion: confirm it first)</span>}
            </label>
          ))}
        </fieldset>
      )}
      <p className="muted small">The run tests the latest commit of the project's default branch. Each case is run at its current version.</p>
      <span className="actions"><button type="submit" disabled={!suite && chosen.length === 0}>Start the run</button></span>
      {error && <p role="alert" className="error">{error}</p>}
    </form>
  );
}

function ResultEditor({ projectId, run, result, editable, canReport, onSaved }: {
  projectId: string; run: RunDto; result: ResultDto; editable: boolean; canReport: boolean; onSaved: (r: RunDto) => void;
}) {
  const [steps, setSteps] = useState(result.steps);
  const [status, setStatus] = useState<ResultStatus>(result.status);
  const [notes, setNotes] = useState(result.notes);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [defect, setDefect] = useState<string | null>(null);
  useEffect(() => { setSteps(result.steps); setStatus(result.status); setNotes(result.notes); }, [result]);
  const allowed = allowedResults(steps);
  const setStep = (i: number, patch: Partial<{ actual: string; status: StepStatus }>) =>
    setSteps((s) => s.map((x, n) => (n === i ? { ...x, ...patch } : x)));
  const save = async () => {
    setError(null); setSaved(null);
    try { onSaved(await qaApi.record(projectId, run.id, result.id, { status, steps, notes })); setSaved("Recorded."); }
    catch (e) { setError(problem(e)); }
  };
  const attach = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    try { await qaApi.evidence(projectId, run.id, result.id, file); onSaved(await qaApi.run(projectId, run.id)); }
    catch (e) { setError(problem(e)); }
  };
  const raise = async () => {
    setError(null);
    const failedStep = result.steps.findIndex((s) => s.status === "failed");
    try {
      const d = await qaApi.report(projectId, {
        title: `${result.case_key}: ${result.case_title}`.slice(0, 300), from_result_id: result.id,
        body: { actual: result.steps[failedStep]?.actual || result.notes || "Failed", severity: "medium",
          expected: result.case_steps[failedStep]?.expected || result.expected_result || "",
          steps_to_reproduce: result.case_steps.slice(0, failedStep + 1).map((s, i) => `${i + 1}. ${s.action}`).join("\n") },
      });
      setDefect(d.key);
    } catch (e) { setError(problem(e)); }
  };
  return (
    <section className="qa-result" aria-label={`Result ${result.case_key}`}>
      <header className="row-between">
        <h4>{result.case_key} · {result.case_title} <span className="muted small">version {result.case_version}</span></h4>
        <StatusPill label={RESULT[result.status][0]} tone={RESULT[result.status][1]} />
      </header>
      {result.preconditions && <p className="small"><strong>Before you start:</strong> {result.preconditions}</p>}
      {run.kind === "automated" && (
        <p className="small"><strong>Automated:</strong> <span className="pre">{result.notes}</span></p>
      )}
      {run.kind !== "automated" && <ol className="qa-steps">
        {result.case_steps.map((s, i) => (
          <li key={i}>
            <p><strong>{s.action}</strong>{s.expected && <span className="muted"> · expected: {s.expected}</span>}</p>
            {editable ? (
              <span className="qa-step-entry">
                <input aria-label={`Step ${i + 1} actual result`} placeholder="What actually happened" value={steps[i]?.actual ?? ""}
                  maxLength={4000} onChange={(e) => setStep(i, { actual: e.target.value })} />
                <select aria-label={`Step ${i + 1} result`} value={steps[i]?.status ?? "not_run"}
                  onChange={(e) => setStep(i, { status: e.target.value as StepStatus })}>
                  {(["not_run", "passed", "failed", "blocked"] as StepStatus[]).map((x) => <option key={x} value={x}>{human(x)}</option>)}
                </select>
              </span>
            ) : (
              <p className="small">{steps[i]?.actual || <span className="muted">Nothing recorded</span>} · {human(steps[i]?.status ?? "not_run")}</p>
            )}
          </li>
        ))}
      </ol>}
      {result.expected_result && <p className="small"><strong>Expected overall:</strong> {result.expected_result}</p>}
      {editable ? (
        <div className="stack-sm">
          <label>Notes<textarea rows={2} value={notes} maxLength={8000} onChange={(e) => setNotes(e.target.value)} /></label>
          <span className="actions">
            <label>Result
              <select aria-label={`Result of ${result.case_key}`} value={status} onChange={(e) => setStatus(e.target.value as ResultStatus)}>
                {(["not_run", "passed", "failed", "blocked", "skipped"] as ResultStatus[]).map((x) =>
                  <option key={x} value={x} disabled={!allowed.includes(x)}>{RESULT[x][0]}{x === "passed" && !allowed.includes(x) ? " (every step must pass)" : ""}</option>)}
              </select>
            </label>
            <button type="button" onClick={() => void save()}>Record result</button>
            <label className="standards-file"><span>Add evidence</span>
              <input type="file" accept=".png,.jpg,.jpeg,.pdf,.txt,.csv,.md" aria-label={`Evidence for ${result.case_key}`}
                onChange={(e) => void attach(e.target.files?.[0])} />
            </label>
          </span>
        </div>
      ) : run.kind !== "automated" && result.notes && <p className="small">{result.notes}</p>}
      {result.evidence.length > 0 && (
        <ul className="list small" aria-label={`Evidence of ${result.case_key}`}>
          {result.evidence.map((e) => <li key={e.id}><a href={qaApi.evidenceUrl(projectId, e.id)}>{e.filename}</a>
            <span className="muted"> · {Math.ceil(e.size_bytes / 1024)} KB · sha256 {e.sha256.slice(0, 12)}</span></li>)}
        </ul>
      )}
      {result.status === "failed" && !defect && canReport && (
        <button type="button" className="secondary small" onClick={() => void raise()}>Raise a defect</button>)}
      {defect && <p className="small" role="status">Raised {defect} on the defect board.</p>}
      {saved && <p className="small muted" role="status">{saved}</p>}
      {error && <p role="alert" className="error small">{error}</p>}
    </section>
  );
}

function RunDetail({ projectId, runId, canRun, onChange }: { projectId: string; runId: string; canRun: boolean; onChange: () => void }) {
  const [run, setRun] = useState<RunDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { qaApi.run(projectId, runId).then(setRun).catch((e) => setError(problem(e))); }, [projectId, runId]);
  const waiting = run?.kind === "automated" && run.status === "in_progress";
  useEffect(() => {  // an automated run finishes in the executor; check back until its reports are in
    if (!waiting) return undefined;
    const t = window.setInterval(() => {
      void qaApi.run(projectId, runId).then((r) => { setRun(r); if (r.status !== "in_progress") onChange(); }).catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(t);
  }, [waiting, projectId, runId, onChange]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!run) return <Skeleton />;
  const editable = canRun && run.status === "in_progress" && run.kind === "manual";
  const finish = async (abort: boolean) => {
    setError(null);
    try { setRun(await (abort ? qaApi.abort : qaApi.complete)(projectId, run.id)); onChange(); } catch (e) { setError(problem(e)); }
  };
  return (
    <div className="stack" aria-label={`Run ${run.number}`}>
      <header className="row-between">
        <div>
          <h3>Run {run.number}: {run.title}</h3>
          <p className="small muted">Testing {run.commit_source} at <code>{run.commit_sha.slice(0, 12)}</code> · started by {run.started_by}</p>
        </div>
        <StatusPill label={RUN[run.status][0]} tone={RUN[run.status][1]} />
      </header>
      {run.status !== "in_progress" && <p className="small"><RunSummary run={run} />{run.summary.total ? " · " : ""}This run is finished and no longer changes.</p>}
      {run.kind === "automated" && <AutomatedReport projectId={projectId} run={run} />}
      {run.results?.map((r) => <ResultEditor key={r.id} projectId={projectId} run={run} result={r} editable={editable} canReport={canRun} onSaved={setRun} />)}
      {editable && (
        <span className="actions">
          <button type="button" onClick={() => void finish(false)}>Complete the run</button>
          <button type="button" className="secondary" onClick={() => void finish(true)}>Abort</button>
        </span>
      )}
    </div>
  );
}

export function QaRuns({ projectId, canRun }: { projectId: string; canRun: boolean }) {
  const [runs, setRuns] = useState<RunDto[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [starting, setStarting] = useState<"manual" | "automated" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { qaApi.runs(projectId).then((r) => setRuns(r.items)).catch((e) => setError(problem(e))); }, [projectId]);
  useEffect(load, [load]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!runs) return <Skeleton />;
  return (
    <div className="qa-layout">
      <aside className="stack-sm" aria-label="Test runs">
        {canRun && <span className="actions">
          <button type="button" onClick={() => { setStarting("manual"); setOpen(null); }}>New manual run</button>
          <button type="button" className="secondary" onClick={() => { setStarting("automated"); setOpen(null); }}>Run automated tests</button>
        </span>}
        {runs.length === 0 && <EmptyState title="No test runs yet.">{canRun ? "Start one from a suite or a few cases." : "QA's runs appear here."}</EmptyState>}
        <ul className="list">
          {runs.map((r) => (
            <li key={r.id}>
              <button type="button" className={`link-button${open === r.id ? " active" : ""}`} onClick={() => { setOpen(r.id); setStarting(null); }}>
                Run {r.number}: {r.title}{r.kind === "automated" ? " (automated)" : r.kind === "uat" ? " (UAT, answered by the client)" : ""}</button>
              <div><StatusPill label={RUN[r.status][0]} tone={RUN[r.status][1]} /> <RunSummary run={r} /></div>
            </li>
          ))}
        </ul>
      </aside>
      <div>
        {starting === "manual" && <StartRun projectId={projectId} onStarted={(r) => { setStarting(null); setOpen(r.id); load(); }} />}
        {starting === "automated" && <StartAutomated projectId={projectId} onStarted={(r) => { setStarting(null); setOpen(r.id); load(); }} />}
        {open && !starting && <RunDetail key={open} projectId={projectId} runId={open} canRun={canRun} onChange={load} />}
        {!open && !starting && runs.length > 0 && <p className="muted">Choose a run to see its results.</p>}
        <details className="qa-deps">
          <summary>Test dependencies</summary>
          <DependencyFetches projectId={projectId} />
        </details>
      </div>
    </div>
  );
}
