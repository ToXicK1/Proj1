import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { EmptyState, Skeleton, StatusPill } from "../components/ui";
import { type ChangeSetDto, repoApi } from "../ide/repoApi";
import { type BoardDto, type DefectDto, type DefectState, type RunDto, SEVERITY_TONE, STATE_TONE, movesFor, qaApi } from "./qaApi";

// The defect board (Phase 3a). QA reports, triages and assigns; the assigned developer starts and fixes, naming the
// change set; the fix is retested once that change set is reviewed; QA closes it only with a passing retest on the
// fixed build. Every rule is the server's; this screen offers only the moves the server allows this person.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");
const ACTION: Partial<Record<DefectState, string>> = {
  triaged: "Triage", assigned: "Assign", in_progress: "Start work", fixed: "Mark fixed", ready_for_retest: "Send to retest",
  retesting: "Start retest", closed: "Close", reopened: "Reopen",
};

function Move({ projectId, board, defect, to, note, onDone }: {
  projectId: string; board: BoardDto; defect: DefectDto; to: DefectState; note: boolean; onDone: (d: DefectDto) => void;
}) {
  const [text, setText] = useState("");
  const [assignee, setAssignee] = useState(defect.assignee_id ?? "");
  const [changeSet, setChangeSet] = useState("");
  const [result, setResult] = useState("");
  const [sets, setSets] = useState<ChangeSetDto[]>([]);
  const [runs, setRuns] = useState<RunDto[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (to === "fixed") void repoApi.changeSets(projectId).then((r) => setSets(r.items.filter((c) => c.head_sha))).catch(() => undefined);
    if (to === "closed" && defect.state === "retesting") {
      void qaApi.runs(projectId).then(async (r) => setRuns(await Promise.all(r.items.slice(0, 10).map((x) => qaApi.run(projectId, x.id))))).catch(() => undefined);
    }
  }, [projectId, to, defect.state]);
  const passing = runs.flatMap((r) => (r.results ?? []).filter((x) => x.status === "passed").map((x) => ({ run: r, result: x })));
  const label = to === "closed" && defect.state === "retesting" ? "Close: retest passed" : ACTION[to] ?? to;
  const go = async () => {
    setError(null);
    try {
      onDone(await qaApi.move(projectId, defect.id, {
        to, note: text, ...(to === "assigned" ? { assignee } : {}), ...(to === "fixed" ? { change_set_id: changeSet } : {}),
        ...(result ? { result_id: result } : {}),
      }));
    } catch (e) { setError(problem(e)); }
  };
  return (
    <div className="qa-move stack-sm">
      {to === "assigned" && (
        <label>Developer
          <select aria-label="Assign to" value={assignee} onChange={(e) => setAssignee(e.target.value)}>
            <option value="">Choose a Software Developer</option>
            {board.developers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
        </label>
      )}
      {to === "fixed" && (
        <label>Change set with the fix
          <select aria-label="Change set with the fix" value={changeSet} onChange={(e) => setChangeSet(e.target.value)}>
            <option value="">Choose a change set</option>
            {sets.map((c) => <option key={c.id} value={c.id}>#{c.number} {c.title} ({c.status.replace("_", " ")})</option>)}
          </select>
        </label>
      )}
      {to === "closed" && defect.state === "retesting" && (
        <label>Passing retest result
          <select aria-label="Passing retest result" value={result} onChange={(e) => setResult(e.target.value)}>
            <option value="">Choose the result</option>
            {passing.map(({ run, result: x }) => <option key={x.id} value={x.id}>Run {run.number} · {x.case_key} · {run.commit_sha.slice(0, 10)}</option>)}
          </select>
        </label>
      )}
      {(note || to === "reopened") && (
        <label>Why<input aria-label={`Why: ${label}`} value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} /></label>
      )}
      <span className="actions"><button type="button" onClick={() => void go()}>{label}</button></span>
      {error && <p role="alert" className="error small">{error}</p>}
    </div>
  );
}

function DefectDetail({ projectId, board, id, onChange }: { projectId: string; board: BoardDto; id: string; onChange: () => void }) {
  const [d, setD] = useState<DefectDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { qaApi.defect(projectId, id).then(setD).catch((e) => setError(problem(e))); }, [projectId, id]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!d) return <Skeleton />;
  const moves = movesFor(board, d);
  const body = d.body ?? {};
  return (
    <section className="stack qa-defect" aria-label={`Defect ${d.key}`}>
      <header className="row-between">
        <h3>{d.key} · {d.title}</h3>
        <span><StatusPill label={d.state_label} tone={STATE_TONE[d.state]} /> {d.severity && <StatusPill label={d.severity} tone={SEVERITY_TONE[d.severity]} />}</span>
      </header>
      <dl className="qa-facts">
        <dt>What happens</dt><dd>{body.actual}</dd>
        {body.expected && <><dt>Expected</dt><dd>{body.expected}</dd></>}
        {body.steps_to_reproduce && <><dt>Steps to reproduce</dt><dd className="pre">{body.steps_to_reproduce}</dd></>}
        {body.reported_by && <><dt>Reported by</dt><dd>{body.reported_by}</dd></>}
        {body.found_in_sha && <><dt>Found in</dt><dd><code>{body.found_in_sha.slice(0, 12)}</code>{d.found_in_run ? ` (run ${d.found_in_run})` : ""}</dd></>}
        <dt>Assigned to</dt><dd>{d.assignee ?? "Nobody yet"}</dd>
        {d.fixed_in_sha && <><dt>Fix</dt><dd>change set #{d.fixed_in_change_set} at <code>{d.fixed_in_sha.slice(0, 12)}</code> by {d.fixed_by}</dd></>}
        {d.retest_run && <><dt>Retest</dt><dd>passed in run {d.retest_run}</dd></>}
      </dl>
      {moves.length > 0 ? (
        <div className="stack-sm" aria-label="What you can do">
          {moves.map((m) => <Move key={m.to} projectId={projectId} board={board} defect={d} to={m.to} note={m.note}
            onDone={(next) => { setD(next); onChange(); }} />)}
        </div>
      ) : <p className="muted small">{d.state === "closed" ? "Closed." : "Waiting for someone else's step."}</p>}
      <details>
        <summary>History ({d.history?.length ?? 0})</summary>
        <ol className="list small">
          {d.history?.map((h, i) => <li key={i}>{h.from ? `${h.from.replace(/_/g, " ")} → ` : ""}<strong>{h.to.replace(/_/g, " ")}</strong> by {h.by}
            {h.note && <> · “{h.note}”</>}{h.sha && <> · <code>{h.sha.slice(0, 10)}</code></>}</li>)}
        </ol>
      </details>
    </section>
  );
}

function ReportDefect({ projectId, onDone }: { projectId: string; onDone: (d: DefectDto) => void }) {
  const [title, setTitle] = useState("");
  const [actual, setActual] = useState("");
  const [expected, setExpected] = useState("");
  const [steps, setSteps] = useState("");
  const [severity, setSeverity] = useState("medium");
  const [error, setError] = useState<string | null>(null);
  const go = async () => {
    setError(null);
    try { onDone(await qaApi.report(projectId, { title, body: { actual, expected, steps_to_reproduce: steps, severity } })); }
    catch (e) { setError(problem(e)); }
  };
  return (
    <form className="stack-sm" aria-label="Report a defect" onSubmit={(e) => { e.preventDefault(); void go(); }}>
      <label>Title<input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} /></label>
      <label>What happens<textarea rows={2} value={actual} onChange={(e) => setActual(e.target.value)} /></label>
      <label>What should happen<textarea rows={2} value={expected} onChange={(e) => setExpected(e.target.value)} /></label>
      <label>Steps to reproduce<textarea rows={3} value={steps} onChange={(e) => setSteps(e.target.value)} /></label>
      <label>Severity
        <select value={severity} onChange={(e) => setSeverity(e.target.value)}>
          {["critical", "high", "medium", "low"].map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </label>
      <span className="actions"><button type="submit" disabled={!title.trim() || !actual.trim()}>Report the defect</button></span>
      {error && <p role="alert" className="error">{error}</p>}
    </form>
  );
}

/** `mine`: the developer's view, only what is assigned to them. */
export function DefectBoard({ projectId, mine = false }: { projectId: string; mine?: boolean }) {
  const [board, setBoard] = useState<BoardDto | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [reporting, setReporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { qaApi.board(projectId, mine).then(setBoard).catch((e) => setError(problem(e))); }, [projectId, mine]);
  useEffect(load, [load]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!board) return <Skeleton lines={6} />;
  const columns = board.states.filter((s) => !mine || !["new", "triaged"].includes(s.key));
  return (
    <div className="stack">
      <div className="row-between">
        <p className="muted small">{mine ? "Defects QA assigned to you. Start, fix in a change set, and send to retest once it is reviewed."
          : "New → Triaged → Assigned → In progress → Fixed → Ready for retest → Retesting → Closed, or Reopened."}</p>
        {board.you.qa && !mine && <button type="button" onClick={() => { setReporting(true); setOpen(null); }}>Report a defect</button>}
      </div>
      {board.defects.length === 0 && <EmptyState title={mine ? "Nothing assigned to you." : "No defects."} />}
      <div className="qa-board" role="list" aria-label="Defect board">
        {columns.map((col) => {
          const items = board.defects.filter((d) => d.state === col.key);
          return (
            <section key={col.key} className="qa-column" role="listitem" aria-label={`${col.label} (${items.length})`}>
              <h4>{col.label} <span className="muted small">{items.length}</span></h4>
              {items.map((d) => (
                <button key={d.id} type="button" className={`qa-card${open === d.id ? " active" : ""}`}
                  onClick={() => { setOpen(d.id); setReporting(false); }}>
                  <strong>{d.key}</strong> {d.title}
                  <span className="small muted">{d.severity ?? ""}{d.assignee ? ` · ${d.assignee}` : ""}</span>
                </button>
              ))}
            </section>
          );
        })}
      </div>
      {reporting && <ReportDefect projectId={projectId} onDone={(d) => { setReporting(false); setOpen(d.id); load(); }} />}
      {open && !reporting && <DefectDetail key={open} projectId={projectId} board={board} id={open} onChange={load} />}
    </div>
  );
}
