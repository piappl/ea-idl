import type { DiagramView } from "../api/client";
import type { Selection } from "../state";
import { bundleConnectors } from "./bundle";

export type Rect = readonly [number, number, number, number];
type XY = { x: number; y: number };

/** The grid a moved shape lands on, as in the prototype. */
export const GRID = 4;

export const snap = (v: number) => Math.round(v / GRID) * GRID;

/**
 * The stored rect moved by (dx, dy): its left and top snapped to the grid and never negative (eaedit refuses a
 * negative left or top), its size kept. Always from the STORED rect: the canvas may draw a class taller than
 * its placement (`drawn_height`), and that grown height must never be written back.
 */
export function movedRect(rect: Rect, dx: number, dy: number): [number, number, number, number] {
  const [l, t, r, b] = rect;
  const left = Math.max(0, snap(l + dx));
  const top = Math.max(0, snap(t + dy));
  return [left, top, left + (r - l), top + (b - t)];
}

/** One shape being dragged: where it started (canvas position) and where the pointer has it now. */
export type Drag = {
  node: string;
  rect: Rect;
  origin: XY;
  at: XY;
  cancelled: boolean;
};

export const dragStart = (node: string, rect: Rect, origin: XY): Drag => ({
  node,
  rect,
  origin,
  at: origin,
  cancelled: false,
});

/** The pointer moved the shape to `at`; ignored once cancelled (the rest of that drag does nothing). */
export const dragMove = (d: Drag, at: XY): Drag => (d.cancelled ? d : { ...d, at });

/** Esc during the drag: the shape goes back; releasing it sends nothing. */
export const dragCancel = (d: Drag): Drag => ({ ...d, at: d.origin, cancelled: true });

/** Less than half a grid step either way is no move at all. */
const still = (d: Drag) =>
  d.cancelled ||
  (Math.round((d.at.x - d.origin.x) / GRID) === 0 &&
    Math.round((d.at.y - d.origin.y) / GRID) === 0);

const target = (d: Drag) => movedRect(d.rect, d.at.x - d.origin.x, d.at.y - d.origin.y);

/** Where the canvas draws the dragged shape now: snapped and clamped like the rect the release sends. */
export function dragShown(d: Drag): XY {
  if (still(d)) return d.origin;
  const [x, y] = target(d);
  return { x, y };
}

/** The rect to send with `set_bounds` on release; null for a cancelled drag or one that did not move. */
export const dragEnd = (d: Drag): [number, number, number, number] | null =>
  still(d) ? null : target(d);

/**
 * React Flow starts a drag at the first pointer move and measures from there: the pointer travel between the
 * press and that start (screen px), in model px, to add back so the shape stays under the pointer.
 */
export function pressLag(pressed: XY | null, start: XY | null, zoom: number): XY {
  if (!pressed || !start || !(zoom > 0)) return { x: 0, y: 0 };
  return { x: (start.x - pressed.x) / zoom, y: (start.y - pressed.y) / zoom };
}

/** The name an in-place rename sends: null for empty (after trimming) or unchanged. */
export function newName(typed: string, current: string | null): string | null {
  const name = typed.trim();
  return name === "" || name === (current ?? "") ? null : name;
}

export type PlannedOp = { op: string; args: Record<string, unknown> };

/**
 * What Del does to the pick on diagram `view`: an element (or diagram note) leaves the diagram
 * (`remove_from_diagram`; eaedit deletes a note shown nowhere else), a connector is hidden (`hide_connector`),
 * a bundle hides each of its connectors. Nothing is ever deleted from the model here. Empty for anything else.
 */
export function hideOps(
  sel: Selection | null,
  view: Pick<DiagramView, "guid" | "objects">,
): PlannedOp[] {
  if (!sel || sel.diagram !== view.guid) return [];
  const diagram = view.guid;
  if (sel.kind === "element") {
    const shown = view.objects.filter((o) => o.element === sel.guid);
    const obj = shown.find((o) => sel.placement && o.duid === sel.placement) ?? shown[0];
    if (!obj) return [];
    return [{ op: "remove_from_diagram", args: { diagram, element: obj.duid ?? obj.element } }];
  }
  if (sel.kind === "connector") {
    return [{ op: "hide_connector", args: { diagram, connector: sel.guid } }];
  }
  if (sel.kind === "bundle") {
    return (bundleConnectors(sel.guid) ?? []).map((connector) => ({
      op: "hide_connector",
      args: { diagram, connector },
    }));
  }
  return [];
}

/** The explicit, confirmed delete from the model (never what Del does): its op and the question to ask. */
export function deleteFromModel(
  kind: "element" | "connector",
  guid: string,
  what: string,
): PlannedOp & { message: string } {
  return {
    ...(kind === "element"
      ? { op: "delete_element", args: { el: guid } }
      : { op: "delete_connector", args: { conn: guid } }),
    message: `Delete ${what} from the model? It disappears from every diagram.`,
  };
}
