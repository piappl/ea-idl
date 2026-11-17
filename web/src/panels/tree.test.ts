import { describe, expect, it } from "vitest";
import { withPath } from "./Tree";

describe("tree reveal", () => {
  it("adds the path to the expanded nodes, keeping the others", () => {
    const before = new Set(["a", "x"]);
    expect([...withPath(before, ["a", "b", "c"])].sort()).toEqual(["a", "b", "c", "x"]);
  });
  it("keeps the same set when the path is already expanded (no re-render)", () => {
    const before = new Set(["a", "b"]);
    expect(withPath(before, ["a", "b"])).toBe(before);
    expect(withPath(before, [])).toBe(before);
  });
});
