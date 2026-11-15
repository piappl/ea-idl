import { beforeEach, expect, test } from "vitest";
import { useUi } from "./state";

beforeEach(() => {
  useUi.setState({ model: null, selection: null, openDiagrams: [], activeDiagram: null });
});

test("openDiagram of an open guid only activates it", () => {
  const ui = useUi.getState();
  ui.openDiagram("a");
  ui.openDiagram("b");
  ui.openDiagram("a");
  const s = useUi.getState();
  expect(s.openDiagrams).toEqual(["a", "b"]);
  expect(s.activeDiagram).toBe("a");
});

test("closing the active diagram activates a neighbour", () => {
  const ui = useUi.getState();
  ui.openDiagram("a");
  ui.openDiagram("b");
  ui.openDiagram("a");
  ui.closeDiagram("a");
  expect(useUi.getState().activeDiagram).toBe("b");
  useUi.getState().closeDiagram("b");
  expect(useUi.getState().activeDiagram).toBeNull();
});

test("select stores the selection", () => {
  useUi.getState().select({ guid: "g", kind: "element" });
  expect(useUi.getState().selection).toEqual({ guid: "g", kind: "element" });
});

test("setModel resets selection and diagrams", () => {
  const ui = useUi.getState();
  ui.openDiagram("a");
  ui.select({ guid: "g", kind: "element" });
  ui.setModel("m2");
  const s = useUi.getState();
  expect(s.model).toBe("m2");
  expect(s.selection).toBeNull();
  expect(s.openDiagrams).toEqual([]);
});
