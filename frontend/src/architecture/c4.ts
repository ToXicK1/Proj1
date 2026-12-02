import dagre from "@dagrejs/dagre";

// The C4 diagram as it is stored in an `architecture_diagram` record (backend/app/work/diagrams.py checks the same
// shape on every version). Everything here is plain data in, data out: text exports, layout and comparing versions.

export type C4Shape = "person" | "system" | "external_system" | "trust_boundary" | "container" | "database" | "queue" | "component";
export interface C4Node {
  id: string; type: C4Shape; label: string; x: number; y: number; w?: number; h?: number;
  description?: string; technology?: string;
  /** The component record this shape stands for, e.g. CMP-001. */
  component?: string;
  /** The trust boundary it is inside; x and y are then relative to it. */
  parent?: string;
}
export interface C4Edge { id: string; from: string; to: string; label?: string; technology?: string }
export interface C4Diagram { notation: "c4"; nodes: C4Node[]; edges: C4Edge[] }

export const SHAPE_LABEL: Record<C4Shape, string> = {
  person: "Person", system: "System", external_system: "External system", trust_boundary: "Trust boundary",
  container: "Container", database: "Database", queue: "Queue", component: "Component",
};
const CONTEXT: C4Shape[] = ["person", "system", "external_system", "trust_boundary"];
const CONTAINER: C4Shape[] = [...CONTEXT, "container", "database", "queue"];
const ALL = Object.keys(SHAPE_LABEL) as C4Shape[];

/** The C4 levels offered for a new diagram; the other diagram types keep every shape. */
export const LEVELS: [string, string][] = [["system_context", "Context"], ["container", "Container"], ["component", "Component"]];
export const levelName = (type: unknown) => LEVELS.find(([k]) => k === type)?.[1] ?? String(type ?? "").replace(/_/g, " ");
export const shapesFor = (diagramType: unknown): C4Shape[] =>
  diagramType === "system_context" ? CONTEXT : diagramType === "container" ? CONTAINER : ALL;

export const isC4 = (value: unknown): value is C4Diagram => {
  const v = value as Partial<C4Diagram> | null | undefined;
  return Boolean(v && v.notation === "c4" && Array.isArray(v.nodes) && Array.isArray(v.edges));
};
export const emptyDiagram = (): C4Diagram => ({ notation: "c4", nodes: [], edges: [] });

export const NODE_SIZE = { w: 180, h: 84 };
export const BOUNDARY_SIZE = { w: 420, h: 300 };
export const sizeOf = (n: C4Node) => {
  const d = n.type === "trust_boundary" ? BOUNDARY_SIZE : NODE_SIZE;
  return { w: n.w ?? d.w, h: n.h ?? d.h };
};

/** Parents before what is inside them: React Flow needs that order. */
export function parentsFirst(nodes: C4Node[]): C4Node[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const depth = (n: C4Node) => {
    let d = 0;
    for (let p = n.parent && byId.get(n.parent); p && d < nodes.length; p = p.parent ? byId.get(p.parent) : undefined) d += 1;
    return d;
  };
  return nodes.map((n, i) => ({ n, i, d: depth(n) })).sort((a, b) => a.d - b.d || a.i - b.i).map((x) => x.n);
}

/** Where a shape is on the canvas, whatever it is inside. */
export function absolute(nodes: C4Node[], id: string): { x: number; y: number } {
  let at = { x: 0, y: 0 };
  let n = nodes.find((m) => m.id === id);
  for (let i = 0; n && i <= nodes.length; i += 1) {
    at = { x: at.x + n.x, y: at.y + n.y };
    const parent = n.parent;
    n = parent ? nodes.find((m) => m.id === parent) : undefined;
  }
  return at;
}

/** Everything inside a boundary, at any depth. */
export function inside(nodes: C4Node[], id: string): Set<string> {
  const out = new Set<string>();
  for (let grew = true; grew;) {
    grew = false;
    for (const n of nodes) if (n.parent && !out.has(n.id) && (n.parent === id || out.has(n.parent))) { out.add(n.id); grew = true; }
  }
  return out;
}

/** Put a shape inside a boundary (or take it out), without it jumping on the canvas unless it would lie outside. */
export function moveInto(nodes: C4Node[], id: string, parent: string | undefined): C4Node[] {
  const box = parent ? nodes.find((n) => n.id === parent) : undefined;
  if (parent && (!box || box.type !== "trust_boundary" || parent === id || inside(nodes, id).has(parent))) return nodes;
  const at = absolute(nodes, id);
  const origin = parent ? absolute(nodes, parent) : { x: 0, y: 0 };
  return parentsFirst(nodes.map((n) => {
    if (n.id !== id) return n;
    let x = at.x - origin.x, y = at.y - origin.y;
    if (box) {
      const b = sizeOf(box), s = sizeOf(n);
      if (x < 0 || y < 0 || x + s.w > b.w || y + s.h > b.h) { x = 20; y = 40; }
    }
    const { parent: _old, ...rest } = n;
    return { ...rest, x: Math.round(x), y: Math.round(y), ...(parent ? { parent } : {}) };
  }));
}

/** Remove a shape or an arrow. What was inside a removed boundary stays, where it was. */
export function remove(d: C4Diagram, id: string): C4Diagram {
  const gone = d.nodes.find((n) => n.id === id);
  let nodes = d.nodes;
  if (gone) {
    for (const child of d.nodes.filter((n) => n.parent === id)) nodes = moveInto(nodes, child.id, gone.parent);
    nodes = nodes.filter((n) => n.id !== id);
  }
  return { ...d, nodes, edges: d.edges.filter((e) => e.id !== id && e.from !== id && e.to !== id) };
}

/** Top-to-bottom layout; boundaries are sized around what is inside them. */
export function autoLayout(d: C4Diagram): C4Diagram {
  const g = new dagre.graphlib.Graph({ compound: true, multigraph: true });
  g.setGraph({ rankdir: "TB", nodesep: 50, ranksep: 80, marginx: 20, marginy: 20 });
  g.setDefaultEdgeLabel(() => ({}));
  const holds = new Set(d.nodes.map((n) => n.parent).filter(Boolean));
  for (const n of d.nodes) {
    const s = sizeOf(n);
    g.setNode(n.id, holds.has(n.id) ? {} : { width: s.w, height: s.h });
  }
  for (const n of d.nodes) if (n.parent) g.setParent(n.id, n.parent);
  for (const e of d.edges) if (e.from !== e.to) g.setEdge(e.from, e.to, {}, e.id);
  dagre.layout(g);
  const pad = 30;
  const box = new Map(d.nodes.map((n) => {
    const at = g.node(n.id);
    const s = holds.has(n.id) ? { w: at.width + pad * 2, h: at.height + pad * 2 } : sizeOf(n);
    return [n.id, { x: at.x - s.w / 2, y: at.y - s.h / 2, ...s }];
  }));
  return { ...d, nodes: d.nodes.map((n) => {
    const b = box.get(n.id)!;
    const p = n.parent ? box.get(n.parent) : undefined;
    return { ...n, x: Math.round(b.x - (p?.x ?? 0)), y: Math.round(b.y - (p?.y ?? 0)),
      ...(holds.has(n.id) ? { w: Math.round(b.w), h: Math.round(b.h) } : {}) };
  }) };
}

// Mermaid: a flowchart with one class per shape. Every name is quoted and its special characters are written as
// Mermaid entity codes, so a name is always shown as text and never read as syntax, a directive or HTML.
// A leading "1." or "-" is escaped too: Mermaid would read it as a list.
const code = (c: string) => `#${c.codePointAt(0)};`;
const quote = (s: string) => `"${s.trim().replace(/[^\p{L}\p{N} .,:/()[\]'+-]/gu, (c) => (c === "\n" ? " " : code(c)))
  .replace(/^(\d*)([.+-])/, (_, digits: string, c: string) => digits + code(c))}"`;

/** In a drawing with SVG text, Mermaid leaves the codes above as "&amp;#34;". A numeric reference is always a character
 * of text to the SVG reader, never markup. */
export const decodeCodes = (svg: string) => svg.replace(/&amp;#(\d+);/g, "&#$1;");
const BRACKETS: Record<C4Shape, [string, string]> = {
  person: ["([", "])"], system: ["[", "]"], external_system: ["[", "]"], trust_boundary: ["[", "]"],
  container: ["[", "]"], database: ["[(", ")]"], queue: ["[[", "]]"], component: ["(", ")"],
};
const CLASS_DEF: Partial<Record<C4Shape, string>> = {
  person: "fill:#0b3a66,color:#ffffff,stroke:#062742", system: "fill:#14569b,color:#ffffff,stroke:#0b3a66",
  external_system: "fill:#5c6670,color:#ffffff,stroke:#3b434b", container: "fill:#2b72b9,color:#ffffff,stroke:#14569b",
  database: "fill:#2b72b9,color:#ffffff,stroke:#14569b", queue: "fill:#2b72b9,color:#ffffff,stroke:#14569b",
  component: "fill:#cfe3f7,color:#0b2239,stroke:#2b72b9",
};

export function toMermaid(d: C4Diagram): string {
  const name = new Map(d.nodes.map((n, i) => [n.id, `s${i + 1}`]));  // ids of our own: stored ids are not Mermaid names
  const lines = ["flowchart TB"];
  const draw = (parent: string | undefined, pad: string) => {
    for (const n of d.nodes.filter((m) => m.parent === parent)) {
      const id = name.get(n.id)!;
      if (n.type === "trust_boundary") {
        lines.push(`${pad}subgraph ${id}[${quote(n.label)}]`);
        draw(n.id, `${pad}  `);
        lines.push(`${pad}end`);
      } else {
        const [open, close] = BRACKETS[n.type];
        const kind = `[${SHAPE_LABEL[n.type]}${n.technology ? `: ${n.technology}` : ""}]`;
        lines.push(`${pad}${id}${open}${quote(`${n.label} ${kind}`)}${close}:::${n.type}`);
      }
    }
  };
  draw(undefined, "  ");
  for (const e of d.edges) {
    const text = [e.label, e.technology && `[${e.technology}]`].filter(Boolean).join(" ");
    lines.push(`  ${name.get(e.from)} -->${text ? `|${quote(text)}|` : ""} ${name.get(e.to)}`);
  }
  for (const t of new Set(d.nodes.map((n) => n.type))) if (CLASS_DEF[t]) lines.push(`  classDef ${t} ${CLASS_DEF[t]}`);
  return `${lines.join("\n")}\n`;
}

export interface DiagramChange { what: "added" | "removed" | "changed" | "moved"; text: string }

/** What a person would want to read about two versions: shapes and arrows added, removed, changed or only moved. */
export function compareDiagrams(before: C4Diagram, after: C4Diagram): DiagramChange[] {
  const out: DiagramChange[] = [];
  const names = (d: C4Diagram) => new Map(d.nodes.map((n) => [n.id, n.label]));
  const was = names(before), now = names(after);
  const shape = (n: C4Node) => `${SHAPE_LABEL[n.type]} "${n.label}"`;
  const arrow = (e: C4Edge, m: Map<string, string>) =>
    `Arrow ${m.get(e.from) ?? "?"} → ${m.get(e.to) ?? "?"}${e.label ? ` (${e.label})` : ""}`;
  const fields = (a: object, b: object, keys: [string, string][], show: (k: string, v: unknown, m: Map<string, string>) => string) =>
    keys.filter(([k]) => ((a as Record<string, unknown>)[k] || "") !== ((b as Record<string, unknown>)[k] || ""))
      .map(([k, label]) => `${label}: ${show(k, (a as Record<string, unknown>)[k], was)} → ${show(k, (b as Record<string, unknown>)[k], now)}`);
  const plain = (k: string, v: unknown, m: Map<string, string>) =>
    (k === "parent" || k === "from" || k === "to" ? m.get(v as string) : k === "type" ? SHAPE_LABEL[v as C4Shape] : (v as string)) || "none";

  for (const n of after.nodes) {
    const old = before.nodes.find((m) => m.id === n.id);
    if (!old) { out.push({ what: "added", text: shape(n) }); continue; }
    const diffs = fields(old, n, [["label", "name"], ["type", "shape"], ["description", "description"], ["technology", "technology"],
      ["component", "component record"], ["parent", "boundary"]], plain);
    if (diffs.length) out.push({ what: "changed", text: `${shape(n)}: ${diffs.join("; ")}` });
    else if (old.x !== n.x || old.y !== n.y || old.w !== n.w || old.h !== n.h) out.push({ what: "moved", text: shape(n) });
  }
  for (const n of before.nodes) if (!after.nodes.some((m) => m.id === n.id)) out.push({ what: "removed", text: shape(n) });
  for (const e of after.edges) {
    const old = before.edges.find((m) => m.id === e.id);
    if (!old) { out.push({ what: "added", text: arrow(e, now) }); continue; }
    const diffs = fields(old, e, [["label", "label"], ["technology", "technology"], ["from", "from"], ["to", "to"]], plain);
    if (diffs.length) out.push({ what: "changed", text: `${arrow(e, now)}: ${diffs.join("; ")}` });
  }
  for (const e of before.edges) if (!after.edges.some((m) => m.id === e.id)) out.push({ what: "removed", text: arrow(e, was) });
  return out;
}
