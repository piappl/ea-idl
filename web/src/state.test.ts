import { beforeEach, expect, test } from "vitest";
import { useUi } from "./state";

beforeEach(() => {
  useUi.setState({
    model: null,
    selection: null,
    openDiagrams: [],
    activeDiagram: null,
    openTexts: [],
    activeText: null,
    editedTexts: [],
    svgDiagrams: [],
  });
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

test("openText opens a text tab once and shows it; a diagram shown after it takes over", () => {
  const ui = useUi.getState();
  ui.openDiagram("d");
  ui.openText("package", "p");
  ui.openText("package", "p");
  let s = useUi.getState();
  expect(s.openTexts).toEqual(["package:p"]);
  expect(s.activeText).toBe("package:p");
  s.activateDiagram("d");
  expect(useUi.getState().activeText).toBeNull();
  s.activateText("package:p");
  expect(useUi.getState().activeText).toBe("package:p");
  s.openDiagram("e");
  expect(useUi.getState().activeText).toBeNull();
  s.openText("diagram", "d");
  s.closeText("diagram:d");
  s = useUi.getState();
  expect(s.openTexts).toEqual(["package:p"]);
  expect(s.activeText).toBeNull();
  s.setModel("other");
  expect(useUi.getState().openTexts).toEqual([]);
});

test("edited texts are tracked until saved or closed", () => {
  const ui = useUi.getState();
  ui.openText("package", "p");
  ui.openText("package", "q");
  ui.setTextEdited("package:p", true);
  ui.setTextEdited("package:p", true);
  ui.setTextEdited("package:q", true);
  expect(useUi.getState().editedTexts).toEqual(["package:p", "package:q"]);
  ui.setTextEdited("package:q", false);
  expect(useUi.getState().editedTexts).toEqual(["package:p"]);
  ui.closeText("package:p");
  expect(useUi.getState().editedTexts).toEqual([]);
  ui.setTextEdited("package:q", true);
  ui.setModel("m3");
  expect(useUi.getState().editedTexts).toEqual([]);
});

test("a diagram tab shows the server SVG until toggled back, closed, or the model changes", () => {
  const ui = useUi.getState();
  ui.setModel("m");
  ui.openDiagram("a");
  ui.openDiagram("b");
  ui.toggleSvg("a");
  expect(useUi.getState().svgDiagrams).toEqual(["a"]);
  useUi.getState().toggleSvg("a");
  expect(useUi.getState().svgDiagrams).toEqual([]);
  useUi.getState().toggleSvg("a");
  useUi.getState().toggleSvg("b");
  useUi.getState().closeDiagram("a");
  expect(useUi.getState().svgDiagrams).toEqual(["b"]);
  useUi.getState().setModel("other");
  expect(useUi.getState().svgDiagrams).toEqual([]);
});
