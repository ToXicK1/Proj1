import dagre from "@dagrejs/dagre";
import type { ItemDto } from "../workspace/workApi";

// The data model as the designer shows it: one `data_entity` record per box. References are written ENT-001.id or
// Patient.id; backend/app/work/data_model.py reads them the same way and decides what becomes SQL.

export interface Attribute {
  name: string; type: string; key?: "pk" | "fk" | "none"; nullable?: boolean; unique?: boolean; references?: string; description?: string;
}
export interface Entity { id: string; key: string; title: string; attributes: Attribute[] }
export interface Relation { id: string; from: string; attribute: string; to: string; target: string; label: string }

export const TYPES = ["uuid", "text", "varchar(255)", "integer", "bigint", "decimal(12,2)", "boolean", "date", "time", "timestamp", "json"];

/** Stored drafts may predate the checks: keep what can be shown. */
export const asAttributes = (value: unknown): Attribute[] =>
  (Array.isArray(value) ? value : []).filter((a): a is Attribute => Boolean(a) && typeof (a as Attribute).name === "string");
export const asEntity = (i: ItemDto): Entity => ({ id: i.id, key: i.key, title: i.title, attributes: asAttributes(i.body.attributes) });

/** The same reduction as the server's: "Appointment Slot" and "appointmentSlot" are one name. */
export const identifier = (s: string) =>
  s.replace(/([a-z0-9])([A-Z])/g, "$1_$2").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");

const primaryOf = (e: Entity) => e.attributes.filter((a) => a.key === "pk");
/** What a foreign key may point at: the only primary key, or a unique attribute. */
export const referable = (e: Entity) => e.attributes.filter((a) => a.unique || (a.key === "pk" && primaryOf(e).length === 1));

/** Where a reference points, or null when it names nothing in this model. */
export function resolve(reference: string | undefined, entities: Entity[]): { entity: Entity; attribute: Attribute } | null {
  const ref = (reference ?? "").trim();
  if (!ref) return null;
  const dot = ref.indexOf(".");
  const head = (dot < 0 ? ref : ref.slice(0, dot)).trim(), tail = dot < 0 ? "" : ref.slice(dot + 1);
  const byKey = entities.filter((e) => e.key === head.toUpperCase());
  const found = byKey.length ? byKey : entities.filter((e) => identifier(e.title) !== "" && identifier(e.title) === identifier(head));
  if (found.length !== 1) return null;
  const primary = primaryOf(found[0]);
  const attribute = tail ? found[0].attributes.find((a) => identifier(a.name) === identifier(tail)) : primary.length === 1 ? primary[0] : undefined;
  return attribute ? { entity: found[0], attribute } : null;
}

export function relations(entities: Entity[]): Relation[] {
  return entities.flatMap((e) => e.attributes.flatMap((a, i) => {
    const to = resolve(a.references, entities);
    if (!to) return [];
    return [{ id: `${e.id}:${i}`, from: e.id, attribute: a.name, to: to.entity.id, target: to.attribute.name,
      label: `${referable(e).includes(a) ? "0..1" : "many"} to ${a.nullable && a.key !== "pk" ? "0..1" : "1"}` }];
  }));
}

export const ENTITY_WIDTH = 250;
export const entityHeight = (e: Entity) => 34 + e.attributes.length * 26;

/** Left to right: an entity stands to the left of what it references. */
export function erdLayout(entities: Entity[]): Map<string, { x: number; y: number }> {
  const g = new dagre.graphlib.Graph({ multigraph: true });
  g.setGraph({ rankdir: "LR", nodesep: 40, ranksep: 110, marginx: 20, marginy: 20 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const e of entities) g.setNode(e.id, { width: ENTITY_WIDTH, height: entityHeight(e) });
  for (const r of relations(entities)) if (r.from !== r.to) g.setEdge(r.from, r.to, {}, r.id);
  dagre.layout(g);
  return new Map(entities.map((e) => {
    const n = g.node(e.id);
    return [e.id, { x: Math.round(n.x - ENTITY_WIDTH / 2), y: Math.round(n.y - entityHeight(e) / 2) }];
  }));
}

/** Make `attribute` of an entity a foreign key to another entity's attribute, taking that attribute's type. */
export function withReference(attributes: Attribute[], attribute: string, to: Entity, target: Attribute): Attribute[] {
  return attributes.map((a) => (a.name !== attribute ? a
    : { ...a, type: target.type, key: a.key === "pk" ? "pk" : "fk", references: `${to.key}.${target.name}` }));
}
