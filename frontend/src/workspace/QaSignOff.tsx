import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { EmptyState, Skeleton, StatusPill, type Tone } from "../components/ui";
import { type ItemDto, workApi } from "./workApi";
import { type Gate, type QualityReportDto, type RunDto, type SignOffDto, type UatDto, qaApi } from "./qaApi";

// Phase 3d: the quality report and QA's sign-off, and user acceptance testing with the client. The report is computed
// from recorded results only; the gates are checked again on the server when QA approves; the AI reviewer's
// recommendation is advice shown apart from the facts. The client answers UAT scenarios in the portal; QA never does.

const problem = (e: unknown) => (e instanceof ApiError ? [e.message, ...e.problems].join(" · ") : "That did not work.");
const SIGNOFF: Record<SignOffDto["status"], [string, Tone]> = {
  reviewing: ["AI reviewer reading", "pending"], awaiting_decision: ["Waiting for QA's decision", "pending"],
  approved: ["Signed off", "success"], rejected: ["Not signed off", "error"],
};
const PREVIEW: Record<string, [string, Tone]> = {
  starting: ["Starting the preview", "pending"], ready: ["Open to the client", "success"], stopped: ["Stopped", "neutral"],
  failed: ["Did not start", "error"], expired: ["Expired", "neutral"],
};

function Gates({ gates }: { gates: Gate[] }) {
  return (
    <ul className="list" aria-label="Sign-off gates">
      {gates.map((g) => (
        <li key={g.key} className="row-between">
          <span><strong>{g.label}</strong><span className="small muted"> · {g.detail}</span></span>
          <StatusPill label={g.passed ? "Met" : g.blocking ? "Blocks sign-off" : "Not met"} tone={g.passed ? "success" : "error"} />
        </li>
      ))}
    </ul>
  );
}

function Facts({ report }: { report: QualityReportDto }) {
  const d = report.data;
  return (
    <div className="stack-sm small" aria-label="Report facts">
      <p>Commit <code>{report.commit_sha.slice(0, 10)}</code> ({report.commit_source}). {d.runs.length} completed run(s) on it;
        {" "}{d.cases_with_results} case(s) with a result: {d.results.passed} passed, {d.results.failed} failed, {d.results.blocked} blocked
        {d.pass_rate !== null && ` (pass rate ${d.pass_rate}%)`}.</p>
      {d.coverage.length > 0 && <p>Requirements: {d.coverage.filter((c) => c.passing).length} of {d.coverage.length} have a passing case.</p>}
      <p>Open defects: {d.open_defects.length}; open security findings: {d.open_findings.length}.</p>
      {d.performance && <p>Load test (run {d.performance.run}): {d.performance.users} users for {d.performance.seconds} s, p95 {d.performance.total.p95_ms} ms,
        {" "}{d.performance.total.error_rate}% errors.</p>}
      {d.uat && <p>UAT {d.uat.run}: {d.uat.accepted} of {d.uat.scenarios} accepted{d.uat.not_answered ? `, ${d.uat.not_answered} not answered` : ""}.</p>}
    </div>
  );
}

/** The quality report as it stands now, the sign-offs, and QA's decision. */
export function QaSignOff({ projectId }: { projectId: string }) {
  const [now, setNow] = useState<QualityReportDto | null>(null);
  const [list, setList] = useState<{ items: SignOffDto[]; can_sign: boolean } | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    qaApi.qualityReport(projectId).then(setNow).catch((e) => setError(problem(e)));
    qaApi.signoffs(projectId).then(setList).catch((e) => setError(problem(e)));
  }, [projectId]);
  useEffect(load, [load]);
  const reviewing = list?.items.some((s) => s.status === "reviewing");
  useEffect(() => {
    if (!reviewing) return undefined;
    const t = window.setInterval(load, 4000);
    return () => window.clearInterval(t);
  }, [reviewing, load]);
  const act = async (fn: () => Promise<unknown>) => { setError(null); try { await fn(); load(); } catch (e) { setError(problem(e)); } };
  if (!list && !error) return <Skeleton />;
  return (
    <div className="stack" aria-label="Quality and sign-off">
      {error && <p role="alert" className="error small">{error}</p>}
      {now && (
        <section className="stack-sm">
          <h2>Quality report now</h2>
          <Facts report={now} />
          <Gates gates={now.gates} />
          {list?.can_sign && (
            <span className="actions"><button type="button" onClick={() => void act(() => qaApi.prepareSignoff(projectId))}>Prepare a sign-off</button></span>
          )}
          <p className="muted small">Preparing freezes this report (with its fingerprint) and asks the AI reviewer for a recommendation.
            Only QA decides; approving is refused while a blocking gate fails.</p>
        </section>
      )}
      <section className="stack-sm">
        <h2>Sign-offs</h2>
        {list?.items.length === 0 && <EmptyState title="No sign-off yet." />}
        <ul className="list">
          {list?.items.map((s) => {
            const ai = s.ai_recommendation ?? {};
            return (
              <li key={s.id} className="stack-sm" aria-label={`Sign-off ${s.number}`}>
                <div className="row-between">
                  <span><strong>#{s.number}</strong> commit <code>{s.commit_sha.slice(0, 10)}</code>
                    <span className="small muted"> · report {s.report.number} · <code>{s.report.sha256?.slice(0, 12)}</code> · by {s.requested_by}</span></span>
                  <StatusPill label={SIGNOFF[s.status][0]} tone={SIGNOFF[s.status][1]} />
                </div>
                <details><summary className="small">The frozen report</summary><Facts report={s.report} /><Gates gates={s.report.gates} /></details>
                <div className="small qa-advice" aria-label="AI recommendation">
                  <strong>AI reviewer (advice only):</strong>{" "}
                  {s.status === "reviewing" ? "reading the report…" : ai.error ? `no recommendation (${ai.error})` :
                    ai.verdict === "ship" ? "ship" : ai.verdict === "do_not_ship" ? "do not ship" : ai.verdict ?? "none"}
                  {(ai.reasons?.length ?? 0) > 0 && <ul className="small">{ai.reasons!.map((r, i) => <li key={i}>{r}</li>)}</ul>}
                </div>
                {s.decided_by && <p className="small">{s.status === "approved" ? "Signed off" : "Not signed off"} by {s.decided_by}{s.decision_note ? `: ${s.decision_note}` : ""}</p>}
                {list.can_sign && (s.status === "awaiting_decision" || s.status === "reviewing") && (
                  <span className="actions">
                    <input aria-label={`Note on sign-off ${s.number}`} placeholder="Note (needed to reject)" value={notes[s.id] ?? ""} maxLength={2000}
                      onChange={(e) => setNotes((n) => ({ ...n, [s.id]: e.target.value }))} />
                    <button type="button" onClick={() => void act(() => qaApi.decideSignoff(projectId, s.id, "approve", notes[s.id] ?? ""))}>Sign off the commit</button>
                    <button type="button" className="secondary" disabled={!(notes[s.id] ?? "").trim()}
                      onClick={() => void act(() => qaApi.decideSignoff(projectId, s.id, "reject", notes[s.id] ?? ""))}>Do not sign off</button>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      </section>
    </div>
  );
}

function StartUat({ projectId, onStarted }: { projectId: string; onStarted: (u: UatDto) => void }) {
  const [cases, setCases] = useState<ItemDto[]>([]);
  const [chosen, setChosen] = useState<string[]>([]);
  const [title, setTitle] = useState("");
  const [hours, setHours] = useState(2);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    void workApi.items(projectId, "qa_security", { kind: "test_case" }).then((r) => setCases(r.items)).catch(() => undefined);
  }, [projectId]);
  const go = async () => {
    setError(null);
    try { onStarted(await qaApi.startUat(projectId, { title, case_ids: chosen, hours })); } catch (e) { setError(problem(e)); }
  };
  return (
    <form className="stack-sm qa-start" aria-label="Start acceptance testing" onSubmit={(e) => { e.preventDefault(); void go(); }}>
      <label>Title<input value={title} maxLength={200} placeholder="e.g. Release 1 acceptance" onChange={(e) => setTitle(e.target.value)} /></label>
      <fieldset><legend>Scenarios for the client</legend>
        {cases.length === 0 && <p className="muted small">No test cases yet.</p>}
        {cases.map((c) => (
          <label key={c.id} className="check">
            <input type="checkbox" checked={chosen.includes(c.id)}
              onChange={(e) => setChosen((x) => (e.target.checked ? [...x, c.id] : x.filter((y) => y !== c.id)))} />{c.key} · {c.title}
          </label>
        ))}
      </fieldset>
      <label>Preview open for
        <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {[1, 2, 3, 4].map((h) => <option key={h} value={h}>{h} hour{h > 1 ? "s" : ""}</option>)}
        </select>
      </label>
      <p className="muted small">The client gets a temporary preview of the latest commit, reachable only through the platform's UAT gateway while
        signed in, and answers each scenario in their portal. Only reviewed or approved cases can be chosen. The preview stops at the end of the window.</p>
      <span className="actions"><button type="submit" disabled={chosen.length === 0}>Open acceptance testing</button></span>
      {error && <p role="alert" className="error">{error}</p>}
    </form>
  );
}

/** The scenarios and the client's answers, read-only for the team. */
export function UatScenarios({ uat }: { uat: UatDto }) {
  return (
    <ul className="list small" aria-label="UAT scenarios">
      {uat.scenarios.map((s) => (
        <li key={s.id}>
          <StatusPill label={s.answer === "accepted" ? "Accepted" : s.answer === "not_accepted" ? "Not accepted" : "Not answered"}
            tone={s.answer === "accepted" ? "success" : s.answer === "not_accepted" ? "error" : "neutral"} /> <strong>{s.key}</strong> {s.title}
          {s.comment && <div className="muted">“{s.comment}”</div>}
        </li>
      ))}
    </ul>
  );
}

/** QA's side of acceptance testing: open it, watch the client's answers, stop the preview, complete the UAT. */
export function QaUat({ projectId, canRun }: { projectId: string; canRun: boolean }) {
  const [runs, setRuns] = useState<RunDto[] | null>(null);
  const [views, setViews] = useState<Record<string, UatDto>>({});
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    qaApi.runs(projectId).then(async (r) => {
      const uats = r.items.filter((x) => x.kind === "uat");
      setRuns(uats);
      const open = await Promise.all(uats.filter((u) => u.status === "in_progress").map((u) => qaApi.uat(projectId, u.id)));
      setViews(Object.fromEntries(open.map((v) => [v.id, v])));
    }).catch((e) => setError(problem(e)));
  }, [projectId]);
  useEffect(load, [load]);
  const starting = Object.values(views).some((v) => v.preview?.status === "starting");
  useEffect(() => {
    const t = window.setInterval(load, starting ? 4000 : 20000);
    return () => window.clearInterval(t);
  }, [starting, load]);
  const act = async (fn: () => Promise<unknown>) => { setError(null); try { await fn(); load(); } catch (e) { setError(problem(e)); } };
  if (!runs && !error) return <Skeleton />;
  return (
    <div className="stack" aria-label="Acceptance testing">
      {canRun && <StartUat projectId={projectId} onStarted={() => load()} />}
      {error && <p role="alert" className="error small">{error}</p>}
      <h2>Acceptance testing</h2>
      {runs?.length === 0 && <EmptyState title="No acceptance testing yet." />}
      <ul className="list">
        {runs?.map((r) => {
          const v = views[r.id];
          const p = v?.preview;
          return (
            <li key={r.id} className="stack-sm" aria-label={`UAT ${r.number}`}>
              <div className="row-between">
                <span><strong>UAT {r.number}</strong> {r.title} <span className="small muted">· <code>{r.commit_sha.slice(0, 10)}</code> · started by {r.started_by}</span></span>
                <StatusPill label={r.status === "in_progress" ? `${v?.answered ?? 0} of ${v?.total ?? "?"} answered` : r.status === "completed" ? "Completed" : "Aborted"}
                  tone={r.status === "completed" ? "success" : r.status === "aborted" ? "neutral" : "pending"} />
              </div>
              {p && <p className="small"><StatusPill label={PREVIEW[p.status]?.[0] ?? p.status} tone={PREVIEW[p.status]?.[1]} />
                {p.status === "ready" && <> until {new Date(p.expires_at).toLocaleTimeString()} · <a href={p.open_url ?? "#"} target="_blank" rel="noreferrer">Open the preview</a></>}
                {p.failure && <span className="error"> {p.failure}</span>}</p>}
              {v && <UatScenarios uat={v} />}
              {canRun && r.status === "in_progress" && (
                <span className="actions">
                  {p && (p.status === "ready" || p.status === "starting") &&
                    <button type="button" className="secondary" onClick={() => void act(() => qaApi.stopUat(projectId, r.id))}>Stop the preview</button>}
                  <button type="button" onClick={() => void act(() => qaApi.complete(projectId, r.id))}>Complete the UAT</button>
                </span>
              )}
              {r.status !== "in_progress" && <p className="small muted">{r.summary.passed ?? 0} accepted · {r.summary.failed ?? 0} not accepted · {r.summary.not_run ?? 0} not answered of {r.summary.total ?? 0}</p>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
