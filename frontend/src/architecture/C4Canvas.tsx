import {
  Background, Controls, Handle, MarkerType, NodeResizer, Position, ReactFlow, applyNodeChanges,
  type Edge, type Node, type NodeChange, type NodeProps, type ReactFlowInstance,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  type C4Diagram, type C4Edge, type C4Node, type C4Shape, NODE_SIZE, SHAPE_LABEL, autoLayout, emptyDiagram, inside, isC4,
  moveInto, parentsFirst, remove, shapesFor, sizeOf,
} from "./c4";

/** The C4 canvas: typed shapes, labelled arrows and trust boundaries, with a panel for the selected shape or arrow.
 * The structure is what is saved (as a new version of the record), never a picture; the server checks it again. */

export interface ComponentRef { key: string; title: string }

function ShapeNode({ data, selected }: NodeProps<Node<{ c4: C4Node }>>) {
  const n = data.c4;
  return (
    <div className={`c4-node c4-${n.type}${selected ? " selected" : ""}`}>
      <Handle type="target" position={Position.Top} />
      <strong>{n.label}</strong>
      <span className="c4-kind">{SHAPE_LABEL[n.type]}{n.technology ? `: ${n.technology}` : ""}{n.component ? ` · ${n.component}` : ""}</span>
      {n.description && <span className="c4-text">{n.description}</span>}
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}

function BoundaryNode({ data, selected }: NodeProps<Node<{ c4: C4Node; editable: boolean }>>) {
  return (
    <div className={`c4-boundary${selected ? " selected" : ""}`}>
      {data.editable && <NodeResizer isVisible={Boolean(selected)} minWidth={160} minHeight={120} />}
      <span>{data.c4.label}</span>
    </div>
  );
}

const nodeTypes = { shape: ShapeNode, boundary: BoundaryNode };

const toNode = (n: C4Node, editable: boolean, selected: boolean): Node => {
  const s = sizeOf(n);
  const boundary = n.type === "trust_boundary";
  return { id: n.id, type: boundary ? "boundary" : "shape", position: { x: n.x, y: n.y }, data: { c4: n, editable }, parentId: n.parent,
    selected, connectable: !boundary, zIndex: boundary ? 0 : 1, ariaLabel: `${SHAPE_LABEL[n.type]} ${n.label}`,
    style: boundary ? { width: s.w, height: s.h } : { width: NODE_SIZE.w, minHeight: NODE_SIZE.h } };
};

export function C4Canvas({ value, diagramType, components = [], onChange, readOnly = false }: {
  value: unknown; diagramType?: unknown; components?: ComponentRef[]; onChange?: (d: C4Diagram) => void; readOnly?: boolean;
}) {
  const [diagram, setDiagram] = useState<C4Diagram>(() => (isC4(value) ? { ...value, nodes: parentsFirst(value.nodes) } : emptyDiagram()));
  const [selected, setSelected] = useState<string | null>(null);
  const [nodes, setNodes] = useState<Node[]>(() => diagram.nodes.map((n) => toNode(n, !readOnly, false)));
  const shapes = shapesFor(diagramType);
  const [shape, setShape] = useState<C4Shape>("person");
  const [name, setName] = useState("");
  const counter = useRef(0);
  const flow = useRef<ReactFlowInstance | null>(null);
  const newId = (p: string) => `${p}${Date.now().toString(36)}${(counter.current += 1)}`;
  useEffect(() => { if (!shapes.includes(shape)) setShape(shapes[0]); }, [shapes, shape]);

  const apply = (next: C4Diagram, select: string | null = selected) => {
    setDiagram(next);
    setSelected(select);
    setNodes((old) => next.nodes.map((n) => {  // keep what React Flow measured, so nothing flickers
      const made = toNode(n, !readOnly, n.id === select);
      const was = old.find((o) => o.id === n.id);
      return was?.measured && n.type !== "trust_boundary" ? { ...made, measured: was.measured } : made;
    }));
    onChange?.(next);
  };
  const nameOf = (id: string) => diagram.nodes.find((n) => n.id === id)?.label ?? "?";
  const edges: Edge[] = useMemo(() => diagram.edges.map((e) => ({
    id: e.id, source: e.from, target: e.to, selected: e.id === selected, zIndex: 2, markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18, color: "#4a5560" },
    ariaLabel: `Arrow from ${nameOf(e.from)} to ${nameOf(e.to)}${e.label ? `: ${e.label}` : ""}`,
    label: [e.label, e.technology && `[${e.technology}]`].filter(Boolean).join(" ") || undefined,
  })), [diagram, selected]);  // eslint-disable-line react-hooks/exhaustive-deps

  const node = diagram.nodes.find((n) => n.id === selected);
  const edge = diagram.edges.find((e) => e.id === selected);
  const setNode = (patch: Partial<C4Node>) => node && apply({ ...diagram, nodes: diagram.nodes.map((n) => {
    if (n.id !== node.id) return n;
    const next = { ...n, ...patch };
    for (const k of ["description", "technology", "component"] as const) if (!next[k]) delete next[k];
    return next;
  }) });
  const setEdge = (patch: Partial<C4Edge>) => edge && apply({ ...diagram, edges: diagram.edges.map((e) => (e.id === edge.id ? { ...e, ...patch } : e)) });

  const onNodesChange = (changes: NodeChange[]) => {
    const next = applyNodeChanges(changes, nodes);
    setNodes(next);
    const moved = new Set(changes.filter((c) => (c.type === "position" && c.dragging === false && c.position)
      || (c.type === "dimensions" && c.resizing === false)).map((c) => (c as { id: string }).id));
    if (readOnly || moved.size === 0) return;
    let changed = false;
    const updated = diagram.nodes.map((n) => {
      const at = next.find((m) => m.id === n.id);
      if (!at || !moved.has(n.id)) return n;
      const w = n.type === "trust_boundary" ? Math.round(at.width ?? at.measured?.width ?? sizeOf(n).w) : undefined;
      const h = n.type === "trust_boundary" ? Math.round(at.height ?? at.measured?.height ?? sizeOf(n).h) : undefined;
      const moveTo = { ...n, x: Math.round(at.position.x), y: Math.round(at.position.y), ...(w && h ? { w, h } : {}) };
      if (moveTo.x !== n.x || moveTo.y !== n.y || w !== n.w || h !== n.h) changed = true;
      return moveTo;
    });
    if (changed) { const d = { ...diagram, nodes: updated }; setDiagram(d); onChange?.(d); }
  };

  const add = () => {
    const id = newId("n");
    const step = diagram.nodes.length % 8;
    const made: C4Node = { id, type: shape, label: name.trim(), x: 40 + step * 40, y: 40 + step * 60 };
    setName("");
    apply({ ...diagram, nodes: parentsFirst([...diagram.nodes, made]) }, id);
  };
  const boundaries = node ? diagram.nodes.filter((n) => n.type === "trust_boundary" && n.id !== node.id && !inside(diagram.nodes, node.id).has(n.id)) : [];
  const joinable = diagram.nodes.filter((n) => n.type !== "trust_boundary" && n.id !== selected);
  const connect = (from: string, to: string) => {
    if (from === to || diagram.edges.some((e) => e.from === from && e.to === to)) return;
    const id = newId("e");
    apply({ ...diagram, edges: [...diagram.edges, { id, from, to, label: "" }] }, id);
  };
  const misfits = diagram.nodes.filter((n) => !shapes.includes(n.type));

  return (
    <div className="stack-sm">
      {!readOnly && (
        <div className="actions" role="group" aria-label="Diagram tools">
          <label>Shape<select value={shape} onChange={(e) => setShape(e.target.value as C4Shape)}>
            {shapes.map((k) => <option key={k} value={k}>{SHAPE_LABEL[k]}</option>)}</select></label>
          <label className="grow">Name<input value={name} maxLength={200} onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (name.trim()) add(); } }} /></label>
          <button type="button" disabled={!name.trim()} onClick={add}>Add {SHAPE_LABEL[shape].toLowerCase()}</button>
          <button type="button" className="secondary" disabled={diagram.nodes.length < 2} onClick={() => {
            apply(autoLayout(diagram));
            window.setTimeout(() => void flow.current?.fitView(), 50);  // once the moved shapes are drawn
          }}>Arrange</button>
        </div>
      )}
      {misfits.length > 0 && <p className="notice small">Not for this level, so the diagram cannot be saved like this: {misfits.map((n) => n.label).join(", ")}.</p>}
      <div className={readOnly ? undefined : "c4-edit"}>
        <div className="c4-canvas" role="group" aria-label={`C4 diagram with ${diagram.nodes.length} shapes and ${diagram.edges.length} arrows`}>
          <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView minZoom={0.2} deleteKeyCode={null}
            nodesDraggable={!readOnly} nodesConnectable={!readOnly} elementsSelectable={!readOnly}
            onInit={(i) => { flow.current = i; }}
            onNodesChange={onNodesChange}
            onConnect={(c) => connect(c.source, c.target)}
            onNodeClick={(_, n) => !readOnly && setSelected(n.id)}
            onEdgeClick={(_, e) => !readOnly && setSelected(e.id)}
            onPaneClick={() => setSelected(null)}>
            <Background />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        {!readOnly && (
          <aside className="c4-panel stack-sm" aria-label="Selected shape or arrow">
            {node && (
              <>
                <h3>{SHAPE_LABEL[node.type]}</h3>
                <label>Name<input value={node.label} maxLength={200} onChange={(e) => setNode({ label: e.target.value })} /></label>
                {node.type !== "trust_boundary" && (
                  <>
                    <label>Shape<select value={node.type} onChange={(e) => setNode({ type: e.target.value as C4Shape })}>
                      {[...new Set([node.type, ...shapes])].filter((k) => k !== "trust_boundary").map((k) => <option key={k} value={k}>{SHAPE_LABEL[k]}</option>)}
                    </select></label>
                    <label>Technology<input value={node.technology ?? ""} maxLength={200} onChange={(e) => setNode({ technology: e.target.value })} /></label>
                    <label>Component record<select value={node.component ?? ""} onChange={(e) => setNode({ component: e.target.value })}>
                      <option value="">Not linked</option>
                      {node.component && !components.some((c) => c.key === node.component) && <option value={node.component}>{node.component}</option>}
                      {components.map((c) => <option key={c.key} value={c.key}>{c.key} {c.title}</option>)}
                    </select></label>
                  </>
                )}
                <label>Description<textarea rows={3} maxLength={2000} value={node.description ?? ""} onChange={(e) => setNode({ description: e.target.value })} /></label>
                <label>Inside boundary<select value={node.parent ?? ""} onChange={(e) =>
                  apply({ ...diagram, nodes: moveInto(diagram.nodes, node.id, e.target.value || undefined) })}>
                  <option value="">None</option>
                  {boundaries.map((b) => <option key={b.id} value={b.id}>{b.label}</option>)}
                </select></label>
                {node.type !== "trust_boundary" && joinable.length > 0 && (
                  <label>Draw an arrow to<select value="" onChange={(e) => e.target.value && connect(node.id, e.target.value)}>
                    <option value="">Choose a shape</option>
                    {joinable.map((n) => <option key={n.id} value={n.id}>{n.label}</option>)}
                  </select></label>
                )}
              </>
            )}
            {edge && (
              <>
                <h3>{nameOf(edge.from)} → {nameOf(edge.to)}</h3>
                <label>What it does<input value={edge.label ?? ""} maxLength={200} placeholder="for example: books appointments"
                  onChange={(e) => setEdge({ label: e.target.value })} /></label>
                <label>Technology<input value={edge.technology ?? ""} maxLength={200} placeholder="for example: HTTPS"
                  onChange={(e) => setEdge({ technology: e.target.value })} /></label>
                <button type="button" className="secondary" onClick={() => setEdge({ from: edge.to, to: edge.from })}>Reverse the arrow</button>
              </>
            )}
            {(node || edge) && <button type="button" className="secondary" onClick={() => apply(remove(diagram, (node ?? edge)!.id), null)}>Remove</button>}
            {!node && !edge && <p className="muted small">Select a shape or an arrow to change it. Drag from the bottom of one shape to the top of another to join them.</p>}
          </aside>
        )}
      </div>
      <details className="small"><summary>Read the diagram as text</summary>
        <ul>{diagram.nodes.map((n) => (
          <li key={n.id}>
            {readOnly ? `${SHAPE_LABEL[n.type]}: ${n.label}`
              : <button type="button" className="link" onClick={() => apply(diagram, n.id)}>{SHAPE_LABEL[n.type]}: {n.label}</button>}
            {n.technology ? ` [${n.technology}]` : ""}{n.component ? ` (${n.component})` : ""}{n.parent ? `, inside ${nameOf(n.parent)}` : ""}
            {diagram.edges.filter((e) => e.from === n.id).map((e) => ` → ${nameOf(e.to)}${e.label ? ` (${e.label})` : ""}`).join("")}
          </li>
        ))}</ul>
      </details>
    </div>
  );
}

