import {
  Background, Controls, Handle, MarkerType, Position, ReactFlow, applyNodeChanges,
  type Connection, type Edge, type Node, type NodeChange, type NodeProps, type ReactFlowInstance,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../api";
import { EmptyState, Skeleton } from "../components/ui";
import { ItemStatus, ProvenanceTag } from "../workspace/Records";
import { type DdlDto, type ItemDto, workApi } from "../workspace/workApi";
import { AttributeTable } from "./AttributeTable";
import { type Entity, ENTITY_WIDTH, asAttributes, asEntity, erdLayout, relations, withReference } from "./erd";

/** The database designer: the project's data entities as an entity-relationship diagram. A box is a `data_entity`
 * record, an arrow is an attribute's reference; saving makes a new version of that record. Where the boxes stand is only
 * this browser's arrangement, so moving one never changes an approved record. The server writes the SQL. */

const SA = "solution_architect";
const problem = (e: unknown) => (e instanceof ApiError ? [e.message, ...(e.problems ?? [])].join(" ") : "That did not work.");

type Places = Record<string, { x: number; y: number }>;
const placesKey = (projectId: string) => `erd-places:${projectId}`;
function readPlaces(projectId: string): Places {
  try { return (JSON.parse(localStorage.getItem(placesKey(projectId)) ?? "{}") ?? {}) as Places; } catch { return {}; }
}
function keepPlaces(projectId: string, places: Places): Places {
  try { localStorage.setItem(placesKey(projectId), JSON.stringify(places)); } catch { /* an arrangement, nothing more */ }
  return places;
}

function EntityNode({ data, selected }: NodeProps<Node<{ entity: Entity; unsaved: boolean }>>) {
  const e = data.entity;
  return (
    <div className={`erd-entity${selected ? " selected" : ""}`} style={{ width: ENTITY_WIDTH }}>
      <strong>{e.title}{data.unsaved ? " (not saved)" : ""}<span>{e.key}</span></strong>
      {e.attributes.map((a, i) => (
        <div key={i} className="erd-row">
          <Handle type="target" position={Position.Left} id={a.name} />
          <span className="erd-key">{a.key && a.key !== "none" ? a.key.toUpperCase() : ""}</span>
          <span className="erd-name">{a.name}{a.nullable ? "?" : ""}</span><span className="erd-type">{a.type}</span>
          <Handle type="source" position={Position.Right} id={a.name} />
        </div>
      ))}
    </div>
  );
}
const nodeTypes = { entity: EntityNode };

/** The entity open in the panel; `id` is "new" until it is created. */
interface Draft { id: string; title: string; body: Record<string, unknown> }

function EntityPanel({ item, draft, entities, canEdit, busy, setDraft, save, close, confirm }: {
  item: ItemDto | null; draft: Draft; entities: Entity[]; canEdit: boolean; busy: boolean; setDraft: (d: Draft) => void;
  save: (reason: string) => void; close: () => void; confirm: () => void;
}) {
  const [reason, setReason] = useState("");
  const set = (k: string, v: unknown) => {
    const body = { ...draft.body, [k]: v };
    if (v === "" || (Array.isArray(v) && v.length === 0)) delete body[k];
    setDraft({ ...draft, body });
  };
  const text = (k: string) => String(draft.body[k] ?? "");
  const indexes = Array.isArray(draft.body.indexes) ? (draft.body.indexes as string[]) : [];
  return (
    <section className="qw-panel stack-sm" aria-label={item ? `Entity ${item.key}` : "New entity"}>
      <div className="row">
        <h2>{item ? `${item.key} · ${item.title}` : "New entity"}</h2>
        {item && <span className="actions"><ProvenanceTag value={item.provenance} /><ItemStatus value={item.status} /><span className="muted small">v{item.version}</span></span>}
      </div>
      {!canEdit ? (
        <>
          <p>{text("description")}</p>
          <AttributeTable value={draft.body.attributes} />
          {indexes.length > 0 && <p className="small">Indexes: {indexes.join("; ")}</p>}
          <span className="actions"><button type="button" className="secondary" onClick={close}>Close</button></span>
        </>
      ) : (
        <>
          <div className="actions">
            <label>Entity name<input value={draft.title} maxLength={300} onChange={(e) => setDraft({ ...draft, title: e.target.value })} /></label>
            <label className="grow">What it holds (required)<input value={text("description")} onChange={(e) => set("description", e.target.value)} /></label>
          </div>
          <AttributeTable value={draft.body.attributes} entities={entities} onChange={(a) => set("attributes", a)} />
          <div className="actions">
            <label className="grow">Indexes (one per line, for example: unique email, clinic)
              <textarea rows={2} value={indexes.join("\n")} onChange={(e) => set("indexes", e.target.value === "" ? [] : e.target.value.split("\n"))} /></label>
            <label className="grow">Why it is modelled like this
              <textarea rows={2} value={text("rationale")} onChange={(e) => set("rationale", e.target.value)} /></label>
          </div>
          <div className="actions">
            {item && <label className="grow">What changed<input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} /></label>}
            <button type="button" disabled={busy || !draft.title.trim()} onClick={() => save(reason)}>{item ? `Save as version ${item.version + 1}` : "Create the entity"}</button>
            <button type="button" className="secondary" disabled={busy} onClick={close}>Close without saving</button>
            {item && (item.provenance === "ai_suggestion" || item.provenance === "open_question") && (
              <button type="button" className="secondary" disabled={busy} onClick={confirm}>Confirm the saved version</button>)}
          </div>
        </>
      )}
    </section>
  );
}

function SqlPanel({ ddl, onClose }: { ddl: DdlDto; onClose: () => void }) {
  return (
    <section className="qw-panel stack-sm" aria-label="PostgreSQL schema">
      <div className="row">
        <h2>PostgreSQL schema</h2>
        <span className="actions">
          {ddl.sql && <button type="button" onClick={() => {
            const link = document.createElement("a");
            link.href = URL.createObjectURL(new Blob([ddl.sql ?? ""], { type: "application/sql" }));
            link.download = "schema.sql";
            link.click();
            URL.revokeObjectURL(link.href);
          }}>Download schema.sql</button>}
          <button type="button" className="secondary" onClick={onClose}>Close</button>
        </span>
      </div>
      <p className="muted small">From the {ddl.view === "approved" ? "approved" : "saved"} versions of {ddl.entities} entities.</p>
      {ddl.problems.length > 0 && (
        <div role="alert"><p className="error">The schema cannot be written yet:</p><ul>{ddl.problems.map((p, i) => <li key={i}>{p}</li>)}</ul></div>)}
      {ddl.notes.length > 0 && <ul className="small" aria-label="Notes">{ddl.notes.map((p, i) => <li key={i}>{p}</li>)}</ul>}
      {ddl.sql && <pre className="mono small erd-sql">{ddl.sql}</pre>}
    </section>
  );
}

export function ErdDesigner({ projectId, onDirty, mayLeave }: { projectId: string; onDirty: (d: boolean) => void; mayLeave: () => boolean }) {
  const [items, setItems] = useState<ItemDto[] | null>(null);
  const [canEdit, setCanEdit] = useState(false);
  const [view, setView] = useState("working");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [dirty, setDirty] = useState(false);
  const [ddl, setDdl] = useState<DdlDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [places, setPlaces] = useState<Places>(() => readPlaces(projectId));
  const [nodes, setNodes] = useState<Node[]>([]);
  const flow = useRef<ReactFlowInstance | null>(null);
  const load = useCallback(() => workApi.items(projectId, SA, { kind: "data_entity" })
    .then((r) => { setItems(r.items); setCanEdit(r.can_edit); setView(r.view); }).catch((e: unknown) => setError(problem(e))), [projectId]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { onDirty(dirty); }, [dirty, onDirty]);
  useEffect(() => () => onDirty(false), [onDirty]);

  // The boxes: the saved records, with the open draft in place of its record.
  const entities = useMemo(() => {
    const all = (items ?? []).map(asEntity).map((e) =>
      (draft?.id === e.id ? { ...e, title: draft.title, attributes: asAttributes(draft.body.attributes) } : e));
    return draft?.id === "new" ? [...all, { id: "new", key: "", title: draft.title || "New entity", attributes: asAttributes(draft.body.attributes) }] : all;
  }, [items, draft]);
  const auto = useMemo(() => erdLayout(entities), [entities]);
  const openId = draft?.id;
  useEffect(() => {
    setNodes((old) => entities.map((e) => {
      const was = old.find((o) => o.id === e.id);
      return { id: e.id, type: "entity", position: places[e.id] ?? was?.position ?? auto.get(e.id) ?? { x: 0, y: 0 }, selected: openId === e.id,
        data: { entity: e, unsaved: dirty && openId === e.id }, ariaLabel: `Entity ${e.title}`, measured: was?.measured };
    }));
  }, [entities, places, dirty, openId, auto]);
  const links = useMemo(() => relations(entities), [entities]);
  const edges: Edge[] = useMemo(() => {
    const name = (id: string) => entities.find((e) => e.id === id)?.title;
    return links.map((r) => ({ id: r.id, source: r.from, sourceHandle: r.attribute, target: r.to, targetHandle: r.target, label: r.label,
      markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18, color: "#4a5560" },
      ariaLabel: `${name(r.from)}.${r.attribute} references ${name(r.to)}.${r.target}, ${r.label}` }));
  }, [entities, links]);

  if (!items) return error ? <p role="alert" className="error">{error}</p> : <Skeleton lines={5} />;
  const item = items.find((i) => i.id === openId) ?? null;
  const free = () => !dirty || mayLeave();
  const open = (d: Draft, changed = false) => { setDraft(d); setDirty(changed); setDdl(null); setError(null); setNotice(null); };
  const close = () => { setDraft(null); setDirty(false); };
  const asDraft = (i: ItemDto): Draft => ({ id: i.id, title: i.title, body: i.body });
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try { await work(); await load(); } catch (e) { setError(problem(e)); } finally { setBusy(false); }
  };
  const save = (reason: string) => act(async () => {
    if (!draft) return;
    const saved = item
      ? await workApi.edit(projectId, item.id, { expected_version: item.version, title: draft.title, body: draft.body, reason: reason.trim() || "edited in the database designer" })
      : await workApi.create(projectId, SA, { kind: "data_entity", title: draft.title, body: draft.body, provenance: "confirmed", reason: "drawn in the database designer" });
    setPlaces((p) => { const { new: at, ...rest } = p; return at ? keepPlaces(projectId, { ...rest, [saved.id]: at }) : p; });
    close();
    setNotice(`${saved.key} saved as version ${saved.version}.`);
  });
  const onNodesChange = (changes: NodeChange[]) => {
    setNodes((ns) => applyNodeChanges(changes.filter((c) => c.type !== "select"), ns));
    const moved: Places = {};
    for (const c of changes) if (c.type === "position" && c.dragging === false && c.position) moved[c.id] = { x: Math.round(c.position.x), y: Math.round(c.position.y) };
    if (Object.keys(moved).length) setPlaces((p) => keepPlaces(projectId, { ...p, ...moved }));
  };
  const onConnect = (c: Connection) => {
    const to = entities.find((e) => e.id === c.target);
    const target = to?.attributes.find((a) => a.name === c.targetHandle);
    const from = items.find((i) => i.id === c.source);
    if (!to || !target || !c.sourceHandle) return;
    if (to.id === "new") { setError("Create the new entity first, then refer to it."); return; }
    const base = draft?.id === c.source ? draft : from && free() ? asDraft(from) : null;
    if (base) open({ ...base, body: { ...base.body, attributes: withReference(asAttributes(base.body.attributes), c.sourceHandle, to, target) } }, true);
  };
  const ready = items.filter((i) => (i.status === "draft" || i.status === "changes_requested") && (i.provenance === "confirmed" || i.provenance === "assumption"));
  return (
    <div className="stack">
      {view === "approved" && <p className="notice">You are seeing the approved data model. Drafts stay with the architects.</p>}
      {error && <p role="alert" className="error">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}
      <div className="actions">
        {canEdit && <button type="button" onClick={() => {
          if (free()) open({ id: "new", title: "", body: { attributes: [{ name: "id", type: "uuid", key: "pk" }] } }, true);
        }}>New entity</button>}
        <button type="button" className="secondary" disabled={items.length === 0 || busy}
          onClick={() => void act(async () => setDdl(await workApi.ddl(projectId)))}>PostgreSQL schema</button>
        <button type="button" className="secondary" disabled={entities.length === 0} onClick={() => {
          setPlaces(keepPlaces(projectId, Object.fromEntries(auto)));
          window.setTimeout(() => void flow.current?.fitView(), 50);
        }}>Arrange</button>
        {canEdit && ready.length > 0 && !dirty && <button type="button" className="secondary" disabled={busy} onClick={() => void act(async () => {
          const p = await workApi.submit(projectId, SA, "Data model", ready.map((i) => i.id), "");
          setNotice(`Package ${p.number} submitted with ${p.items.length} entities. Decide it under Reviews.`);
        })}>Submit {ready.length} for review</button>}
      </div>
      {entities.length === 0 ? (
        <EmptyState title="No data entities yet.">{canEdit ? "Create the first one: what it holds, and its attributes." : "Nothing has been approved here yet."}</EmptyState>
      ) : (
        <>
          <div className="c4-canvas" role="group" aria-label={`Data model with ${entities.length} entities and ${links.length} relationships`}>
            <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView minZoom={0.2} deleteKeyCode={null} nodesConnectable={canEdit}
              onInit={(i) => { flow.current = i; }} onNodesChange={onNodesChange} onConnect={onConnect}
              onNodeClick={(_, n) => {
                const i = items.find((x) => x.id === n.id);
                if (i && openId !== i.id && free()) open(asDraft(i));
              }}>
              <Background />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>
          <p className="muted small">{canEdit ? "Select an entity to edit it. Drag from the right of an attribute to the left of another entity's key to make it a foreign key. " : "Select an entity to read it. "}
            Where the boxes stand is remembered in this browser only.</p>
          <details className="small"><summary>Read the data model as text</summary><ul>{entities.map((e) => {
            const i = items.find((x) => x.id === e.id);
            return (
              <li key={e.id}>{i ? <button type="button" className="link" onClick={() => { if (free()) open(asDraft(i)); }}>{e.key} {e.title}</button> : e.title}
                : {e.attributes.map((a) => a.name).join(", ")}
                {links.filter((r) => r.from === e.id).map((r) => `; ${r.attribute} references ${entities.find((x) => x.id === r.to)?.title}.${r.target} (${r.label})`).join("")}</li>
            );
          })}</ul></details>
        </>
      )}
      {draft && <EntityPanel key={draft.id} item={item} draft={draft} entities={entities.filter((e) => e.id !== "new")} canEdit={canEdit} busy={busy}
        setDraft={(d) => { setDraft(d); setDirty(true); setDdl(null); }} save={(r) => void save(r)} close={close}
        confirm={() => void act(async () => {
          if (!item) return;
          await workApi.edit(projectId, item.id, { expected_version: item.version, provenance: "confirmed", reason: "confirmed by a professional" });
          close();
        })} />}
      {ddl && <SqlPanel ddl={ddl} onClose={() => setDdl(null)} />}
    </div>
  );
}
