import { expect, test } from "vitest";
import { attributeLabel, compartmentOrder, stereotypeLabel } from "./labels";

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
