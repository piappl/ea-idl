import { expect, test } from "vitest";
import { MIXED } from "./bundle";
import { attributeLabel, compartmentOrder, lineStyle, stereotypeLabel } from "./labels";

const attr = (name: string, type: string | null, lower: string | null, upper: string | null) => ({
  guid: name,
  name,
  type,
  lower,
  upper,
  notes: null,
  default: null,
  link: "primitive" as const,
  classifier: null,
  position: 0,
});

test("stereotype label uses short names, comma-joined without spaces", () => {
  expect(stereotypeLabel(["NAFv4-Core::DataElement", "IDL::idlStruct", "collapse"])).toBe(
    "«DataElement,idlStruct,collapse»",
  );
  expect(stereotypeLabel([])).toBe("");
});

test("attribute label omits 1..1 multiplicity", () => {
  expect(attributeLabel(attr("one", "Identifier", "1", "1"))).toBe("one: Identifier");
  expect(attributeLabel(attr("seq", "Identifier", "0", "*"))).toBe("seq: Identifier [0..*]");
  expect(attributeLabel(attr("x", null, null, null))).toBe("x");
});

test("compartment is alphabetic, case-insensitive", () => {
  const rows = compartmentOrder([attr("b", null, null, null), attr("A", null, null, null)]);
  expect(rows.map((r) => r.name)).toEqual(["A", "b"]);
});

test("arrowheads follow EA's direction; generalization and note links keep their own look", () => {
  const plain = { start: null, end: null, dash: null };
  expect(lineStyle("Association", "Source -> Destination")).toEqual({ ...plain, end: "open" });
  expect(lineStyle("Association", "Destination -> Source")).toEqual({ ...plain, start: "open" });
  expect(lineStyle("Association", "Bi-Directional")).toEqual({
    ...plain,
    start: "open",
    end: "open",
  });
  expect(lineStyle("Association", "Unspecified")).toEqual(plain);
  expect(lineStyle("Association", null)).toEqual(plain);
  expect(lineStyle("Generalization", "Source -> Destination")).toEqual({
    ...plain,
    end: "triangle",
  });
  expect(lineStyle("Realisation", "Unspecified")).toEqual({
    ...plain,
    end: "triangle",
    dash: "5 3",
  });
  expect(lineStyle("NoteLink", "Source -> Destination")).toEqual({ ...plain, dash: "4 3" });
  expect(lineStyle("Dependency", "Unspecified")).toEqual({ ...plain, end: "open", dash: "5 3" });
});

test("a mixed bundle draws no arrowheads, whatever its type", () => {
  expect(lineStyle("Association", MIXED)).toEqual({ start: null, end: null, dash: null });
  expect(lineStyle("Generalization", MIXED)).toEqual({ start: null, end: null, dash: null });
  expect(lineStyle("Dependency", MIXED)).toEqual({ start: null, end: null, dash: "5 3" });
});
