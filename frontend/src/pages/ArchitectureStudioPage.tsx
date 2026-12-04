import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { C4Canvas } from "../architecture/C4Canvas";
import { ErdDesigner } from "../architecture/ErdDesigner";
import { MermaidView } from "../architecture/MermaidView";
import { type C4Diagram, LEVELS, compareDiagrams, emptyDiagram, isC4, levelName, toMermaid } from "../architecture/c4";
import { EmptyState, PageHeader, Skeleton } from "../components/ui";
import { ItemStatus, ProvenanceTag, Records } from "../workspace/Records";
import { Packages } from "../workspace/Screens";
import { type ItemDto, type KindDto, workApi } from "../workspace/workApi";

// The Architecture Studio: the Solution Architect's own tool (like the Developer's IDE and QA's Workbench). Diagrams are
// `architecture_diagram` records: saving makes a new version, and a diagram is approved in a package like any record.
// Who may read or edit, and whether a diagram is sound, is decided on the server.

const SA = "solution_architect";
const TABS = [["diagrams", "C4 diagrams"], ["components", "Components"], ["database", "Database"], ["reviews", "Reviews"]] as const;
type Tab = (typeof TABS)[number][0];
const COMPONENT_KINDS = ["component"];
const problem = (e: unknown) => (e instanceof ApiError ? [e.message, ...(e.problems ?? [])].join(" ") : "That did not work.");

function download(name: string, text: string, type: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}

function NewDiagram({ projectId, onMade, onCancel }: { projectId: string; onMade: (i: ItemDto) => void; onCancel: () => void }) {
  const [title, setTitle] = useState("");
  const [level, setLevel] = useState(LEVELS[0][0]);
  const [diagram, setDiagram] = useState<C4Diagram>(emptyDiagram());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <section className="stack-sm" aria-label="New diagram">
      <h2>New C4 diagram</h2>
      <div className="actions">
        <label className="grow">Title<input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} /></label>
        <label>Level<select value={level} onChange={(e) => setLevel(e.target.value)}>
          {LEVELS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      </div>
      <C4Canvas value={diagram} diagramType={level} onChange={setDiagram} />
      {error && <p role="alert" className="error">{error}</p>}
      <div className="actions">
        <button type="button" disabled={busy || !title.trim() || diagram.nodes.length === 0} onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            onMade(await workApi.create(projectId, SA, { kind: "architecture_diagram", title, provenance: "confirmed",
              body: { diagram_type: level, diagram }, reason: "drawn in the Architecture Studio" }));
          } catch (e) { setError(problem(e)); setBusy(false); }
        }}>Create the diagram</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
      <p className="muted small">Add at least one shape. You can link shapes to component records after creating it.</p>
    </section>
  );
}

function Versions({ item }: { item: ItemDto }) {
  const versions = item.versions ?? [];
  const [from, setFrom] = useState(0);
  const [to, setTo] = useState(0);
  const a = versions.find((v) => v.number === (from || item.version - 1)), b = versions.find((v) => v.number === (to || item.version));
  if (versions.length < 2 || !b) return <p className="muted small">Only one version so far; saving a change makes the next one.</p>;
  const before = a?.body.diagram, after = b.body.diagram;
  const changes = isC4(before) && isC4(after) ? compareDiagrams(before, after) : null;
  const option = (v: (typeof versions)[number]) => <option key={v.number} value={v.number}>v{v.number} · {v.author ?? "AI"} · {v.reason}</option>;
  return (
    <div className="stack-sm">
      <div className="actions">
        <label>From<select value={a?.number} onChange={(e) => setFrom(Number(e.target.value))}>{versions.map(option)}</select></label>
        <label>To<select value={b.number} onChange={(e) => setTo(Number(e.target.value))}>{versions.map(option)}</select></label>
      </div>
      {changes === null ? <p className="muted small">These versions are not both C4 diagrams.</p>
        : changes.length === 0 ? <p>The drawing is the same in both versions.</p>
          : <ul className="list" aria-label="Changes between the versions">{changes.map((c, i) => (
            <li key={i}><span className={`c4-change c4-change-${c.what}`}>{c.what}</span> {c.text}</li>))}</ul>}
      <div className="qw-two">
        {[a, b].map((v, i) => v && (
          <figure key={i} className="c4-version"><figcaption className="small">v{v.number}</figcaption>
            <C4Canvas key={v.id} value={v.body.diagram} diagramType={v.body.diagram_type} readOnly /></figure>
        ))}
      </div>
    </div>
  );
}

function DiagramPanel({ projectId, itemId, onChanged, onDirty }: {
  projectId: string; itemId: string; onChanged: () => void; onDirty: (dirty: boolean) => void;
}) {
  const [item, setItem] = useState<ItemDto | null>(null);
  const [draft, setDraft] = useState<C4Diagram | null>(null);
  const [components, setComponents] = useState<{ key: string; title: string }[]>([]);
  const [view, setView] = useState<"draw" | "mermaid" | "versions">("draw");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);  // a fresh canvas for what was just loaded
  const show = useCallback((i: ItemDto) => { setItem(i); setDraft(null); setReason(""); setRound((n) => n + 1); }, []);
  const load = useCallback(() => workApi.item(projectId, itemId).then(show).catch((e: unknown) => setError(problem(e))), [projectId, itemId, show]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    workApi.items(projectId, SA, { kind: "component" }).then((r) => setComponents(r.items.map((i) => ({ key: i.key, title: i.title })))).catch(() => undefined);
  }, [projectId]);
  useEffect(() => { onDirty(draft !== null); }, [draft, onDirty]);
  useEffect(() => () => onDirty(false), [onDirty]);
  if (!item) return error ? <p role="alert" className="error">{error}</p> : <Skeleton lines={5} />;

  const stored = item.body.diagram;
  const current = draft ?? (isC4(stored) ? stored : null);
  const name = `${item.key}-v${item.version}${draft ? "-unsaved" : ""}`;
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try { await work(); onChanged(); } catch (e) { setError(problem(e)); } finally { setBusy(false); }
  };
  const save = () => act(async () => {
    const saved = await workApi.edit(projectId, item.id, { expected_version: item.version, body: { ...item.body, diagram: draft },
      reason: reason.trim() || "edited in the Architecture Studio" });
    await load();
    setNotice(`Saved as version ${saved.version}.`);
  });
  const toConfirm = item.provenance === "ai_suggestion" || item.provenance === "system_draft" || item.provenance === "open_question";
  return (
    <section className="stack-sm" aria-label={`Diagram ${item.key}`}>
      <div className="row">
        <h2>{item.key} · {item.title}</h2>
        <span className="actions"><ProvenanceTag value={item.provenance} /><ItemStatus value={item.status} /></span>
      </div>
      <p className="muted small">{levelName(item.body.diagram_type)} diagram · version {item.version}{item.view === "approved" ? " (approved version)" : ""}
        {draft ? " · not saved yet" : ""}</p>
      {error && <p role="alert" className="error">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}
      {!current ? <p className="notice">This diagram was drawn as a process flow. Open it in the Architecture overview, under System Design.</p> : (
        <>
          <div className="actions" role="group" aria-label="View">
            {([["draw", "Diagram"], ["mermaid", "Mermaid"], ...(item.versions ? [["versions", "Versions"]] : [])] as [typeof view, string][]).map(([k, l]) => (
              <button key={k} type="button" className={view === k ? "" : "secondary"} aria-pressed={view === k} onClick={() => setView(k)}>{l}</button>
            ))}
            <button type="button" className="secondary" onClick={() => download(`${name}.json`,
              JSON.stringify({ key: item.key, title: item.title, version: item.version, level: item.body.diagram_type, diagram: current }, null, 2), "application/json")}>
              Download JSON</button>
            <button type="button" className="secondary" onClick={() => download(`${name}.mmd`, toMermaid(current), "text/plain")}>Download Mermaid</button>
          </div>
          {view === "draw" && <C4Canvas key={`${item.id}-${round}`} value={current} diagramType={item.body.diagram_type} components={components}
            readOnly={!item.can_edit || item.status === "archived"} onChange={setDraft} />}
          {view === "mermaid" && (
            <div className="stack-sm">
              <MermaidView text={toMermaid(current)} alt={`${item.title}, drawn by Mermaid`} />
              <details><summary className="small">Mermaid text</summary><pre className="mono small">{toMermaid(current)}</pre></details>
            </div>
          )}
          {view === "versions" && <Versions item={item} />}
          {item.can_edit && draft && (
            <div className="actions">
              <label className="grow">What changed<input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} /></label>
              <button type="button" disabled={busy || draft.nodes.length === 0} onClick={() => void save()}>Save as version {item.version + 1}</button>
              <button type="button" className="secondary" disabled={busy} onClick={() => void load()}>Discard changes</button>
            </div>
          )}
          {item.can_edit && !draft && (
            <div className="actions">
              {toConfirm && <button type="button" disabled={busy} onClick={() => void act(async () => {
                await workApi.edit(projectId, item.id, { expected_version: item.version, provenance: "confirmed", reason: "confirmed by a professional" });
                await load();
              })}>Confirm the draft</button>}
              {!toConfirm && item.status !== "approved" && item.status !== "in_review" && item.status !== "archived" && (
                <button type="button" disabled={busy} onClick={() => void act(async () => {
                  const p = await workApi.submit(projectId, SA, "", [item.id], "");
                  await load();
                  setNotice(`Package ${p.number} submitted with version ${item.version}. Decide it under Reviews.`);
                })}>Submit for review</button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Diagrams({ projectId, chosen, choose, onDirty, mayLeave }: {
  projectId: string; chosen: string | null; choose: (id: string | null) => void; onDirty: (d: boolean) => void; mayLeave: () => boolean;
}) {
  const [items, setItems] = useState<ItemDto[] | null>(null);
  const [canEdit, setCanEdit] = useState(false);
  const [view, setView] = useState("working");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    workApi.items(projectId, SA, { kind: "architecture_diagram" }).then((r) => { setItems(r.items); setCanEdit(r.can_edit); setView(r.view); })
      .catch((e: unknown) => setError(problem(e)));
  }, [projectId]);
  useEffect(load, [load]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!items) return <Skeleton lines={5} />;
  const open = chosen ?? items[0]?.id ?? null;
  return (
    <div className="stack">
      {view === "approved" && <p className="notice">You are seeing the approved diagrams. Drafts stay with the architects.</p>}
      <div className="actions">
        {items.length > 0 && !creating && (
          <label className="grow">Diagram<select value={open ?? ""} onChange={(e) => { if (mayLeave()) choose(e.target.value); }}>
            {items.map((i) => <option key={i.id} value={i.id}>{i.key} · {i.title} ({levelName(i.body.diagram_type)}, v{i.version})</option>)}
          </select></label>
        )}
        {canEdit && !creating && <button type="button" onClick={() => { if (mayLeave()) setCreating(true); }}>New diagram</button>}
      </div>
      {creating ? <NewDiagram projectId={projectId} onCancel={() => setCreating(false)}
          onMade={(i) => { setCreating(false); choose(i.id); load(); }} />
        : open ? <DiagramPanel key={open} projectId={projectId} itemId={open} onChanged={load} onDirty={onDirty} />
          : <EmptyState title="No diagrams yet.">{canEdit ? "Start with the context: who uses the system, and what it talks to."
            : "Nothing has been approved here yet."}</EmptyState>}
    </div>
  );
}

export function ArchitectureStudioPage() {
  const { projectId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const tab = (TABS.find(([k]) => k === params.get("tab"))?.[0] ?? "diagrams") as Tab;
  const [who, setWho] = useState<{ architect: boolean; allowed: boolean } | null>(null);
  const [kinds, setKinds] = useState<KindDto[]>([]);
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    api.portalScope(projectId).then((s) => setWho({
      architect: s.kind === "professional" && s.profiles.includes(SA),
      allowed: s.kind === "professional" || s.kind === "manager",
    })).catch(() => setWho({ architect: false, allowed: false }));
  }, [projectId]);
  useEffect(() => { if (who?.allowed) workApi.kinds(projectId).then((r) => setKinds(r.items)).catch(() => undefined); }, [projectId, who]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const mayLeave = useCallback(() => !dirty || window.confirm("There are changes that are not saved. Leave them?"), [dirty]);
  const go = (t: Tab, extra: Record<string, string> = {}) => setParams((p) => {
    const n = new URLSearchParams(p); n.set("tab", t); for (const [k, v] of Object.entries(extra)) n.set(k, v); return n;
  });
  const back = useMemo(() => ({ to: `/projects/${encodeURIComponent(projectId)}/work/architect`, label: "Architecture overview" }), [projectId]);
  if (!who) return <section className="page"><Skeleton lines={6} /></section>;
  if (!who.allowed) {
    return (
      <section className="page">
        <PageHeader eyebrow="Solution Architect" title="Architecture Studio" back={back} />
        <p role="alert" className="error">The Architecture Studio is for the project's professionals and its Project Manager.</p>
      </section>
    );
  }
  return (
    <div className="page qw-page">
      <PageHeader eyebrow="Solution Architect" title="Architecture Studio" back={back}
        meta={who.architect ? "Draw the architecture; every save is a new version of the record, and you approve it in a package."
          : "You can read the architecture here; the Solution Architect draws it."} />
      <div className="qw-shell">
        <nav className="qw-activity" aria-label="Studio">
          {TABS.map(([k, label]) => (
            <button key={k} type="button" className={tab === k ? "active" : ""} aria-current={tab === k ? "page" : undefined}
              onClick={() => { if (k !== tab && mayLeave()) go(k); }}>{label}</button>
          ))}
        </nav>
        <main className="qw-main">
          {tab === "diagrams" && <Diagrams projectId={projectId} chosen={params.get("diagram")} onDirty={setDirty} mayLeave={mayLeave}
            choose={(id) => go("diagrams", id ? { diagram: id } : {})} />}
          {tab === "components" && (kinds.length ? <Records projectId={projectId} department={SA} kinds={COMPONENT_KINDS} all={kinds} /> : <Skeleton />)}
          {tab === "database" && <ErdDesigner projectId={projectId} onDirty={setDirty} mayLeave={mayLeave} />}
          {tab === "reviews" && <Packages projectId={projectId} department={SA} canEdit={who.architect} />}
        </main>
      </div>
    </div>
  );
}
