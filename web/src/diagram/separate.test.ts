import { expect, test } from "vitest";
import { useSeparate } from "./separate";

test("toggle adds and removes a pair for one diagram only", () => {
  const { toggle } = useSeparate.getState();
  toggle("d1", "Association|a|b");
  expect(useSeparate.getState().byDiagram).toEqual({ d1: ["Association|a|b"] });
  toggle("d2", "Association|a|b");
  toggle("d1", "Association|a|b");
  expect(useSeparate.getState().byDiagram).toEqual({ d1: [], d2: ["Association|a|b"] });
});
