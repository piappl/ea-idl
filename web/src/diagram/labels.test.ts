import { expect, test } from "vitest";
import { lineDash, splitSign, stereotypeLabel } from "./labels";

test("stereotype label uses short names, comma-joined without spaces", () => {
  expect(stereotypeLabel(["NAFv4-Core::DataElement", "IDL::idlStruct", "collapse"])).toBe(
    "«DataElement,idlStruct,collapse»",
  );
  expect(stereotypeLabel([])).toBe("");
});

test("an attribute row's sign goes in its own column", () => {
  expect(splitSign("+ one: Identifier")).toEqual(["+", "one: Identifier"]);
  expect(splitSign("- seq: Identifier [0..*]")).toEqual(["-", "seq: Identifier [0..*]"]);
});

test("dashing as the server renderer draws it", () => {
  expect(lineDash("Association")).toBeNull();
  expect(lineDash("Generalization")).toBeNull();
  expect(lineDash("Realisation")).toBe("5 3");
  expect(lineDash("Dependency")).toBe("5 3");
  expect(lineDash("NoteLink")).toBe("4 3");
});
