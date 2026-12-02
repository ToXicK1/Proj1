import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { EmptyState, Skeleton, StatusPill, type Tone } from "../components/ui";
import { type FetchDto, type PerformanceDto, type ReportedTest, type RunDto, qaApi } from "./qaApi";

// Automated runs and the dependency fetch (Phase 3b). The executor runs the project's own suites against a preview of
// the app on a private network with no internet; results come only from the tools' reports. Dependencies reach that
// offline world only through a fetch an administrator approved.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");
export const SUITE_LABEL: Record<string, string> = { unit: "Unit (pytest)", api: "API (pytest)", browser: "Browser (Playwright)", postman: "API collections (Newman)", performance: "Performance (Locust)" };
const SUITE_STATE: Record<string, [string, Tone]> = {
  ran: ["Ran", "success"], not_run: ["Could not run", "error"], not_requested: ["Not asked for", "neutral"], none_declared: ["None in aidlc.json", "neutral"],
};
const TEST_TONE: Record<ReportedTest["status"], Tone> = { passed: "success", failed: "error", error: "error", skipped: "neutral" };
const ERRORS: Record<string, string> = {
  dependencies_not_fetched: "This commit's lock files do not match the fetched dependencies. Ask for a dependency fetch; an administrator approves it.",
};

export function StartAutomated({ projectId, onStarted }: { projectId: string; onStarted: (r: RunDto) => void }) {
  const [title, setTitle] = useState("");
  const [suites, setSuites] = useState<string[]>(["unit", "api", "browser", "postman"]);
  const [error, setError] = useState<string | null>(null);
  const go = async () => {
    setError(null);
    try { onStarted(await qaApi.startAutomated(projectId, { title, suites })); } catch (e) { setError(problem(e)); }
  };
  return (
    <form className="stack-sm qa-start" aria-label="Start an automated run" onSubmit={(e) => { e.preventDefault(); void go(); }}>
      <label>Run title<input value={title} maxLength={200} placeholder="e.g. Nightly regression" onChange={(e) => setTitle(e.target.value)} /></label>
      <fieldset><legend>Suites</legend>
        {Object.entries(SUITE_LABEL).map(([key, label]) => (
          <label key={key} className="check">
            <input type="checkbox" checked={suites.includes(key)}
              onChange={(e) => setSuites((s) => (e.target.checked ? [...s, key] : s.filter((x) => x !== key)))} />{label}
          </label>
        ))}
      </fieldset>
      <p className="muted small">The project's own tests run against a preview of the app built from the latest commit of the default
        branch, on a private network with no internet. Suites and the start command come from <code>aidlc.json</code> at the repository root.
        Each automated test case is linked to its test through its "automated ref" (for example <code>tests/e2e/test_booking.py::test_book</code>).</p>
      <span className="actions"><button type="submit" disabled={suites.length === 0}>Run the tests</button></span>
      {error && <p role="alert" className="error">{error}</p>}
    </form>
  );
}

/** Locust's own numbers for the load the manifest asked for (capped by the platform), and the targets it set. */
export function PerformanceReport({ perf }: { perf: PerformanceDto }) {
  if (!perf.total) return null;
  const t = perf.total;
  const rows = [...(perf.endpoints ?? []), { ...t, name: "All requests" }];
  return (
    <div className="stack-sm" aria-label="Performance">
      <p className="small"><strong>Load:</strong> {perf.users} user(s), {perf.spawn_rate}/s ramp-up, {perf.seconds} s
        {(perf.capped?.length ?? 0) > 0 && <span className="muted"> (capped by the platform: {perf.capped!.join(", ")})</span>}.
        {" "}<strong>Targets:</strong> {perf.targets?.p95_ms ? `p95 ≤ ${perf.targets.p95_ms} ms` : "no p95 target"}
        {", "}{perf.targets?.error_rate !== undefined ? `errors ≤ ${perf.targets.error_rate}%` : "no error-rate target"}.</p>
      <table className="table small" aria-label="Load test results">
        <thead><tr><th>Endpoint</th><th>Requests</th><th>Errors</th><th>Median</th><th>p95</th><th>p99</th><th>Req/s</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.method}:${r.name}`}><td>{r.method} {r.name}</td><td>{r.requests}</td><td>{r.failures} ({r.error_rate}%)</td>
              <td>{r.median_ms} ms</td><td>{r.p95_ms} ms</td><td>{r.p99_ms} ms</td><td>{r.rps}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function AutomatedReport({ projectId, run }: { projectId: string; run: RunDto }) {
  const a = run.automated;
  if (!a) return null;
  if (run.status === "in_progress") {
    return <p className="small" role="status">Running in the executor: starting the preview, then the suites. This page updates when the reports are in.</p>;
  }
  const tests = a.tests ?? [];
  return (
    <div className="stack-sm" aria-label="Automated report">
      {a.error && <p role="alert" className="error small">{ERRORS[a.error] ?? a.error}</p>}
      <p className="small muted">
        {a.preview?.declared ? (a.preview.reachable ? `The app answered after ${((a.preview.waited_ms ?? 0) / 1000).toFixed(1)} s.` : "The app did not answer.") : "No app preview (unit tests only)."}
        {" "}{run.summary.tests ?? 0} test(s) reported; {a.cases_bound} automated case(s) bound.{a.image ? ` Image ${a.image}.` : ""}
      </p>
      {a.suites && (
        <table className="table small" aria-label="Suites">
          <thead><tr><th>Suite</th><th>State</th><th>Exit code</th><th>Note</th></tr></thead>
          <tbody>
            {Object.entries(a.suites).map(([k, s]) => (
              <tr key={k}><td>{SUITE_LABEL[k] ?? k}</td><td><StatusPill label={SUITE_STATE[s.state]?.[0] ?? s.state} tone={SUITE_STATE[s.state]?.[1]} /></td>
                <td>{s.exit_code ?? (s.timed_out ? "timed out" : "")}</td><td>{s.reason ?? ""}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      {a.performance && <PerformanceReport perf={a.performance} />}
      {tests.length > 0 && (
        <details>
          <summary>Every test the tools reported ({tests.length})</summary>
          <ul className="list small" aria-label="Reported tests">
            {tests.map((t) => <li key={`${t.suite}:${t.id}`}><StatusPill label={t.status} tone={TEST_TONE[t.status]} /> <code>{t.id}</code>
              <span className="muted"> · {t.suite} · {t.seconds}s</span>{t.message && <div className="pre muted">{t.message}</div>}</li>)}
          </ul>
        </details>
      )}
      {(a.unlinked?.length ?? 0) > 0 && (
        <p className="small"><strong>Not linked to a test case:</strong> {a.unlinked!.slice(0, 20).map((x) => <code key={x}>{x} </code>)}
          {a.unlinked!.length > 20 && ` and ${a.unlinked!.length - 20} more`}. Add a test case with that automated ref to track it.</p>
      )}
      {(run.evidence?.length ?? 0) > 0 && (
        <p className="small"><strong>Run files:</strong> {run.evidence!.map((e) => <a key={e.id} href={qaApi.evidenceUrl(projectId, e.id)}>{e.filename} </a>)}</p>
      )}
      {a.files_note && <p className="small muted">{a.files_note}</p>}
    </div>
  );
}

const FETCH: Record<FetchDto["status"], [string, Tone]> = {
  requested: ["Waiting for an administrator", "pending"], queued: ["Fetching", "pending"], succeeded: ["Fetched", "success"],
  failed: ["Failed", "error"], declined: ["Declined", "neutral"],
};

/** The project's dependency fetches: the team asks, an administrator approves or declines. */
export function DependencyFetches({ projectId }: { projectId: string }) {
  const [data, setData] = useState<{ items: FetchDto[]; can_approve: boolean; can_request: boolean } | null>(null);
  const [reason, setReason] = useState("");
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { qaApi.fetches(projectId).then(setData).catch((e) => setError(problem(e))); }, [projectId]);
  useEffect(load, [load]);
  const busy = data?.items.some((f) => f.status === "queued");
  useEffect(() => {
    if (!busy) return undefined;
    const t = window.setInterval(load, 4000);
    return () => window.clearInterval(t);
  }, [busy, load]);
  if (error && !data) return <p role="alert" className="error">{error}</p>;
  if (!data) return <Skeleton />;
  const act = async (fn: () => Promise<unknown>) => { setError(null); try { await fn(); load(); } catch (e) { setError(problem(e)); } };
  return (
    <div className="stack-sm" aria-label="Dependency fetches">
      <p className="muted small">The preview and the test runner have no internet. A project's packages reach them only through a fetch an
        administrator approves: it installs exactly what the lock files pin (binary wheels only, no install scripts) and records every package's hash.</p>
      {data.can_request && (
        <form className="actions" onSubmit={(e) => { e.preventDefault(); void act(async () => { await qaApi.requestFetch(projectId, reason); setReason(""); }); }}>
          <input aria-label="Why the dependencies are needed" placeholder="Why they are needed" value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
          <button type="submit" disabled={!reason.trim()}>Ask for a dependency fetch</button>
        </form>
      )}
      {data.items.length === 0 && <EmptyState title="No dependency fetches yet." />}
      <ul className="list">
        {data.items.map((f) => (
          <li key={f.id} aria-label={`Dependency fetch ${f.number}`}>
            <div className="row-between">
              <span><strong>#{f.number}</strong> {f.reason} <span className="muted small">· {f.commit_source} <code>{f.commit_sha.slice(0, 10)}</code> · asked by {f.requested_by}</span></span>
              <StatusPill label={FETCH[f.status][0]} tone={FETCH[f.status][1]} />
            </div>
            {f.decided_by && <p className="small muted">{f.status === "declined" ? "Declined" : "Approved"} by {f.decided_by}{f.decision_note ? `: ${f.decision_note}` : ""}</p>}
            {f.failure && <p className="small error">{f.failure}</p>}
            {f.packages.length > 0 && (
              <details><summary className="small">{f.packages.length} package(s)</summary>
                <ul className="list small">{f.packages.map((p) => <li key={`${p.ecosystem}:${p.name}`}>{p.ecosystem} · {p.name} {p.version} <code className="muted">{p.hash.slice(0, 24)}</code></li>)}</ul>
              </details>
            )}
            {data.can_approve && f.status === "requested" && (
              <span className="actions">
                <input aria-label={`Note on fetch ${f.number}`} placeholder="Note (optional)" value={notes[f.id] ?? ""}
                  onChange={(e) => setNotes((n) => ({ ...n, [f.id]: e.target.value }))} />
                <button type="button" onClick={() => void act(() => qaApi.decideFetch(projectId, f.id, true, notes[f.id] ?? ""))}>Approve the fetch</button>
                <button type="button" className="secondary" onClick={() => void act(() => qaApi.decideFetch(projectId, f.id, false, notes[f.id] ?? ""))}>Decline</button>
              </span>
            )}
          </li>
        ))}
      </ul>
      {error && <p role="alert" className="error small">{error}</p>}
    </div>
  );
}
