import type { Tool } from "../api/client";
import { type PlannedOp, snap } from "./edit";

type XY = { x: number; y: number };

/** What a drag from the model tree carries: the element's GUID. */
export const ELEMENT_DRAG = "application/x-eaedit-element";
/** ... and its EA type (the tree's `type`), for the drop choices the diagram offers for it. */
export const ELEMENT_TYPE_DRAG = "application/x-eaedit-element-type";

/**
 * The toolbox tool in use: none, picked (waiting for a click on the canvas; a connector tool: on its source), or a
 * connector tool with its source picked (waiting for the target). One placement or connector per activation.
 */
export type ToolState =
  | { step: "idle" }
  | { step: "armed"; tool: Tool }
  | { step: "source"; tool: Tool; source: Hit };

/** A shape on the canvas: the element it shows, and whether that is a diagram note. */
export type Hit = { element: string; note: boolean };

export const IDLE: ToolState = { step: "idle" };

/** Pick `tool` in the toolbox; picking the tool in use again puts it down. */
export const pickTool = (s: ToolState, tool: Tool): ToolState =>
  s.step !== "idle" && s.tool.id === tool.id ? IDLE : { step: "armed", tool };

/** Esc: no tool. */
export const cancelTool = (): ToolState => IDLE;

/** What a click with a tool asks for: an element or note created at a point, or one connector. */
export type ToolAction =
  | { kind: "create"; tool: Tool; at: XY }
  | { kind: "connect"; op: PlannedOp; notice?: string };

/** Said when a connector tool of another type ends on a note: a note can only be linked. */
export const NOTE_ONLY_LINKED = "a note can only be linked — created a note link";

/**
 * A click on the canvas (`hit`: the shape under it, null for empty canvas; `at`: the diagram point) with the tool
 * in `s`: the next state, and what to do (null: nothing yet).
 */
export function clickWithTool(
  s: ToolState,
  hit: Hit | null,
  at: XY,
): { state: ToolState; action: ToolAction | null } {
  if (s.step === "idle") return { state: s, action: null };
  if (s.tool.kind !== "connector") {
    return { state: IDLE, action: { kind: "create", tool: s.tool, at } };
  }
  if (!hit) return { state: s, action: null };
  if (s.step === "armed")
    return { state: { step: "source", tool: s.tool, source: hit }, action: null };
  const op = linkOp(s.tool.args, s.source, hit, s.tool.op);
  if (!op) return { state: s, action: null };
  const notice =
    op.op === "link_note" && s.tool.args.type !== "NoteLink" ? NOTE_ONLY_LINKED : undefined;
  return {
    state: IDLE,
    action: notice ? { kind: "connect", op, notice } : { kind: "connect", op },
  };
}

/**
 * The op joining `source` to `target` with a connector tool's `op` and `args` (its type, maybe a stereotype). For
 * `connect`: `link_note` instead when one end is a diagram note (a NoteLink, written the way eaedit verified it);
 * null for the same shape twice, or two notes. Any other op (a sequence message's `create_message`) gets `source`
 * and `target` as they were clicked, the same shape twice too: eaedit says what it takes. Null for no target.
 */
export function linkOp(
  args: Record<string, unknown>,
  source: Hit,
  target: Hit | null,
  op = "connect",
): PlannedOp | null {
  if (!target) return null;
  if (op !== "connect")
    return { op, args: { ...args, source: source.element, target: target.element } };
  if (target.element === source.element) return null;
  if (source.note && target.note) return null;
  if (source.note || target.note) {
    const [n, other] = source.note ? [source, target] : [target, source];
    return { op: "link_note", args: { note: n.element, target: other.element } };
  }
  return { op: "connect", args: { source: source.element, target: target.element, ...args } };
}

/** The → handle released on `target`: an Association, a Generalization with Shift, a NoteLink onto a note. */
export const handleOp = (source: Hit, target: Hit | null, shift: boolean): PlannedOp | null =>
  linkOp({ type: shift ? "Generalization" : "Association" }, source, target);

/**
 * A diagram point as eaedit takes it (`at`): on the grid. It may be past the diagram's top-left corner (eaedit
 * refuses a negative left/top): `withRoom` then makes room there first.
 */
export const placeAt = (p: XY): [number, number] => [snap(p.x), snap(p.y)];

/**
 * The op an element or note tool runs for a click at `p`: the tool's op and args (what to create, on which
 * diagram, in which package, the label eaedit names it after) with the point; eaedit names the element and sizes
 * the shape for its kind. A note starts empty.
 */
export function createOp(tool: Tool, p: XY): PlannedOp {
  const at = placeAt(p);
  if (tool.kind === "note") return { op: tool.op, args: { ...tool.args, text: "", at } };
  return { op: tool.op, args: { ...tool.args, at } };
}

/** The hint for the tool in use (null: none, the canvas's general hint shows). */
export function hintText(s: ToolState, packageName: string): string | null {
  if (s.step === "idle") return null;
  if (s.tool.kind === "connector") {
    // a connector joins classes; another op (a sequence message) joins what its diagram shows
    const end = s.tool.op === "connect" ? " class" : "";
    return s.step === "source"
      ? `Now click the target${end} (Esc cancels).`
      : `Click the source${end}.`;
  }
  return `Click on the canvas to place a new ${s.tool.label} in package "${packageName}".`;
}
