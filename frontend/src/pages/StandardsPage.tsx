import { useCallback, useEffect, useState } from "react";
import { useLocation, useParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { PageHeader, Panel, Skeleton, StatusPill, type Tone } from "../components/ui";
import { ACCEPT, AREA_LABELS, type StandardDto, type StandardRule, type StandardsOverviewDto, standardsApi } from "../workspace/standardsApi";

// The project's standards. The administrator uploads a document per area, reviews the rules the AI drafted from it,
// edits them, and approves; approved rules are what every AI step of that role follows. The team reads its areas.

const STATUS: Record<StandardDto["status"], [string, Tone]> = {
  reading: ["Reading the document", "pending"], drafting: ["The AI is drafting rules", "pending"],
  review: ["Waiting for your review", "pending"], approved: ["Approved", "success"],
  superseded: ["Replaced by a newer version", "neutral"], failed: ["Could not be read", "error"],
};
const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");

function RulesEditor({ projectId, doc, onDone }: { projectId: string; doc: StandardDto; onDone: () => void }) {
  const [rules, setRules] = useState<StandardRule[]>(doc.rules);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setRules(doc.rules), [doc.id, doc.rules]);
  const set = (i: number, patch: Partial<StandardRule>) => setRules((r) => r.map((x, n) => (n === i ? { ...x, ...patch } : x)));
  const save = async (andApprove: boolean) => {
    setBusy(true); setError(null);
    try {
      await standardsApi.setRules(projectId, doc.id, rules.filter((r) => r.rule.trim()));
      if (andApprove) await standardsApi.approve(projectId, doc.id);
      onDone();
    } catch (e) { setError(problem(e)); } finally { setBusy(false); }
  };
  return (
    <div className="stack-sm" aria-label={`Rules for ${AREA_LABELS[doc.area]}`}>
      <p className="muted small">{doc.failure || `The AI drafted ${doc.drafted_rules.length} rule(s) from the document. Check each one: keep, change, remove or add, then approve.`}</p>
      <ol className="standards-rules">
        {rules.map((r, i) => (
          <li key={i} className="standards-rule">
            <input aria-label={`Rule ${i + 1} title`} value={r.title} maxLength={120} placeholder="Short title"
              onChange={(e) => set(i, { title: e.target.value })} />
            <textarea aria-label={`Rule ${i + 1}`} value={r.rule} maxLength={1500} rows={2}
              onChange={(e) => set(i, { rule: e.target.value })} />
            <span className="actions">
              <select aria-label={`Rule ${i + 1} kind`} value={r.kind} onChange={(e) => set(i, { kind: e.target.value as StandardRule["kind"] })}>
                <option value="mandatory">Mandatory</option><option value="recommended">Recommended</option>
              </select>
              <button type="button" className="secondary small" onClick={() => setRules((x) => x.filter((_, n) => n !== i))}>Remove</button>
            </span>
          </li>
        ))}
      </ol>
      <span className="actions">
        <button type="button" className="secondary" onClick={() => setRules((x) => [...x, { title: "", rule: "", kind: "mandatory" }])}>Add a rule</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => void save(false)}>Save</button>
        <button type="button" disabled={busy || !rules.some((r) => r.rule.trim())} onClick={() => void save(true)}>
          Approve {rules.filter((r) => r.rule.trim()).length} rule(s)</button>
      </span>
      {error && <p role="alert" className="error">{error}</p>}
    </div>
  );
}

function DocumentText({ projectId, doc }: { projectId: string; doc: StandardDto }) {
  const [text, setText] = useState<string | null>(null);
  return (
    <details onToggle={(e) => { if ((e.target as HTMLDetailsElement).open && text === null) void standardsApi.document(projectId, doc.id).then((d) => setText(d.text ?? "")); }}>
      <summary>The document: {doc.filename} (version {doc.version}{doc.pages ? `, ${doc.pages} pages` : ""}{doc.text_truncated ? ", read in part" : ""})</summary>
      {text === null ? <p className="muted small">Loading…</p> : <pre className="standards-text">{text}</pre>}
    </details>
  );
}

export function StandardsPage() {
  const { projectId = "" } = useParams();
  const location = useLocation();
  const [data, setData] = useState<StandardsOverviewDto | null>(null);
  const [admin, setAdmin] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failed] = useState<string[]>(((location.state as { failed?: string[] } | null)?.failed) ?? []);
  const load = useCallback(() => {
    standardsApi.overview(projectId).then(setData).catch((e) => setError(problem(e)));
  }, [projectId]);
  useEffect(load, [load]);
  useEffect(() => { api.access().then((a) => setAdmin(a.is_admin)).catch(() => setAdmin(false)); }, []);
  const busyAreas = data?.areas.some((a) => a.latest && ["reading", "drafting"].includes(a.latest.status));
  useEffect(() => {  // reading and drafting happen in the background
    if (!busyAreas) return undefined;
    const t = window.setInterval(load, 3000);
    return () => window.clearInterval(t);
  }, [busyAreas, load]);

  const upload = async (area: StandardDto["area"], file: File | undefined) => {
    if (!file) return;
    setError(null);
    try { await standardsApi.upload(projectId, area, file); load(); } catch (e) { setError(problem(e)); }
  };

  if (error && !data) return <section className="page"><h1>Project standards</h1><p role="alert" className="error">{error}</p></section>;
  if (!data) return <section className="page"><Skeleton lines={6} /></section>;
  const r = data.readiness;
  return (
    <div className="page">
      <PageHeader eyebrow={data.project.name} title="Project standards"
        back={{ to: `/projects/${encodeURIComponent(projectId)}`, label: "Project overview" }}
        meta={r.missing.length
          ? `Waiting for: ${r.missing.map((a) => AREA_LABELS[a]).join(", ")}. No AI work starts on this project until they are approved.`
          : "All the standards this project needs are approved. Every AI step follows them."} />
      {failed.length > 0 && <p role="alert" className="error">Some uploads did not go through: {failed.join("; ")}. Upload them again below.</p>}
      {error && <p role="alert" className="error">{error}</p>}
      <div className="stack">
        {data.areas.map((a) => {
          const doc = a.latest;
          const [label, tone] = doc ? STATUS[doc.status] : [a.required ? "Required: not given yet" : "Not given", a.required ? "error" as Tone : "neutral" as Tone];
          return (
            <Panel key={a.area} title={`${a.label}${a.required ? " (required)" : ""}`} label={`Standard: ${a.label}`}
              aside={<StatusPill label={label} tone={tone} />}>
              <div className="stack-sm">
                {doc && <DocumentText projectId={projectId} doc={doc} />}
                {doc?.status === "failed" && <p className="error small">{doc.failure}</p>}
                {doc?.status === "review" && admin && <RulesEditor projectId={projectId} doc={doc} onDone={load} />}
                {doc?.status === "review" && !admin && <p className="muted small">The administrator is reviewing these rules.</p>}
                {a.approved && (
                  <div>
                    <p className="small"><strong>Approved rules</strong> (version {a.approved.version}) — every {a.area === "general" ? "AI step" : `${a.label} AI step`} follows them:</p>
                    <ol className="standards-approved">
                      {a.approved.rules.map((x, i) => <li key={i}><StatusPill label={x.kind === "mandatory" ? "Mandatory" : "Recommended"} tone={x.kind === "mandatory" ? "info" : "neutral"} /> <strong>{x.title}</strong>: {x.rule}</li>)}
                    </ol>
                  </div>
                )}
                {admin && (
                  <label className="standards-file">
                    <span>{doc ? "Upload a new version" : "Upload the document"}</span>
                    <input type="file" accept={ACCEPT} aria-label={`Upload the ${a.label} standard`}
                      onChange={(e) => void upload(a.area, e.target.files?.[0])} />
                  </label>
                )}
              </div>
            </Panel>
          );
        })}
      </div>
    </div>
  );
}
