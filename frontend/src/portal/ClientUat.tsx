import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { StatusPill } from "../components/ui";
import { type UatDto, type UatScenario, qaApi } from "../workspace/qaApi";

// The client's acceptance testing (Phase 3d): open the temporary preview, try each scenario and say whether it is
// what you asked for. Your answers are your input to the team, recorded as yours; a problem you report goes to QA.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");

function Scenario({ projectId, uat, s, onSaved }: { projectId: string; uat: UatDto; s: UatScenario; onSaved: (u: UatDto) => void }) {
  const [comment, setComment] = useState(s.comment ?? "");
  const [report, setReport] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const open = uat.status === "in_progress";
  const send = async (accepted: boolean) => {
    setError(null);
    try { onSaved(await qaApi.answerUat(projectId, uat.id, s.id, { accepted, comment, report_problem: !accepted && report })); }
    catch (e) { setError(problem(e)); }
  };
  return (
    <li className="stack-sm" aria-label={`Scenario ${s.key}`}>
      <div className="row-between">
        <strong>{s.key} · {s.title}</strong>
        <StatusPill label={s.answer === "accepted" ? "You accepted it" : s.answer === "not_accepted" ? "You did not accept it" : "Not answered"}
          tone={s.answer === "accepted" ? "success" : s.answer === "not_accepted" ? "error" : "neutral"} />
      </div>
      {s.why && <p className="small">{s.why}</p>}
      {s.before && <p className="small muted">Before you start: {s.before}</p>}
      {s.steps.length > 0 && <ol className="small">{s.steps.map((st, i) => <li key={i}>{st.action}{st.expected && <span className="muted"> → {st.expected}</span>}</li>)}</ol>}
      {s.expected && <p className="small"><strong>What should happen:</strong> {s.expected}</p>}
      {open && (
        <>
          <label className="small">Your comment<textarea rows={2} maxLength={4000} value={comment} onChange={(e) => setComment(e.target.value)}
            placeholder="Needed if it is not right: say what you saw" /></label>
          <label className="check small"><input type="checkbox" checked={report} onChange={(e) => setReport(e.target.checked)} />
            If I do not accept it, report it to QA as a problem</label>
          <span className="actions">
            <button type="button" onClick={() => void send(true)}>Accept</button>
            <button type="button" className="secondary" disabled={!comment.trim()} onClick={() => void send(false)}>Not accepted</button>
          </span>
        </>
      )}
      {error && <p role="alert" className="error small">{error}</p>}
    </li>
  );
}

export function ClientUat({ projectId, tick, onOpen }: { projectId: string; tick: number; onOpen?: (open: boolean) => void }) {
  const [items, setItems] = useState<UatDto[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { qaApi.clientUat(projectId).then((r) => setItems(r.items)).catch((e) => setError(problem(e))); }, [projectId]);
  useEffect(load, [load, tick]);
  const current = items?.find((u) => u.status === "in_progress");
  useEffect(() => { onOpen?.(Boolean(current)); }, [current, onOpen]);
  if (error) return <p role="alert" className="error small">{error}</p>;
  if (!current) return null;
  const saved = (u: UatDto) => setItems((xs) => (xs ?? []).map((x) => (x.id === u.id ? u : x)));
  const p = current.preview;
  return (
    <section className="stack-sm" aria-label="Acceptance testing">
      <h2>Acceptance testing: {current.title}</h2>
      <p className="small">Try the app and tell the team, for each scenario, whether it does what you asked for. {current.answered} of {current.total} answered.</p>
      {p?.status === "ready" && p.open_url && (
        <p><a className="button" href={p.open_url} target="_blank" rel="noreferrer">Open the app to test</a>
          <span className="small muted"> available until {new Date(p.expires_at).toLocaleTimeString()}</span></p>
      )}
      {p?.status === "starting" && <p className="small muted" role="status">The app is starting; this takes a minute.</p>}
      {p && (p.status === "stopped" || p.status === "expired" || p.status === "failed") &&
        <p className="small muted">The test app is not running now. You can still answer; ask QA to open it again if you need it.</p>}
      <ul className="list">{current.scenarios.map((s) => <Scenario key={s.id} projectId={projectId} uat={current} s={s} onSaved={saved} />)}</ul>
    </section>
  );
}
