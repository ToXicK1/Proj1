import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { EmptyState, PageHeader, Skeleton } from "../components/ui";
import { Wireframe } from "../design/Wireframe";
import {
  KNOWN_TYPES, type Layout, MAX_ELEMENTS, STYLE_KEYS, STYLE_LABEL, cleaned, emptyLayout, isLayout, move, problems,
} from "../design/layout";
import { ItemStatus, ProvenanceTag, Records } from "../workspace/Records";
import { Packages } from "../workspace/Screens";
import { type ItemDto, type KindDto, workApi } from "../workspace/workApi";

// The Design Studio: the UI/UX Designer's own tool (like the Architecture Studio). Screens are `screen` records; the
// wireframe is their `layout` field, drawn from what the mockup steps produced and edited here. Every save is a new
// version, approved in a package. Who may edit, and whether a layout is sound, is decided on the server.

const UX = "ui_ux_designer";
const BA = "business_analyst";
const TABS = [["screens", "Screens"], ["flows", "Flows and journeys"], ["personas", "Personas"], ["reviews", "Reviews"]] as const;
type Tab = (typeof TABS)[number][0];
const problem = (e: unknown) => (e instanceof ApiError ? [e.message, ...(e.problems ?? [])].join(" ") : "That did not work.");
const EXAMPLE: Record<string, string> = { color: "#1f2a44", backgroundColor: "#ffffff", fontWeight: "600",
  fontFamily: "Georgia", border: "1px solid #c9ced8", textAlign: "center", borderRadius: "8px" };
const text = (v: unknown) => (typeof v === "string" ? v : "");
const texts = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

function ElementEditor({ layout, at, onChange, onSelect }: {
  layout: Layout; at: number; onChange: (l: Layout) => void; onSelect: (i: number) => void;
}) {
  const e = layout.elements[at];
  const set = (patch: Partial<(typeof layout.elements)[number]>) =>
    onChange({ ...layout, elements: layout.elements.map((x, i) => (i === at ? { ...x, ...patch } : x)) });
  const known = (KNOWN_TYPES as readonly string[]).includes(e.type);
  return (
    <section className="stack-sm ds-editor" aria-label={`Element ${at + 1}`}>
      <h3>Element {at + 1}</h3>
      <label>Type<select value={known ? e.type : "other"} onChange={(ev) => set({ type: ev.target.value === "other" ? "box" : ev.target.value })}>
        {KNOWN_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}<option value="other">other (a labelled box)</option>
      </select></label>
      {!known && <label>Name of the box<input value={e.type} maxLength={40} onChange={(ev) => set({ type: ev.target.value.toLowerCase() })} /></label>}
      <label>Text{e.type === "list" ? " (one item per line)" : ""}
        <textarea rows={e.type === "list" ? 4 : 2} maxLength={500} value={e.text ?? ""} onChange={(ev) => set({ text: ev.target.value })} /></label>
      <details>
        <summary className="small">Style</summary>
        <div className="ds-styles">
          {STYLE_KEYS.map((k) => (
            <label key={k} className="small">{STYLE_LABEL[k]}
              <input value={String(e.style?.[k] ?? "")} maxLength={60} placeholder={EXAMPLE[k] ?? "16px"}
                onChange={(ev) => set({ style: { ...(e.style ?? {}), [k]: ev.target.value } })} /></label>
          ))}
        </div>
      </details>
      <div className="actions">
        <button type="button" className="secondary" disabled={at === 0} onClick={() => { onChange({ ...layout, elements: move(layout.elements, at, at - 1) }); onSelect(at - 1); }}>Move up</button>
        <button type="button" className="secondary" disabled={at === layout.elements.length - 1} onClick={() => { onChange({ ...layout, elements: move(layout.elements, at, at + 1) }); onSelect(at + 1); }}>Move down</button>
        <button type="button" className="secondary" onClick={() => { onChange({ ...layout, elements: layout.elements.filter((_, i) => i !== at) }); onSelect(-1); }}>Remove</button>
      </div>
    </section>
  );
}

function ScreenPanel({ projectId, itemId, onChanged, onDirty }: {
  projectId: string; itemId: string; onChanged: () => void; onDirty: (dirty: boolean) => void;
}) {
  const [item, setItem] = useState<ItemDto | null>(null);
  const [draft, setDraft] = useState<Layout | null>(null);
  const [selected, setSelected] = useState(-1);
  const [device, setDevice] = useState<"desktop" | "phone">("desktop");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const show = useCallback((i: ItemDto) => { setItem(i); setDraft(null); setSelected(-1); setReason(""); }, []);
  const load = useCallback(() => workApi.item(projectId, itemId).then(show).catch((e: unknown) => setError(problem(e))), [projectId, itemId, show]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { onDirty(draft !== null); }, [draft, onDirty]);
  useEffect(() => () => onDirty(false), [onDirty]);
  if (!item) return error ? <p role="alert" className="error">{error}</p> : <Skeleton lines={5} />;

  const stored = isLayout(item.body.layout) ? item.body.layout : null;
  const layout = draft ?? stored ?? emptyLayout();
  const editable = Boolean(item.can_edit) && item.status !== "archived";
  const wrong = draft ? problems(cleaned(draft)) : [];
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true); setError(null); setNotice(null);
    try { await work(); onChanged(); } catch (e) { setError(problem(e)); } finally { setBusy(false); }
  };
  const change = (l: Layout) => setDraft(l);
  const add = (type: string) => {
    const next = { ...layout, elements: [...layout.elements, { type, text: type === "divider" ? undefined : type[0].toUpperCase() + type.slice(1) }] };
    setDraft(next);
    setSelected(next.elements.length - 1);
  };
  const toConfirm = item.provenance === "ai_suggestion" || item.provenance === "system_draft" || item.provenance === "open_question";
  const states = texts(item.body.states), sections = texts(item.body.sections);
  return (
    <section className="stack-sm" aria-label={`Screen ${item.key}`}>
      <div className="row">
        <h2>{item.key} · {item.title}</h2>
        <span className="actions"><ProvenanceTag value={item.provenance} /><ItemStatus value={item.status} /></span>
      </div>
      <p>{text(item.body.purpose)}</p>
      <p className="muted small">Version {item.version}{item.view === "approved" ? " (approved version)" : ""}{draft ? " · not saved yet" : ""}
        {text(item.body.user_role) && ` · for ${text(item.body.user_role)}`}</p>
      {error && <p role="alert" className="error">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}
      <div className="actions" role="group" aria-label="Device">
        {(["desktop", "phone"] as const).map((d) => (
          <button key={d} type="button" className={device === d ? "" : "secondary"} aria-pressed={device === d} onClick={() => setDevice(d)}>
            {d === "desktop" ? "Desktop" : "Phone"}</button>))}
        {editable && <label>Alignment<select value={layout.align ?? "center"} onChange={(e) => change({ ...layout, align: e.target.value as "center" | "left" })}>
          <option value="center">Centred</option><option value="left">Left</option></select></label>}
      </div>
      {!stored && !draft && <p className="notice">The mockup steps did not describe this screen's layout. {editable ? "Add its elements on the right." : ""}</p>}
      <div className="ds-work">
        <Wireframe layout={layout} device={device} title={item.title} selected={selected} onSelect={editable ? setSelected : undefined} />
        {editable && (
          <aside className="stack-sm">
            {selected >= 0 && selected < layout.elements.length
              ? <ElementEditor layout={layout} at={selected} onChange={change} onSelect={setSelected} />
              : <p className="muted small">Select an element in the wireframe to change it.</p>}
            <label>Add an element<select value="" disabled={layout.elements.length >= MAX_ELEMENTS} onChange={(e) => { if (e.target.value) add(e.target.value); }}>
              <option value="">Choose…</option>{KNOWN_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}</select></label>
          </aside>
        )}
      </div>
      {(states.length > 0 || sections.length > 0 || text(item.body.responsive)) && (
        <div className="qw-two">
          {sections.length > 0 && <div><h3>Sections</h3><ul className="list">{sections.map((s) => <li key={s}>{s}</li>)}</ul></div>}
          {states.length > 0 && <div><h3>States</h3><ul className="list">{states.map((s) => <li key={s}>{s}</li>)}</ul></div>}
          {text(item.body.responsive) && <div><h3>Responsive</h3><p>{text(item.body.responsive)}</p></div>}
        </div>
      )}
      {wrong.length > 0 && <ul className="error" role="alert">{wrong.map((w) => <li key={w}>{w}</li>)}</ul>}
      {editable && draft && (
        <div className="actions">
          <label className="grow">What changed<input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} /></label>
          <button type="button" disabled={busy || wrong.length > 0} onClick={() => void act(async () => {
            const saved = await workApi.edit(projectId, item.id, { expected_version: item.version,
              body: { ...item.body, layout: cleaned(draft) }, reason: reason.trim() || "edited in the Design Studio" });
            await load();
            setNotice(`Saved as version ${saved.version}.`);
          })}>Save as version {item.version + 1}</button>
          <button type="button" className="secondary" disabled={busy} onClick={() => void load()}>Discard changes</button>
        </div>
      )}
      {editable && !draft && (
        <div className="actions">
          {toConfirm && <button type="button" disabled={busy} onClick={() => void act(async () => {
            await workApi.edit(projectId, item.id, { expected_version: item.version, provenance: "confirmed", reason: "confirmed by a professional" });
            await load();
          })}>Confirm the screen</button>}
          {!toConfirm && item.status !== "approved" && item.status !== "in_review" && (
            <button type="button" disabled={busy} onClick={() => void act(async () => {
              const p = await workApi.submit(projectId, UX, "", [item.id], "");
              await load();
              setNotice(`Package ${p.number} submitted with version ${item.version}. Decide it under Reviews.`);
            })}>Submit for review</button>
          )}
        </div>
      )}
    </section>
  );
}

function Screens({ projectId, chosen, choose, onDirty, mayLeave }: {
  projectId: string; chosen: string | null; choose: (id: string) => void; onDirty: (d: boolean) => void; mayLeave: () => boolean;
}) {
  const [items, setItems] = useState<ItemDto[] | null>(null);
  const [view, setView] = useState("working");
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    workApi.items(projectId, UX, { kind: "screen" }).then((r) => { setItems(r.items); setView(r.view); })
      .catch((e: unknown) => setError(problem(e)));
  }, [projectId]);
  useEffect(load, [load]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!items) return <Skeleton lines={5} />;
  if (items.length === 0) {
    return <EmptyState title="No screens yet.">Screens arrive when the mockup steps are approved, or add one in the Design overview under Wireframes.</EmptyState>;
  }
  const open = chosen ?? items[0].id;
  return (
    <div className="ds-shell">
      <nav className="ds-thumbs" aria-label="Screens">
        {view === "approved" && <p className="notice small">You are seeing the approved screens.</p>}
        {items.map((i) => (
          <button key={i.id} type="button" className={`ds-thumb${i.id === open ? " active" : ""}`} aria-current={i.id === open ? "true" : undefined}
            onClick={() => { if (i.id !== open && mayLeave()) choose(i.id); }}>
            <span className="ds-thumb-art" aria-hidden="true">
              {isLayout(i.body.layout) ? <Wireframe layout={i.body.layout} device="phone" /> : <span className="muted small">No layout</span>}
            </span>
            <span className="small"><strong>{i.key}</strong> {i.title}</span>
          </button>
        ))}
      </nav>
      <ScreenPanel key={open} projectId={projectId} itemId={open} onChanged={load} onDirty={onDirty} />
    </div>
  );
}

export function DesignStudioPage() {
  const { projectId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const tab = (TABS.find(([k]) => k === params.get("tab"))?.[0] ?? "screens") as Tab;
  const [who, setWho] = useState<{ designer: boolean; allowed: boolean } | null>(null);
  const [kinds, setKinds] = useState<KindDto[]>([]);
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    api.portalScope(projectId).then((s) => setWho({
      designer: s.kind === "professional" && s.profiles.includes(UX),
      allowed: s.kind === "professional" || s.kind === "manager",
    })).catch(() => setWho({ designer: false, allowed: false }));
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
  const back = useMemo(() => ({ to: `/projects/${encodeURIComponent(projectId)}/work/design`, label: "Design overview" }), [projectId]);
  if (!who) return <section className="page"><Skeleton lines={6} /></section>;
  if (!who.allowed) {
    return (
      <section className="page">
        <PageHeader eyebrow="UI/UX Designer" title="Design Studio" back={back} />
        <p role="alert" className="error">The Design Studio is for the project's professionals and its Project Manager.</p>
      </section>
    );
  }
  return (
    <div className="page qw-page">
      <PageHeader eyebrow="UI/UX Designer" title="Design Studio" back={back}
        meta={who.designer ? "Shape each screen's wireframe; every save is a new version of the screen, and you approve it in a package."
          : "You can look at the design here; the UI/UX Designer shapes it."} />
      <div className="qw-shell">
        <nav className="qw-activity" aria-label="Studio">
          {TABS.map(([k, label]) => (
            <button key={k} type="button" className={tab === k ? "active" : ""} aria-current={tab === k ? "page" : undefined}
              onClick={() => { if (k !== tab && mayLeave()) go(k); }}>{label}</button>
          ))}
        </nav>
        <main className="qw-main">
          {tab === "screens" && <Screens projectId={projectId} chosen={params.get("screen")} onDirty={setDirty} mayLeave={mayLeave}
            choose={(id) => go("screens", { screen: id })} />}
          {tab === "flows" && (kinds.length ? (
            <div className="stack">
              <h2>User flows from the Business Analyst</h2>
              <Records projectId={projectId} department={BA} kinds={["process_flow"]} all={kinds} />
              <h2>Journeys and prototype flows</h2>
              <Records projectId={projectId} department={UX} kinds={["user_journey", "prototype_flow"]} all={kinds} />
            </div>) : <Skeleton />)}
          {tab === "personas" && (kinds.length ? <Records projectId={projectId} department={UX} kinds={["persona"]} all={kinds} /> : <Skeleton />)}
          {tab === "reviews" && <Packages projectId={projectId} department={UX} canEdit={who.designer} />}
        </main>
      </div>
    </div>
  );
}
