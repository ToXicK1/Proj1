import { describe, expect, it } from "vitest";
import { type Entity, asAttributes, erdLayout, relations, resolve, withReference } from "./erd";

const E: Entity[] = [
  { id: "p", key: "ENT-001", title: "Patient", attributes: [{ name: "id", type: "uuid", key: "pk" }, { name: "email", type: "text", unique: true }] },
  { id: "b", key: "ENT-002", title: "Booking Slot", attributes: [{ name: "id", type: "uuid", key: "pk" },
    { name: "patient", type: "uuid", key: "fk", references: "Patient" }, { name: "next", type: "uuid", nullable: true, references: "ENT-002.id" },
    { name: "doctor", type: "uuid", key: "fk", references: "Doctor.id" }] },
  { id: "d", key: "ENT-003", title: "Patient Details", attributes: [{ name: "patient_id", type: "uuid", key: "pk", references: "patient.ID" }] },
];

describe("the data model", () => {
  it("reads a reference by key or by name, and says nothing for one that names nothing", () => {
    expect(resolve("ent-001.email", E)?.attribute.name).toBe("email");
    expect(resolve("bookingSlot", E)?.entity.id).toBe("b");
    expect(resolve("Doctor.id", E)).toBeNull();
    expect(resolve("Patient.phone", E)).toBeNull();
    expect(resolve(undefined, E)).toBeNull();
  });

  it("derives the relationships and how many stand on each side", () => {
    expect(relations(E).map((r) => [r.from, r.attribute, r.to, r.target, r.label])).toEqual([
      ["b", "patient", "p", "id", "many to 1"], ["b", "next", "b", "id", "many to 0..1"], ["d", "patient_id", "p", "id", "0..1 to 1"]]);
  });

  it("places an entity left of what it references, self-references included", () => {
    const at = erdLayout(E);
    expect(at.get("b")!.x).toBeLessThan(at.get("p")!.x);
    expect(at.size).toBe(3);
  });

  it("makes a foreign key that takes the type of what it references", () => {
    expect(withReference([{ name: "who", type: "text", key: "none" }], "who", E[0], E[0].attributes[0]))
      .toEqual([{ name: "who", type: "uuid", key: "fk", references: "ENT-001.id" }]);
    expect(asAttributes("id, name")).toEqual([]);
    expect(asAttributes([null, { name: "id", type: "uuid" }, 3])).toHaveLength(1);
  });
});
