import { expect, test } from "vitest";
import { boxCaption, requirementHead, splitSign, stereotypeLabel } from "./labels";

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

test("a generic box names its kind only when no stereotype names it", () => {
  expect(boxCaption({ kind: "Requirement", stereotypes: [] })).toEqual({
    text: "Requirement",
    kind: true,
  });
  expect(boxCaption({ kind: "Part", stereotypes: ["NAFv4::Asset"] })).toEqual({
    text: "«Asset»",
    kind: false,
  });
});

test("a requirement shows the «requirement» keyword above its name, then any stereotypes", () => {
  expect(requirementHead({ stereotypes: [] })).toEqual(["«requirement»"]);
  expect(requirementHead({ stereotypes: ["P::Functional"] })).toEqual([
    "«requirement»",
    "«Functional»",
  ]);
});
