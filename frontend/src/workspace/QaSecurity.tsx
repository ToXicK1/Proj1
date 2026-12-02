import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError } from "../api";
import { EmptyState, Skeleton, StatusPill, type Tone } from "../components/ui";
import {
  type DbUpdateDto, type FindingDto, type FindingStatus, NEEDS_REASON, SEVERITY_ORDER, type ScanDto, type SecurityDto,
  type Severity, qaApi,
} from "./qaApi";

// Security testing (Phase 3c). Trivy checks the commit's dependencies and secrets offline, against the
// organization's vulnerability database (an administrator downloads it); ZAP checks the running app, the test
// preview, on a private network. Findings are tracked across scans; QA triages them and raises defects. Secret values
// are never stored or shown. Every rule is the server's.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");
const human = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const SEV_TONE: Record<Severity, Tone> = { critical: "error", high: "error", medium: "warning", low: "neutral", info: "neutral", unknown: "neutral" };
const STATUS_TONE: Record<FindingStatus, Tone> = { open: "warning", confirmed: "error", false_positive: "neutral", accepted_risk: "info", fixed: "success" };
const SCAN_TONE: Record<ScanDto["status"], Tone> = { running: "pending", completed: "success", failed: "error" };
const KIND_LABEL: Record<string, string> = { dependencies: "Dependencies (Trivy)", secrets: "Secrets (Trivy)", web: "Running app (ZAP)" };

export function databaseLine(db: DbUpdateDto | null): string {
  if (!db) return "Not downloaded yet: an administrator downloads it before dependency and secret scans can run.";
  const built = String(db.metadata.UpdatedAt ?? "").slice(0, 10);
  return `Vulnerability database built ${built || "on an unknown date"}, downloaded ${String(db.finished_at ?? "").slice(0, 10)}.`;
}

function FindingRow({ projectId, f, canEdit, onDone }: { projectId: string; f: FindingDto; canEdit: boolean; onDone: () => void }) {
  const [status, setStatus] = useState<FindingStatus>(f.status);
  const [note, setNote] = useState(f.triage_note);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const act = async (fn: () => Promise<unknown>) => { setError(null); try { await fn(); onDone(); } catch (e) { setError(problem(e)); } };
  return (
    <>
      <tr className={f.status === "false_positive" || f.status === "fixed" ? "qw-row-quiet" : ""}>
        <td><button type="button" className="link-button" onClick={() => setOpen(!open)} aria-expanded={open}>{f.key}</button></td>
        <td><StatusPill label={human(f.severity)} tone={SEV_TONE[f.severity]} /></td>
        <td><strong>{f.title}</strong><div className="muted">{f.tool} · {f.rule_id}{!f.seen_in_latest && " · not seen in the latest scan"}</div></td>
        <td className="qw-break">{f.location}{f.fixed_version && <div className="muted">fixed in {f.fixed_version}</div>}</td>
        <td><StatusPill label={human(f.status)} tone={STATUS_TONE[f.status]} />{f.defect && <div className="muted">{f.defect}</div>}</td>
      </tr>
      {open && (
        <tr><td colSpan={5}>
          <div className="stack-sm qw-finding">
            <p className="small pre">{f.description}</p>
            {f.references.length > 0 && <p className="small">{f.references.map((r) => <a key={r} href={r} target="_blank" rel="noreferrer noopener">{r} </a>)}</p>}
            {f.triage_note && <p className="small muted">Triage: {f.triage_note}{f.triaged_by ? ` (${f.triaged_by})` : ""}</p>}
            {canEdit && (
              <span className="actions">
                <select aria-label={`Triage ${f.key}`} value={status} onChange={(e) => setStatus(e.target.value as FindingStatus)}>
                  {(["open", "confirmed", "false_positive", "accepted_risk", "fixed"] as FindingStatus[]).map((s) => <option key={s} value={s}>{human(s)}</option>)}
                </select>
                <input aria-label={`Reason for ${f.key}`} placeholder={NEEDS_REASON.includes(status) ? "Reason (required)" : "Note"} value={note}
                  maxLength={2000} onChange={(e) => setNote(e.target.value)} />
                <button type="button" className="secondary small" onClick={() => void act(() => qaApi.triage(projectId, f.id, status, note))}>Save triage</button>
                {!f.defect && <button type="button" className="small" onClick={() => void act(() => qaApi.findingDefect(projectId, f.id))}>Raise a defect</button>}
              </span>
            )}
            {error && <p role="alert" className="error small">{error}</p>}
          </div>
        </td></tr>
      )}
    </>
  );
}

function StartScan({ projectId, hasDb, onStarted }: { projectId: string; hasDb: boolean; onStarted: () => void }) {
  const [kinds, setKinds] = useState<string[]>(hasDb ? ["dependencies", "secrets", "web"] : ["web"]);
  const [active, setActive] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const go = async () => {
    setError(null);
    try { await qaApi.startScan(projectId, { kinds, active, reason }); onStarted(); } catch (e) { setError(problem(e)); }
  };
  return (
    <form className="stack-sm qa-start" aria-label="Start a security scan" onSubmit={(e) => { e.preventDefault(); void go(); }}>
      <fieldset><legend>What to scan</legend>
        <div className="qw-checks">
          {Object.entries(KIND_LABEL).map(([k, label]) => (
            <label key={k} className="check"><input type="checkbox" checked={kinds.includes(k)} disabled={k !== "web" && !hasDb}
              onChange={(e) => setKinds((x) => (e.target.checked ? [...x, k] : x.filter((y) => y !== k)))} />{label}</label>
          ))}
        </div>
      </fieldset>
      {kinds.includes("web") && (
        <label className="check"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          Active scan: send attack-style requests to the app (only ever the project's own test preview, on a private network)</label>
      )}
      {active && (
        <label>Why an active scan is needed <span className="muted small">(you authorise it; recorded and audited)</span>
          <input aria-label="Why an active scan is needed" value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} /></label>
      )}
      <p className="muted small">The scan runs on the latest commit of the default branch. A passive web scan only observes; nothing reaches the internet.</p>
      <span className="actions"><button type="submit" disabled={kinds.length === 0 || (active && !reason.trim())}>Start the scan</button></span>
      {error && <p role="alert" className="error small">{error}</p>}
    </form>
  );
}

function RecordFinding({ projectId, onDone }: { projectId: string; onDone: () => void }) {
  const [f, setF] = useState({ title: "", severity: "medium" as Severity, category: "web", location: "", description: "" });
  const [error, setError] = useState<string | null>(null);
  const go = async () => {
    setError(null);
    try { await qaApi.recordFinding(projectId, f); setF({ ...f, title: "", location: "", description: "" }); onDone(); } catch (e) { setError(problem(e)); }
  };
  return (
    <form className="stack-sm qa-start" aria-label="Record a finding" onSubmit={(e) => { e.preventDefault(); void go(); }}>
      <label>Finding<input value={f.title} maxLength={300} onChange={(e) => setF({ ...f, title: e.target.value })} /></label>
      <span className="actions">
        <label>Severity<select value={f.severity} onChange={(e) => setF({ ...f, severity: e.target.value as Severity })}>
          {SEVERITY_ORDER.filter((s) => s !== "unknown").map((s) => <option key={s} value={s}>{human(s)}</option>)}</select></label>
        <label>Kind<select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
          {["web", "vulnerability", "secret", "other"].map((c) => <option key={c} value={c}>{human(c)}</option>)}</select></label>
        <label>Where<input value={f.location} maxLength={500} placeholder="URL, file or component" onChange={(e) => setF({ ...f, location: e.target.value })} /></label>
      </span>
      <label>Details<textarea rows={2} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
      <span className="actions"><button type="submit" disabled={!f.title.trim()}>Record the finding</button></span>
      {error && <p role="alert" className="error small">{error}</p>}
    </form>
  );
}

export function QaSecurity({ projectId }: { projectId: string }) {
  const [data, setData] = useState<SecurityDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [panel, setPanel] = useState<"scan" | "record" | null>(null);
  const [filter, setFilter] = useState({ severity: "", status: "active", tool: "" });
  const load = useCallback(() => { qaApi.security(projectId).then(setData).catch((e) => setError(problem(e))); }, [projectId]);
  useEffect(load, [load]);
  const running = data?.scans.some((s) => s.status === "running");
  useEffect(() => {
    if (!running) return undefined;
    const t = window.setInterval(load, 4000);
    return () => window.clearInterval(t);
  }, [running, load]);
  const shown = useMemo(() => (data?.findings ?? []).filter((f) =>
    (!filter.severity || f.severity === filter.severity) && (!filter.tool || f.tool === filter.tool)
    && (filter.status === "" || (filter.status === "active" ? ["open", "confirmed"].includes(f.status) : f.status === filter.status))), [data, filter]);
  if (error && !data) return <p role="alert" className="error">{error}</p>;
  if (!data) return <Skeleton lines={6} />;
  const set = (k: keyof typeof filter) => (e: { target: { value: string } }) => setFilter((x) => ({ ...x, [k]: e.target.value }));
  return (
    <div className="stack" aria-label="Security testing">
      <div className="row-between">
        <p className="small muted">{databaseLine(data.database)}</p>
        {data.can_scan && <span className="actions">
          <button type="button" onClick={() => setPanel(panel === "scan" ? null : "scan")} aria-expanded={panel === "scan"}>Scan</button>
          <button type="button" className="secondary" onClick={() => setPanel(panel === "record" ? null : "record")} aria-expanded={panel === "record"}>Record a finding</button>
        </span>}
      </div>
      {panel === "scan" && <StartScan projectId={projectId} hasDb={data.database !== null} onStarted={() => { setPanel(null); load(); }} />}
      {panel === "record" && <RecordFinding projectId={projectId} onDone={() => { setPanel(null); load(); }} />}
      <div className="qw-tiles qw-tiles-small" aria-label="Open findings by severity">
        {(["critical", "high", "medium", "low"] as Severity[]).map((s) => (
          <div key={s} className={`qw-tile${data.open_by_severity[s] ? ` qw-${SEV_TONE[s]}` : ""}`}>
            <span className="qw-tile-label">{human(s)}, open</span><strong className="qw-tile-value">{data.open_by_severity[s]}</strong></div>
        ))}
      </div>
      <section aria-label="Findings">
        <div className="qw-filters">
          <select aria-label="Finding status" value={filter.status} onChange={set("status")}>
            <option value="active">Open and confirmed</option><option value="">Every status</option>
            {(["open", "confirmed", "false_positive", "accepted_risk", "fixed"] as FindingStatus[]).map((s) => <option key={s} value={s}>{human(s)}</option>)}</select>
          <select aria-label="Severity" value={filter.severity} onChange={set("severity")}><option value="">Every severity</option>
            {SEVERITY_ORDER.map((s) => <option key={s} value={s}>{human(s)}</option>)}</select>
          <select aria-label="Tool" value={filter.tool} onChange={set("tool")}><option value="">Every tool</option>
            <option value="trivy">Trivy</option><option value="zap">ZAP</option><option value="manual">Recorded by hand</option></select>
        </div>
        {data.findings.length === 0 ? <EmptyState title="No findings yet.">Run a scan, or record one found by hand.</EmptyState> : (
          <div className="qw-table-wrap">
            <table className="table small qw-table" aria-label="Security findings">
              <thead><tr><th>Finding</th><th>Severity</th><th>What</th><th>Where</th><th>Status</th></tr></thead>
              <tbody>{shown.map((f) => <FindingRow key={f.id} projectId={projectId} f={f} canEdit={data.can_scan} onDone={load} />)}</tbody>
            </table>
          </div>
        )}
        <p className="small muted">{shown.length} of {data.findings.length} finding(s). Select a finding to read it, triage it or raise it as a defect.</p>
      </section>
      <section aria-label="Security scans">
        <h3>Scans</h3>
        {data.scans.length === 0 ? <p className="muted small">No scans yet.</p> : (
          <ul className="list small">
            {data.scans.map((s) => (
              <li key={s.id}>
                <strong>Scan {s.number}</strong> <StatusPill label={human(s.status)} tone={SCAN_TONE[s.status]} />{" "}
                {s.kinds.map((k) => KIND_LABEL[k] ?? k).join(", ")}{s.active && " · ACTIVE"} · {s.commit_source} <code>{s.commit_sha.slice(0, 10)}</code>
                {s.status === "completed" && ` · ${s.summary.findings ?? 0} finding(s), ${s.summary.new ?? 0} new${s.summary.reopened ? `, ${s.summary.reopened} reopened` : ""}`}
                {s.report.web?.status && s.report.web.status !== "completed" && <span className="muted"> · web scan: {s.report.web.error ?? s.report.web.status}</span>}
                {s.active && <div className="muted">Authorised by {s.authorised_by}: “{s.active_reason}”</div>}
                {s.failure && <div className="error">{s.failure}</div>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

/** The administrator's control: download the organization's vulnerability database (the one job with internet). */
export function VulnerabilityDatabase({ projectId }: { projectId: string }) {
  const [data, setData] = useState<{ current: DbUpdateDto | null; latest: DbUpdateDto | null; can_update: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { qaApi.database(projectId).then(setData).catch((e) => setError(problem(e))); }, [projectId]);
  useEffect(load, [load]);
  const busy = data?.latest?.status === "queued";
  useEffect(() => {
    if (!busy) return undefined;
    const t = window.setInterval(load, 4000);
    return () => window.clearInterval(t);
  }, [busy, load]);
  if (!data) return error ? <p className="error small">{error}</p> : <Skeleton />;
  return (
    <div className="stack-sm" aria-label="Vulnerability database">
      <p className="small">{databaseLine(data.current)}</p>
      <p className="muted small">Dependency and secret scans run offline against this copy. Downloading it is the only security job that reaches the internet; it fetches Trivy's published database and nothing else.</p>
      {data.latest?.status === "failed" && <p className="error small">The last download failed: {data.latest.failure}</p>}
      {data.can_update && (
        <span className="actions"><button type="button" disabled={busy} onClick={() => void qaApi.updateDatabase(projectId).then(load).catch((e) => setError(problem(e)))}>
          {busy ? "Downloading…" : data.current ? "Download the latest database" : "Download the database"}</button></span>
      )}
      {error && <p role="alert" className="error small">{error}</p>}
    </div>
  );
}
