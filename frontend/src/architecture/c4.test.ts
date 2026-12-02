import { describe, expect, it } from "vitest";
import { type C4Diagram, absolute, autoLayout, compareDiagrams, decodeCodes, moveInto, parentsFirst, remove, shapesFor, toMermaid } from "./c4";

const D: C4Diagram = { notation: "c4", nodes: [
  { id: "api", type: "container", label: "Booking API", technology: "FastAPI", x: 20, y: 40, parent: "b", component: "CMP-001" },
  { id: "b", type: "trust_boundary", label: "Clinic network", x: 100, y: 200, w: 420, h: 300 },
  { id: "p", type: "person", label: "Patient", x: 130, y: 260 },
], edges: [{ id: "e1", from: "p", to: "api", label: "books", technology: "HTTPS" }] };

describe("the C4 diagram", () => {
  it("offers only the shapes of its level", () => {
    expect(shapesFor("system_context")).not.toContain("container");
    expect(shapesFor("container")).toContain("database");
    expect(shapesFor("container")).not.toContain("component");
    expect(shapesFor("component")).toContain("component");
  });

  it("orders parents first and moves a shape into a boundary without it jumping", () => {
    expect(parentsFirst(D.nodes).map((n) => n.id)).toEqual(["b", "p", "api"]);
    const moved = moveInto(D.nodes, "p", "b");
    expect(moved.find((n) => n.id === "p")).toMatchObject({ parent: "b", x: 30, y: 60 });
    expect(absolute(moved, "p")).toEqual({ x: 130, y: 260 });
    const out = moveInto(moved, "p", undefined);
    expect(out.find((n) => n.id === "p")).toEqual(D.nodes[2]);
    expect(moveInto(D.nodes, "b", "b")).toBe(D.nodes);  // never inside itself
  });

  it("removing a boundary keeps what was inside it, and removing a shape takes its arrows", () => {
    const open = remove(D, "b");
    expect(open.nodes.find((n) => n.id === "api")).toMatchObject({ x: 120, y: 240 });
    expect(open.nodes.find((n) => n.id === "api")).not.toHaveProperty("parent");
    expect(remove(D, "p").edges).toEqual([]);
  });

  it("arranges the shapes and fits the boundary around its own", () => {
    const { nodes } = autoLayout(D);
    const b = nodes.find((n) => n.id === "b")!, api = nodes.find((n) => n.id === "api")!;
    expect(api.x).toBeGreaterThanOrEqual(0);
    expect(api.y).toBeGreaterThanOrEqual(0);
    expect(api.x + 180).toBeLessThanOrEqual(b.w!);
    expect(api.y + 84).toBeLessThanOrEqual(b.h!);
    expect(nodes.every((n) => Number.isInteger(n.x) && Number.isInteger(n.y))).toBe(true);
  });

  it("writes Mermaid text in which a name is never syntax", () => {
    const text = toMermaid({ ...D, nodes: D.nodes.map((n) => (n.id === "p" ? { ...n, label: 'Eve"]; click x "javascript:1" <b>' } : n)) });
    expect(text).toContain('subgraph s2["Clinic network"]');
    expect(text).toContain('s3 -->|"books [HTTPS]"| s1');
    expect(text).not.toContain("<b>");
    expect(text.split("\n").some((l) => l.trim().startsWith("click"))).toBe(false);
    expect(text).toContain("Eve#34;]#59; click x #34;javascript:1#34; #60;b#62;");
  });

  it("keeps a name that looks like a list as it is, and decodes codes only as text", () => {
    const named = (label: string) => toMermaid({ notation: "c4", edges: [], nodes: [{ id: "n", type: "system", label, x: 0, y: 0 }] });
    expect(named("1. Billing")).toContain('"1#46; Billing [System]"');
    expect(named("- Billing %%{init}%%")).toContain('"#45; Billing #37;#37;#123;init#125;#37;#37; [System]"');
    expect(decodeCodes("<text>&amp;#60;b&amp;#62; &amp;amp;</text>")).toBe("<text>&#60;b&#62; &amp;amp;</text>");
  });

  it("says in words what changed between two versions", () => {
    const after: C4Diagram = { ...D, nodes: [
      { ...D.nodes[0], label: "Appointments API", component: undefined }, { ...D.nodes[1], x: 90 },
      { id: "db", type: "database", label: "Bookings", x: 0, y: 0 }],
      edges: [{ id: "e2", from: "api", to: "db", label: "reads" }] };
    expect(compareDiagrams(D, after)).toEqual([
      { what: "changed", text: 'Container "Appointments API": name: Booking API → Appointments API; component record: CMP-001 → none' },
      { what: "moved", text: 'Trust boundary "Clinic network"' },
      { what: "added", text: 'Database "Bookings"' },
      { what: "removed", text: 'Person "Patient"' },
      { what: "added", text: "Arrow Appointments API → Bookings (reads)" },
      { what: "removed", text: "Arrow Patient → Booking API (books)" },
    ]);
    expect(compareDiagrams(D, structuredClone(D))).toEqual([]);
  });
});
