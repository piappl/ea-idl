import { expect, test } from "vitest";
import type { DiagramObject } from "./labels";
import { nodeType } from "./nodes";

const obj = (o: Partial<DiagramObject>) =>
  ({ element: "{G}", kind: "Class", ...o }) as DiagramObject;

test("the server's shape picks the node: class, note, or a generic box", () => {
  expect(nodeType(obj({ shape: "class" }))).toBe("cls");
  expect(nodeType(obj({ kind: "Note", shape: "note" }))).toBe("note");
  expect(nodeType(obj({ kind: "Part", shape: "box" }))).toBe("box");
  expect(nodeType(obj({ kind: "Requirement", shape: "requirement" }))).toBe("requirement");
  expect(nodeType(obj({ element: null, kind: "Unknown", shape: "box" }))).toBe("dangling");
});
