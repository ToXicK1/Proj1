import { describe, expect, it } from "vitest";
import { AREAS, AREA_LABELS, missingAreas } from "./standardsApi";

describe("project standards", () => {
  it("lists the areas still waiting for a document, in the kind's order", () => {
    const file = new File(["# Rules"], "rules.md", { type: "text/markdown" });
    expect(missingAreas(["project_manager", "business_analyst"], {})).toEqual(["project_manager", "business_analyst"]);
    expect(missingAreas(["project_manager", "business_analyst"], { business_analyst: file })).toEqual(["project_manager"]);
    expect(missingAreas(["project_manager"], { project_manager: null })).toEqual(["project_manager"]);
    expect(missingAreas(["project_manager"], { project_manager: file, general: file })).toEqual([]);
  });
  it("labels all eight areas: the seven roles and all steps", () => {
    expect(AREAS).toHaveLength(8);
    expect(AREA_LABELS.general).toBe("All steps");
  });
});
