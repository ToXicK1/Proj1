import { describe, expect, it } from "vitest";
import { cleaned, move, problems, styleOf } from "./layout";

describe("screen layouts", () => {
  it("draws only the allowed styles with safe values", () => {
    expect(styleOf({ color: "#fff", position: "fixed", backgroundColor: "url(https://x.test/a.png)", fontSize: 18 }))
      .toEqual({ color: "#fff", fontSize: 18 });
  });
  it("finds what the server would refuse before saving", () => {
    expect(problems({ elements: [{ type: "button", style: { color: "red; top: 0" } }] })).toHaveLength(1);
    expect(problems({ elements: [{ type: "<b>" }] })).toHaveLength(1);
    expect(problems({ elements: [{ type: "wheel", text: "Spin", style: { borderRadius: "50%" } }] })).toEqual([]);
  });
  it("stores no empty texts or styles", () => {
    expect(cleaned({ elements: [{ type: " button ", text: "  ", style: { color: "", padding: "8px" } }] }))
      .toEqual({ align: "center", elements: [{ type: "button", style: { padding: "8px" } }] });
  });
  it("moves elements within the list only", () => {
    expect(move(["a", "b", "c"], 0, 1)).toEqual(["b", "a", "c"]);
    expect(move(["a", "b"], 0, -1)).toEqual(["a", "b"]);
  });
});
