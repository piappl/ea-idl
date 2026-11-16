import { describe, expect, test } from "vitest";
import type { DiagramView } from "../api/client";
import {
  type Drag,
  deleteFromModel,
  dragCancel,
  dragEnd,
  dragMove,
  dragShown,
  dragStart,
  hideOps,
  MIN_SIZE,
  movedRect,
  newName,
  pressLag,
  resizeCancel,
  resizedRect,
  resizeEnd,
  resizeMove,
  resizeShown,
  resizeStart,
  snap,
} from "./edit";

describe("resizedRect", () => {
  const stored = [100, 50, 220, 174] as const;
  test("an edge handle moves its one edge, snapped to 4 px; the opposite edge stays", () => {
    expect(resizedRect(stored, "e", 41, 99)).toEqual([100, 50, 260, 174]);
    expect(resizedRect(stored, "s", 99, 13)).toEqual([100, 50, 220, 188]);
    expect(resizedRect(stored, "w", -9, 0)).toEqual([92, 50, 220, 174]);
    expect(resizedRect(stored, "n", 0, -7)).toEqual([100, 44, 220, 174]);
  });
  test("a corner handle moves both its edges", () => {
    expect(resizedRect(stored, "se", 21, 21)).toEqual([100, 50, 240, 196]);
    expect(resizedRect(stored, "nw", -21, -21)).toEqual([80, 28, 220, 174]);
    expect(resizedRect(stored, "ne", 10, -10)).toEqual([100, 40, 232, 174]);
    expect(resizedRect(stored, "sw", -10, 10)).toEqual([92, 50, 220, 184]);
  });
  test("never smaller than the minimum, never left of or above 0", () => {
    expect(resizedRect(stored, "e", -500, 0)).toEqual([100, 50, 100 + MIN_SIZE, 174]);
    expect(resizedRect(stored, "nw", 500, 500)).toEqual([220 - MIN_SIZE, 174 - MIN_SIZE, 220, 174]);
    expect(resizedRect(stored, "nw", -500, -500)).toEqual([0, 0, 220, 174]);
  });
  test("less than half a grid step leaves an off-grid edge where it is", () => {
    expect(resizedRect([13, 7, 101, 99], "se", 1, -1)).toEqual([13, 7, 101, 99]);
    expect(resizedRect([13, 7, 101, 99], "se", 3, 2)).toEqual([13, 7, 104, 100]);
  });
});

describe("resize", () => {
  const rect = [100, 50, 220, 174] as const;
  const start = resizeStart("{A}", rect, "se", { x: 220, y: 174 });
  test("release sends the resized STORED rect", () => {
    const r = resizeMove(start, { x: 260, y: 200 });
    expect(resizeShown(r)).toEqual([100, 50, 260, 200]);
    expect(resizeEnd(r)).toEqual([100, 50, 260, 200]);
  });
  test("Esc puts it back: shown as stored, release sends nothing, later moves are ignored", () => {
    const r = resizeMove(resizeCancel(resizeMove(start, { x: 300, y: 300 })), { x: 400, y: 400 });
    expect(resizeShown(r)).toEqual(rect);
    expect(resizeEnd(r)).toBeNull();
  });
  test("a click on a handle (no move) sends nothing", () => {
    expect(resizeEnd(resizeMove(start, { x: 221, y: 173 }))).toBeNull();
  });
});

describe("movedRect", () => {
  test("moves the stored rect by the delta, snapped to 4 px, size kept", () => {
    expect(movedRect([100, 50, 220, 174], 41, -3)).toEqual([140, 48, 260, 172]);
    expect(snap(42)).toBe(44);
    expect(snap(41)).toBe(40);
  });

  test("never leaves the shape at a negative left or top", () => {
    expect(movedRect([10, 6, 50, 30], -40, -40)).toEqual([0, 0, 40, 24]);
  });

  test("an unsnapped stored rect lands on the grid without changing its size", () => {
    expect(movedRect([101, 51, 221, 175], 0, 0)).toEqual([100, 52, 220, 176]);
  });
});

describe("drag", () => {
  const RECT = [100, 50, 220, 174] as const;
  const start = (): Drag => dragStart("n1", RECT, { x: 100, y: 50 });

  test("a drag moved and released gives one rect from the stored one (never the drawn height)", () => {
    let d = start();
    d = dragMove(d, { x: 140.5, y: 61 });
    expect(dragShown(d)).toEqual({ x: 140, y: 60 });
    expect(dragEnd(d)).toEqual([140, 60, 260, 184]);
  });

  test("Esc cancels: the shape goes back, later moves are ignored, release sends nothing", () => {
    let d = start();
    d = dragMove(d, { x: 180, y: 90 });
    d = dragCancel(d);
    expect(dragShown(d)).toEqual({ x: 100, y: 50 });
    d = dragMove(d, { x: 300, y: 300 });
    expect(dragShown(d)).toEqual({ x: 100, y: 50 });
    expect(dragEnd(d)).toBeNull();
  });

  test("a release where it started (after snapping) sends nothing", () => {
    expect(dragEnd(dragMove(start(), { x: 101, y: 51 }))).toBeNull();
    expect(dragEnd(start())).toBeNull();
  });

  test("dragged far up and left: the release is clamped to 0", () => {
    expect(dragEnd(dragMove(start(), { x: -500, y: -20 }))).toEqual([0, 0, 120, 124]);
    expect(dragShown(dragMove(start(), { x: -500, y: -20 }))).toEqual({ x: 0, y: 0 });
  });
});

describe("newName", () => {
  test("empty or unchanged is ignored, else trimmed", () => {
    expect(newName("", "Store")).toBeNull();
    expect(newName("   ", "Store")).toBeNull();
    expect(newName("Store", "Store")).toBeNull();
    expect(newName(" Shop ", "Store")).toBe("Shop");
    expect(newName("Shop", null)).toBe("Shop");
  });
});

const obj = (element: string, duid: string, kind = "Class") =>
  ({ element, duid, kind, name: element, rect: [0, 0, 10, 10] }) as DiagramView["objects"][number];

describe("hideOps", () => {
  const view = {
    guid: "{D}",
    objects: [
      obj("{A}", "AAAAAAAA"),
      obj("{N}", "NNNNNNNN", "Note"),
      obj("{T}", "T1111111"),
      obj("{T}", "T2222222"),
    ],
  } as DiagramView;

  test("an element on this diagram is removed from it (by its placement)", () => {
    expect(hideOps({ guid: "{A}", kind: "element", diagram: "{D}" }, view)).toEqual([
      { op: "remove_from_diagram", args: { diagram: "{D}", element: "AAAAAAAA" } },
    ]);
  });

  test("a diagram note goes the same way (eaedit deletes a note shown nowhere else)", () => {
    expect(hideOps({ guid: "{N}", kind: "element", diagram: "{D}" }, view)).toEqual([
      { op: "remove_from_diagram", args: { diagram: "{D}", element: "NNNNNNNN" } },
    ]);
  });

  test("an element placed twice: the picked placement", () => {
    expect(
      hideOps({ guid: "{T}", kind: "element", diagram: "{D}", placement: "T2222222" }, view),
    ).toEqual([{ op: "remove_from_diagram", args: { diagram: "{D}", element: "T2222222" } }]);
  });

  test("a connector is hidden; a bundle hides each of its connectors in one batch", () => {
    expect(hideOps({ guid: "{C}", kind: "connector", diagram: "{D}" }, view)).toEqual([
      { op: "hide_connector", args: { diagram: "{D}", connector: "{C}" } },
    ]);
    expect(hideOps({ guid: "b:{C1},{C2}", kind: "bundle", diagram: "{D}" }, view)).toEqual([
      {
        op: "batch",
        args: {
          ops: [
            { op: "hide_connector", args: { diagram: "{D}", connector: "{C1}" } },
            { op: "hide_connector", args: { diagram: "{D}", connector: "{C2}" } },
          ],
        },
      },
    ]);
  });

  test("nothing for another diagram's pick, an attribute, the diagram itself, or nothing picked", () => {
    expect(hideOps({ guid: "{A}", kind: "element", diagram: "{OTHER}" }, view)).toEqual([]);
    expect(hideOps({ guid: "{A}", kind: "element" }, view)).toEqual([]);
    expect(hideOps({ guid: "{X}", kind: "attribute", diagram: "{D}" }, view)).toEqual([]);
    expect(hideOps({ guid: "{D}", kind: "diagram" }, view)).toEqual([]);
    expect(hideOps(null, view)).toEqual([]);
    expect(hideOps({ guid: "{GONE}", kind: "element", diagram: "{D}" }, view)).toEqual([]);
  });
});

describe("pressLag", () => {
  test("at zoom 0.5 a 40 px drag (8 px before React Flow starts it) lands 80 model px on", () => {
    // pressed at 100,100; React Flow's drag starts at the first move, 8,4 screen px later
    const lag = pressLag({ x: 100, y: 100 }, { x: 108, y: 104 }, 0.5);
    expect(lag).toEqual({ x: 16, y: 8 });
    // React Flow then moves the node by the rest: 32,16 screen px = 64,32 model px from 286,387
    let d = dragStart("n", [286, 387, 376, 457], { x: 286, y: 387 });
    d = dragMove(d, { x: 286 + 64 + lag.x, y: 387 + 32 + lag.y });
    expect(dragEnd(d)).toEqual([368, 428, 458, 498]);
  });

  test("no press seen: no lag", () => {
    expect(pressLag(null, { x: 5, y: 5 }, 0.5)).toEqual({ x: 0, y: 0 });
    expect(pressLag({ x: 1, y: 1 }, null, 1)).toEqual({ x: 0, y: 0 });
  });
});

describe("deleteFromModel", () => {
  test("the op and the confirm text for an element and a connector", () => {
    expect(deleteFromModel("element", "{A}", "Identifier")).toEqual({
      op: "delete_element",
      args: { el: "{A}" },
      message: "Delete Identifier from the model? It disappears from every diagram.",
    });
    expect(deleteFromModel("connector", "{C}", "the Association Store → Identifier")).toEqual({
      op: "delete_connector",
      args: { conn: "{C}" },
      message:
        "Delete the Association Store → Identifier from the model? It disappears from every diagram.",
    });
  });
});
