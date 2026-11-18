import type { DiagramView } from "../api/client";
import type { Selection } from "../state";
import { bundleConnectors } from "./bundle";

export type Rect = readonly [number, number, number, number];
type XY = { x: number; y: number };

/** The grid a moved shape lands on, as in the prototype. */
export const GRID = 4;

export const snap = (v: number) => Math.round(v / GRID) * GRID;

/**
 * The stored rect moved by (dx, dy): its left and top snapped to the grid, its size kept. It may go past the
 * diagram's top-left corner: the release then makes room there (`boundsOps`). Always from the STORED rect: the canvas may draw a class taller than
 * its placement (`drawn_height`), and that grown height must never be written back.
 */
export function movedRect(rect: Rect, dx: number, dy: number): [number, number, number, number] {
  const [l, t, r, b] = rect;
  const left = snap(l + dx);
  const top = snap(t + dy);
  return [left, top, left + (r - l), top + (b - t)];
}

/** The room left above or left of a shape that was dropped past the diagram's top-left corner (px, on the grid). */
export const EDGE_MARGIN = 2 * GRID;

/**
 * The ops that put a shape at `rect`. Inside the diagram: one `set_bounds`. Past its top or left edge (a diagram
 * starts at its top-left corner; eaedit refuses a negative left or top): one `batch` that first shifts the whole
 * diagram right and down (`shift_diagram`) so the shape lands EDGE_MARGIN inside, then places it; `shift` is
 * that move, for the view to follow so nothing seems to jump.
 */
export function boundsOps(
  diagram: string,
  element: string,
  rect: Rect,
): { ops: { op: string; args: Record<string, unknown> }[]; shift: XY } {
  const [l, t, r, b] = rect;
  const shift = { x: l < 0 ? EDGE_MARGIN - l : 0, y: t < 0 ? EDGE_MARGIN - t : 0 };
  const placed = {
    op: "set_bounds",
    args: { diagram, element, rect: [l + shift.x, t + shift.y, r + shift.x, b + shift.y] },
  };
  if (shift.x === 0 && shift.y === 0)
    return { ops: [{ op: "set_bounds", args: { diagram, element, rect } }], shift };
  return {
    ops: [
      {
        op: "batch",
        args: {
          ops: [{ op: "shift_diagram", args: { diagram, dx: shift.x, dy: shift.y } }, placed],
        },
      },
    ],
    shift,
  };
}

/**
 * `op` (one that places something at `args.at`) made to fit: a point past the diagram's top-left corner becomes one
 * `batch` that first shifts the diagram right and down (`shift_diagram`) so the point lands EDGE_MARGIN inside, then
 * runs `op` there; `shift` is that move, for the view to follow. Other ops, and points inside, are left alone, and
 * so is every op on a diagram where eaedit says no room can be made (`canMakeRoom`: the view's `can_make_room`):
 * eaedit then takes or refuses the point itself.
 */
export function withRoom(
  diagram: string,
  op: PlannedOp,
  canMakeRoom = true,
): { op: PlannedOp; shift: XY } {
  const at = canMakeRoom ? (op.args.at as [number, number] | undefined) : undefined;
  const shift = {
    x: at && at[0] < 0 ? EDGE_MARGIN - at[0] : 0,
    y: at && at[1] < 0 ? EDGE_MARGIN - at[1] : 0,
  };
  if (!at || (shift.x === 0 && shift.y === 0)) return { op, shift };
  const moved = { ...op, args: { ...op.args, at: [at[0] + shift.x, at[1] + shift.y] } };
  return {
    op: {
      op: "batch",
      args: { ops: [{ op: "shift_diagram", args: { diagram, dx: shift.x, dy: shift.y } }, moved] },
    },
    shift,
  };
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

/** Where the canvas draws the dragged shape now: snapped like the rect the release sends. */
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

/** The smallest shape a resize leaves (model px each way). */
export const MIN_SIZE = 20;

/** A resize handle: an edge (n, e, s, w) or a corner (ne, se, sw, nw) of the selected shape. */
export type HandleDir = "n" | "ne" | "e" | "se" | "s" | "sw" | "w" | "nw";

export const HANDLES: readonly HandleDir[] = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];

/**
 * The stored rect with the edges `handle` holds moved by (dx, dy): each moved edge snapped to the grid (less
 * than half a step: not moved), the
 * left and top may go past the diagram's corner (see `boundsOps`), the shape never smaller than MIN_SIZE (the opposite edge stays put). Always from
 * the STORED rect, never from the height the canvas draws a class with (`drawn_height`).
 */
export function resizedRect(
  rect: Rect,
  handle: HandleDir,
  dx: number,
  dy: number,
): [number, number, number, number] {
  let [l, t, r, b] = rect;
  // less than half a grid step is no move: a click on a handle leaves an off-grid edge where it is
  const to = (v: number, d: number) => (Math.abs(d) < GRID / 2 ? v : snap(v + d));
  if (handle.includes("w")) l = Math.min(to(l, dx), r - MIN_SIZE);
  if (handle.includes("e")) r = Math.max(to(r, dx), l + MIN_SIZE);
  if (handle.includes("n")) t = Math.min(to(t, dy), b - MIN_SIZE);
  if (handle.includes("s")) b = Math.max(to(b, dy), t + MIN_SIZE);
  return [l, t, r, b];
}

/** One shape being resized by a handle: its stored rect, and where the pointer pressed and is now (model px). */
export type Resize = {
  node: string;
  rect: Rect;
  handle: HandleDir;
  origin: XY;
  at: XY;
  cancelled: boolean;
};

export const resizeStart = (node: string, rect: Rect, handle: HandleDir, origin: XY): Resize => ({
  node,
  rect,
  handle,
  origin,
  at: origin,
  cancelled: false,
});

/** The pointer is at `at`; ignored once cancelled. */
export const resizeMove = (r: Resize, at: XY): Resize => (r.cancelled ? r : { ...r, at });

/** Esc during the resize: the shape goes back; releasing it sends nothing. */
export const resizeCancel = (r: Resize): Resize => ({ ...r, at: r.origin, cancelled: true });

/** Where the canvas draws the shape now: the rect the release would send, or the stored one. */
export const resizeShown = (r: Resize): Rect =>
  r.cancelled ? r.rect : resizedRect(r.rect, r.handle, r.at.x - r.origin.x, r.at.y - r.origin.y);

/** The rect to send with `set_bounds` on release; null for a cancelled resize or one that changed nothing. */
export function resizeEnd(r: Resize): [number, number, number, number] | null {
  if (r.cancelled) return null;
  const next = resizedRect(r.rect, r.handle, r.at.x - r.origin.x, r.at.y - r.origin.y);
  return next.every((v, i) => v === r.rect[i]) ? null : next;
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
 * a bundle hides each of its connectors in one `batch` (one change). Nothing is ever deleted from the model here. Empty for anything else,
 * a sequence message too (it is on its diagram through its own row, not a link row `hide_connector` could hide).
 */
export function hideOps(
  sel: Selection | null,
  view: Pick<DiagramView, "guid" | "objects"> & { messages?: { guid: string }[] },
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
    if (view.messages?.some((m) => m.guid === sel.guid)) return [];
    return [{ op: "hide_connector", args: { diagram, connector: sel.guid } }];
  }
  if (sel.kind === "bundle") {
    const hides = (bundleConnectors(sel.guid) ?? []).map((connector) => ({
      op: "hide_connector",
      args: { diagram, connector },
    }));
    // one eaedit `batch`: one change, one undo, one revert for the whole bundle
    return hides.length > 1 ? [{ op: "batch", args: { ops: hides } }] : hides;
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
