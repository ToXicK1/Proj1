import { type Attribute, type Entity, TYPES, asAttributes, referable, resolve } from "./erd";

/** An entity's attributes, to edit or to read. With the other entities at hand, a reference is chosen from a list. */
export function AttributeTable({ value, onChange, entities }: {
  value: unknown; onChange?: (attributes: Attribute[]) => void; entities?: Entity[];
}) {
  const rows = asAttributes(value);
  if (!onChange) {
    return (
      <div className="table-wrap"><table className="small" aria-label="Attributes">
        <thead><tr><th>Name</th><th>Type</th><th>Key</th><th>Rules</th><th>References</th><th>Description</th></tr></thead>
        <tbody>{rows.map((a, i) => (
          <tr key={i}><td>{a.name}</td><td>{a.type}</td><td>{a.key && a.key !== "none" ? a.key.toUpperCase() : ""}</td>
            <td>{[a.nullable ? "optional" : "required", a.unique && "unique"].filter(Boolean).join(", ")}</td><td>{a.references}</td><td>{a.description}</td></tr>
        ))}</tbody></table></div>
    );
  }
  const set = (i: number, patch: Partial<Attribute>) => onChange(rows.map((a, n) => {
    if (n !== i) return a;
    const next = { ...a, ...patch };
    for (const k of ["references", "description", "unique", "nullable"] as const) if (!next[k]) delete next[k];
    return next;
  }));
  const targets = (entities ?? []).flatMap((e) => referable(e).map((a) => ({ value: `${e.key}.${a.name}`, label: `${e.title}.${a.name}`, type: a.type })));
  const chosen = (a: Attribute) => {
    const to = resolve(a.references, entities ?? []);
    return to ? `${to.entity.key}.${to.attribute.name}` : a.references ?? "";
  };
  const choose = (i: number, a: Attribute, to: string) => {
    const t = targets.find((x) => x.value === to);
    set(i, t ? { references: t.value, type: t.type, key: a.key === "pk" ? "pk" : "fk" } : { references: "", key: a.key === "fk" ? "none" : a.key });
  };
  return (
    <div className="stack-sm">
      <datalist id="attribute-types">{TYPES.map((t) => <option key={t} value={t} />)}</datalist>
      <div className="table-wrap">
        <table className="erd-attributes" aria-label="Attributes">
          <thead><tr><th>Name</th><th>Type</th><th>Key</th><th>Optional</th><th>Unique</th><th>References</th><th>Description</th>
            <th><span className="sr-only">Remove</span></th></tr></thead>
          <tbody>{rows.map((a, i) => {
            const label = (what: string) => `Attribute ${i + 1} ${what}`;
            const now = chosen(a);
            return (
              <tr key={i}>
                <td><input aria-label={label("name")} value={a.name} maxLength={63} onChange={(e) => set(i, { name: e.target.value })} /></td>
                <td><input aria-label={label("type")} list="attribute-types" value={a.type ?? ""} maxLength={60} onChange={(e) => set(i, { type: e.target.value })} /></td>
                <td><select aria-label={label("key")} value={a.key ?? "none"} onChange={(e) => set(i, { key: e.target.value as Attribute["key"] })}>
                  <option value="none">None</option><option value="pk">Primary</option><option value="fk">Foreign</option></select></td>
                <td><input type="checkbox" aria-label={label("optional")} checked={Boolean(a.nullable)} disabled={a.key === "pk"} onChange={(e) => set(i, { nullable: e.target.checked })} /></td>
                <td><input type="checkbox" aria-label={label("unique")} checked={Boolean(a.unique)} onChange={(e) => set(i, { unique: e.target.checked })} /></td>
                <td>{entities ? (
                  <select aria-label={label("references")} value={now} onChange={(e) => choose(i, a, e.target.value)}>
                    <option value="">Nothing</option>
                    {now && !targets.some((t) => t.value === now) && <option value={now}>{now} (cannot be used)</option>}
                    {targets.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                  </select>
                ) : <input aria-label={label("references")} value={a.references ?? ""} placeholder="ENT-001.id" maxLength={400}
                  onChange={(e) => set(i, { references: e.target.value })} />}</td>
                <td><input aria-label={label("description")} value={a.description ?? ""} maxLength={1000} onChange={(e) => set(i, { description: e.target.value })} /></td>
                <td><button type="button" className="secondary small" aria-label={`Remove attribute ${i + 1}`} onClick={() => onChange(rows.filter((_, n) => n !== i))}>Remove</button></td>
              </tr>
            );
          })}</tbody>
        </table>
      </div>
      <span className="actions"><button type="button" className="secondary small"
        onClick={() => onChange([...rows, { name: "", type: "text", key: "none" }])}>Add an attribute</button></span>
    </div>
  );
}
