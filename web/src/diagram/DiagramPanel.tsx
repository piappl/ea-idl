import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Controls, ReactFlow, type ReactFlowInstance } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { IDockviewPanelProps } from "dockview-react";
import {
  type DragEvent,
  type KeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  type DiagramView,
  type DropChoice,
  diagramSvgPath,
  errorMessage,
  getDiagram,
  getToolbox,
  loadError,
  type Tool,
} from "../api/client";
import { Confirm, flash, messageOf, useOp } from "../panels/fields";
import { type Selection, useUi } from "../state";
import { bundleConnectors, bundleLines, pairKey } from "./bundle";
import {
  cancelTool,
  clickWithTool,
  createOp,
  ELEMENT_DRAG,
  ELEMENT_TYPE_DRAG,
  type Hit,
  handleOp,
  IDLE,
  pickTool,
  placeAt,
  type ToolState,
} from "./connect";
import { edgeTypes, type LineEdge, Markers, type Rect } from "./edges";
import {
  boundsOps,
  type Drag,
  deleteFromModel,
  dragCancel,
  dragEnd,
  dragMove,
  dragShown,
  dragStart,
  GRID,
  type HandleDir,
  hideOps,
  newName,
  type PlannedOp,
  pressLag,
  type Resize,
  resizeCancel,
  resizeEnd,
  resizeMove,
  resizeShown,
  resizeStart,
  withRoom,
} from "./edit";
import { type MessageEdit, SequenceMessages } from "./messages";
import { type CanvasEdit, CanvasEditContext, nodeType, nodeTypes, type ObjectNode } from "./nodes";
import { drawMessages, dropChoices, dropOp, droppedOrder } from "./sequence";
import { Hint, Toolbox } from "./Toolbox";
import { useViewSettings } from "./viewSettings";

const BEND = 22; // px between connectors of one pair drawn separately...
const SPREAD = 120; // ...packed closer when there are many

type XY = { x: number; y: number };

/** The messages' layer (see `.dg-messages`); a sequence diagram's notes go above it. */
const MESSAGES_Z = 100000;

/** Room the right-click menu needs (see `.dg-menu`). */
const MENU_W = 200;
const MENU_H = 72;

/** The nodes and edges React Flow draws for `view`. Also the review's read-only before/after canvases. */
export function build(
  view: DiagramView,
  separate: string[],
  selection: Selection | null,
  moved: Record<string, XY>,
  /** Shapes being resized, or resized and waiting for the server's answer: the rect to draw them at. */
  sized: Record<string, Rect>,
  editable: boolean,
  /** The element picked as a connector tool's source (drawn with a dashed outline). */
  source: string | null,
  /** An extra CSS class per element or connector GUID: the review's change marks and ring. */
  marks: Record<string, string> = {},
  /** A sequence message being dragged, and where the pointer has it now (diagram px). */
  dragged: { guid: string; y: number } | null = null,
) {
  const maxZ = Math.max(0, ...view.objects.map((o) => o.z));
  // a sequence diagram draws its fragments under everything and its notes over its messages, as the renderer does
  const sequence = view.type === "Sequence";
  // a note's zIndex is maxZ - z + layer >= layer: +1 keeps the backmost note above the messages' layer too
  const layer = (o: (typeof view.objects)[number]) =>
    o.shape === "fragment" ? -(maxZ + 1) : sequence && o.shape === "note" ? MESSAGES_Z + 1 : 0;
  const rects = new Map<string, Rect>();
  const nodes: ObjectNode[] = view.objects.map((obj, i) => {
    let id = obj.element ?? `dangling:${i}`;
    if (rects.has(id)) id = `${id}#${i}`; // an element placed twice: lines go to the first
    const [l, t, r, b] = sized[id] ?? obj.rect;
    // EA grows a class box to show all its rows (lines meet the grown box); data-rect keeps the stored one.
    // A box being resized is drawn at its new size, still no shorter than EA draws its rows.
    const grown = obj.drawn_height > obj.rect[3] - obj.rect[1] ? obj.drawn_height : 0;
    const height = Math.max(b - t, sized[id] ? grown : obj.drawn_height);
    // where a drag has the shape now, or where a finished move put it until the server's answer is in
    const at = sized[id] ? { x: l, y: t } : (moved[id] ?? { x: l, y: t });
    rects.set(id, [at.x, at.y, at.x + (r - l), at.y + height]);
    return {
      id,
      type: nodeType(obj),
      position: at,
      width: r - l,
      height,
      // EA draws a lower sequence on top
      zIndex: maxZ - obj.z + layer(obj),
      // a lifeline or fragment takes the pointer only where it is drawn (its head, line, frame or tab)
      style:
        obj.shape === "lifeline" || obj.shape === "fragment"
          ? { pointerEvents: "none" }
          : undefined,
      data: { obj },
      selected: obj.element !== null && selection?.guid === obj.element,
      draggable: editable && obj.element !== null,
      className:
        [
          source !== null && obj.element === source ? "dg-source" : "",
          (obj.element && marks[obj.element]) || "",
        ]
          .filter(Boolean)
          .join(" ") || undefined,
      connectable: false,
    };
  });

  const perPair = new Map<string, number>();
  for (const l of view.lines) perPair.set(pairKey(l), (perPair.get(pairKey(l)) ?? 0) + 1);
  const drawn = bundleLines(view.lines, new Set(separate));
  const seen = new Map<string, number>();
  const bundled = new Set((selection && bundleConnectors(selection.guid)) ?? []);
  const edges: LineEdge[] = [];
  for (const line of drawn) {
    const a = rects.get(line.source);
    const b = rects.get(line.target);
    if (!a || !b) continue;
    const key = pairKey(line);
    const n = separate.includes(key) ? (perPair.get(key) ?? 1) : 1;
    const i = seen.get(key) ?? 0;
    seen.set(key, i + 1);
    // spread around the straight line, the same way whichever way each connector points
    const flip = line.source < line.target ? 1 : -1;
    const step = n > 1 ? Math.min(BEND, SPREAD / (n - 1)) : 0;
    const bend = (i - (n - 1) / 2) * step * flip;
    const picked =
      selection?.guid === line.id ||
      (selection?.kind === "connector" && line.connectors.includes(selection.guid)) ||
      (selection?.kind === "bundle" && line.connectors.some((c) => bundled.has(c)));
    edges.push({
      id: line.id,
      type: "line",
      source: line.source,
      target: line.target,
      data: { line, a, b, bend },
      selected: picked,
      zIndex: 0,
      className: line.connectors.map((c) => marks[c]).find(Boolean),
    });
  }
  const messages = drawMessages(
    view.messages ?? [],
    rects,
    selection?.kind === "connector" ? selection.guid : null,
    marks,
    dragged,
  );
  return { nodes, edges, perPair, messages };
}

const lastSegment = (q: string) => q.split("::").pop() ?? q;

/** Fit-view padding on an editable diagram: the toolbox (150 px at 10 px from the left) keeps its strip. */
const FIT_EDITABLE = { top: "5%", right: "5%", bottom: "5%", left: "170px" } as const;

/** Text fields keep their own keys (Del, Backspace, Esc). */
const typing = (t: EventTarget | null) => {
  const el = t as { tagName?: string; isContentEditable?: boolean } | null;
  return (
    !!el &&
    (el.isContentEditable === true || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName ?? ""))
  );
};

/** The right-click menu: where it opened, what it acts on, and what a delete from the model would remove. */
type Menu = {
  x: number;
  y: number;
  sel: Selection;
  remove: { kind: "element" | "connector"; guid: string; what: string } | null;
  /** A diagram note: "Hide" deletes it unless another diagram shows it. */
  note: boolean;
  /** Whether it can be hidden (a sequence message cannot: only deleted from the model). */
  hide: boolean;
};

/** An element dropped from the tree that the diagram offers choices for: where, what, and the choices. */
type DropMenu = {
  x: number;
  y: number;
  element: string;
  at: [number, number];
  choices: DropChoice[];
};

/** A sequence message being dragged up or down: where it was pressed and where the pointer is (diagram y). */
type MessageDrag = { guid: string; from: number; y: number; at: number };

/** A connector being drawn from a → handle: its source, and the line's ends in canvas px. */
type Link = { source: Hit; x0: number; y0: number; x: number; y: number };

function Canvas({ view, model }: { view: DiagramView; model: string }) {
  const select = useUi((s) => s.select);
  const selection = useUi((s) => s.selection);
  const ring = useUi((s) => s.reviewRing);
  const qc = useQueryClient();
  const { settings } = useViewSettings(view.guid);
  // a session opened by an edit here is focused on the diagram's package and those of the elements on it;
  // without them (nothing to open a session on) the canvas does not edit
  const run = useOp(view.packages);
  // nor for a reviewer (the read-only review link): no toolbox, no move, resize, rename, delete or connect
  const author = useUi((s) => s.author);
  const editable = author && view.packages.length > 0;
  const wrap = useRef<HTMLDivElement>(null);

  // the drag in progress (a ref too: the release and Esc must see the latest one, not a render's)
  const dragRef = useRef<Drag | null>(null);
  // React Flow starts a drag at the first pointer move and measures from there: what the pointer moved
  // before that (since the press) is added back, so the shape stays under the pointer
  // (both from pointer events: mouse events round the position to whole pixels, pointer events do not)
  const pressed = useRef<XY | null>(null);
  const pointerAt = useRef<XY | null>(null);
  const lag = useRef<XY>({ x: 0, y: 0 });
  const flow = useRef<ReactFlowInstance<ObjectNode, LineEdge> | null>(null);
  const at = (position: XY): XY => ({
    x: position.x + lag.current.x,
    y: position.y + lag.current.y,
  });
  const [drag, setDragState] = useState<Drag | null>(null);
  const setDrag = useCallback((d: Drag | null) => {
    dragRef.current = d;
    setDragState(d);
  }, []);
  // shapes moved and released, drawn there until the server's answer for the move is in
  const [placed, setPlaced] = useState<Record<string, XY>>({});
  const [renaming, setRenaming] = useState<string | null>(null);
  const [menu, setMenu] = useState<Menu | null>(null);
  const [dropMenu, setDropMenu] = useState<DropMenu | null>(null);
  const [confirming, setConfirming] = useState<(PlannedOp & { message: string }) | null>(null);

  const moved = useMemo(
    () => (drag ? { ...placed, [drag.node]: dragShown(drag) } : placed),
    [placed, drag],
  );
  // the resize in progress (a ref too, as for the drag), and shapes resized until the server's answer is in
  const resizeRef = useRef<Resize | null>(null);
  const [resize, setResizeState] = useState<Resize | null>(null);
  const setResize = useCallback((r: Resize | null) => {
    resizeRef.current = r;
    setResizeState(r);
  }, []);
  const [resized, setResized] = useState<Record<string, Rect>>({});
  const sized = useMemo(
    () => (resize ? { ...resized, [resize.node]: resizeShown(resize) } : resized),
    [resized, resize],
  );
  // the toolbox tool in use, and a connector being drawn from a shape's → handle
  const [tool, setTool] = useState<ToolState>(IDLE);
  const [link, setLinkState] = useState<Link | null>(null);
  const linkRef = useRef<Link | null>(null);
  const setLink = useCallback((l: Link | null) => {
    linkRef.current = l;
    setLinkState(l);
  }, []);
  const toolbox = useQuery({
    queryKey: ["toolbox", model, view.guid],
    queryFn: ({ signal }) => getToolbox(model, view.guid, signal),
    enabled: editable,
  });

  // an editable diagram leaves room on the left for the toolbox
  const fit = { padding: editable ? FIT_EDITABLE : 0.05, maxZoom: 1 };
  const source = tool.step === "source" ? tool.source.element : null;
  // the items of the change picked on the review screen, ringed
  const ringed = useMemo(() => Object.fromEntries(ring.map((g) => [g, "rv-ring"])), [ring]);
  // a message being dragged in the order (a ref too, as for the drag)
  const msgDragRef = useRef<MessageDrag | null>(null);
  const [msgDrag, setMsgDragState] = useState<MessageDrag | null>(null);
  const setMsgDrag = useCallback((d: MessageDrag | null) => {
    msgDragRef.current = d;
    setMsgDragState(d);
  }, []);
  const dragged = useMemo(
    () => (msgDrag ? { guid: msgDrag.guid, y: msgDrag.y + msgDrag.at - msgDrag.from } : null),
    [msgDrag],
  );
  const { nodes, edges, perPair, messages } = useMemo(
    () =>
      build(view, settings.separate, selection, moved, sized, editable, source, ringed, dragged),
    [view, settings, selection, moved, sized, editable, source, ringed, dragged],
  );
  const objOf = useCallback(
    (id: string) => nodes.find((n) => n.id === id)?.data.obj ?? null,
    [nodes],
  );

  const refresh = useCallback(
    () => qc.invalidateQueries({ queryKey: ["diagram", model, view.guid] }),
    [qc, model, view.guid],
  );

  /** Run ops one after another; a refusal goes to the status bar and stops the rest. */
  const runAll = useCallback(
    async (ops: PlannedOp[]) => {
      try {
        for (const o of ops) await run(o.op, o.args);
        return true;
      } catch (e) {
        flash(messageOf(e));
        return false;
      }
    },
    [run],
  );

  /** Run one op; its result's GUID, or null when refused (the reason goes to the status bar). */
  const runOne = useCallback(
    async (o: PlannedOp) => {
      try {
        // a batch (room made first, say) answers per operation: what the last one made or changed
        const done = await run(o.op, o.args);
        return done.guid ?? done.guids?.at(-1) ?? null;
      } catch (e) {
        flash(messageOf(e));
        return null;
      }
    },
    [run],
  );

  /** The shape a node shows, for a tool or the handle: null for a dangling object. */
  const hitOf = useCallback(
    (id: string | null | undefined): Hit | null => {
      const obj = id ? objOf(id) : null;
      return obj?.element ? { element: obj.element, note: obj.shape === "note" } : null;
    },
    [objOf],
  );

  /** A diagram point from a screen point. */
  const toDiagram = (x: number, y: number): XY =>
    flow.current?.screenToFlowPosition({ x, y }) ?? { x: 0, y: 0 };

  /** An element or note tool used at `at`: create it there, select it, and put the user in its name or text. */
  const create = async (t: Tool, at: XY) => {
    // eaedit names a new element (New<label><n>) and sizes its shape
    const { op, shift } = withRoom(view.guid, createOp(t, at), view.can_make_room);
    const guid = await runOne(op);
    if (!guid) return;
    await refresh();
    followShift(shift);
    select({
      guid,
      kind: "element",
      diagram: view.guid,
      focus: t.kind === "note" ? "text" : "name",
    });
  };

  /** Create one connector (or note link); the new connector is selected. */
  const connect = async (o: PlannedOp, notice?: string) => {
    const guid = await runOne(o);
    if (!guid) return;
    if (notice) flash(notice);
    await refresh();
    select({ guid, kind: "connector", diagram: view.guid });
  };
  // the handle's release listener is registered once per drag: it calls the latest of these
  const latest = useRef({ connect, hitOf });
  latest.current = { connect, hitOf };

  /** A click on the canvas (`node`: the shape clicked, if any) while a tool is in use. */
  const clickTool = (node: string | null, e: ReactMouseEvent) => {
    const r = clickWithTool(tool, hitOf(node), toDiagram(e.clientX, e.clientY));
    setTool(r.state);
    if (r.action?.kind === "create") void create(r.action.tool, r.action.at);
    else if (r.action?.kind === "connect") void connect(r.action.op, r.action.notice);
  };

  // Esc puts the tool down or drops the connector being drawn
  const busy = tool.step !== "idle" || link !== null;
  useEffect(() => {
    if (!busy) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || typing(e.target)) return;
      setTool(cancelTool());
      setLink(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, setLink]);

  // the → handle being dragged: a dashed line follows the pointer; the release over a shape connects
  const linking = link !== null;
  useEffect(() => {
    if (!linking) return;
    const move = (e: PointerEvent) => {
      const l = linkRef.current;
      const box = wrap.current?.getBoundingClientRect();
      if (l && box) setLink({ ...l, x: e.clientX - box.left, y: e.clientY - box.top });
    };
    const up = (e: PointerEvent) => {
      const l = linkRef.current;
      setLink(null);
      if (!l) return;
      const under = document.elementFromPoint(e.clientX, e.clientY)?.closest(".react-flow__node");
      const { connect, hitOf } = latest.current;
      const o = handleOp(l.source, hitOf(under?.getAttribute("data-id")), e.shiftKey);
      if (o) void connect(o);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
  }, [linking, setLink]);

  const startLink = (node: string, e: ReactPointerEvent) => {
    const hit = hitOf(node);
    const box = wrap.current?.getBoundingClientRect();
    if (!hit || !box) return;
    const h = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const x0 = h.left + h.width / 2 - box.left;
    const y0 = h.top + h.height / 2 - box.top;
    setLink({ source: hit, x0, y0, x: x0, y: y0 });
  };
  // the shapes get a stable callback (the canvas edit context is memoised); it calls this render's startLink
  const startLinkRef = useRef(startLink);
  startLinkRef.current = startLink;

  /** An element dragged from the tree: placed where it is dropped, or selected when the diagram shows it. */
  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    const guid = e.dataTransfer.getData(ELEMENT_DRAG);
    if (!guid || !editable) return;
    e.preventDefault();
    const shown = view.objects.find((o) => o.element === guid);
    if (shown) {
      select({ guid, kind: "element", diagram: view.guid, placement: shown.duid ?? undefined });
      return;
    }
    const at = placeAt(toDiagram(e.clientX, e.clientY));
    // a class on a sequence diagram: as an instance or as itself (the server says which drops offer a choice)
    const choices = dropChoices(view.drops ?? [], e.dataTransfer.getData(ELEMENT_TYPE_DRAG));
    const box = wrap.current?.getBoundingClientRect();
    if (choices.length > 0 && box) {
      const x = Math.max(0, Math.min(e.clientX - box.left, box.width - MENU_W));
      const y = Math.max(0, Math.min(e.clientY - box.top, box.height - MENU_H));
      setDropMenu({ x, y, element: guid, at, choices });
      return;
    }
    void (async () => {
      const { op, shift } = withRoom(
        view.guid,
        { op: "place", args: { diagram: view.guid, element: guid, at } },
        view.can_make_room,
      );
      if (!(await runOne(op))) return;
      await refresh();
      followShift(shift);
      select({ guid, kind: "element", diagram: view.guid });
    })();
  };

  /** A drop choice picked: its one op, then the new lifeline's element selected. */
  const dropAs = async (d: DropMenu, choice: DropChoice) => {
    setDropMenu(null);
    const made = await runOne(dropOp(choice, d.element, d.at));
    if (!made) return;
    await refresh();
    // as an instance: a new element (its GUID); as itself: the dropped element (the op answers the placement)
    select({
      guid: choice.element_arg === "element" ? d.element : made,
      kind: "element",
      diagram: view.guid,
    });
  };

  // Esc while dragging puts the shape back; the rest of that drag (and its release) does nothing
  const dragging = drag !== null;
  useEffect(() => {
    if (!dragging) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || !dragRef.current) return;
      e.preventDefault();
      e.stopPropagation();
      setDrag(dragCancel(dragRef.current));
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [dragging, setDrag]);

  /** The diagram was shifted right/down by `shift` to make room: move the view with it, so nothing seems to jump. */
  const followShift = (shift: XY) => {
    const f = flow.current;
    if (!f || (shift.x === 0 && shift.y === 0)) return;
    const v = f.getViewport();
    void f.setViewport({ x: v.x - shift.x * v.zoom, y: v.y - shift.y * v.zoom, zoom: v.zoom });
  };

  const onDragStop = async (id: string, at: XY) => {
    const d = dragRef.current;
    setDrag(null);
    if (!d || d.node !== id) return;
    const rect = dragEnd(dragMove(d, at));
    const obj = objOf(id);
    if (!rect || !obj?.element) return;
    const shown = { x: rect[0], y: rect[1] };
    setPlaced((p) => ({ ...p, [id]: shown }));
    const { ops, shift } = boundsOps(view.guid, obj.duid ?? obj.element, rect);
    const ok = await runAll(ops);
    if (ok) {
      await refresh();
      followShift(shift);
    }
    // the server's position wins now (unless the shape was moved again meanwhile)
    setPlaced((p) => {
      if (p[id] !== shown) return p;
      const { [id]: _, ...rest } = p;
      return rest;
    });
  };

  /** A handle pressed on a selected shape: resize it from its STORED rect (where it is drawn now). */
  const startResize = (node: string, handle: HandleDir, e: ReactPointerEvent) => {
    const obj = objOf(node);
    if (!obj?.element) return;
    const [l, t, r, b] = resized[node] ?? obj.rect;
    const origin = resized[node] ? { x: l, y: t } : (placed[node] ?? { x: l, y: t });
    const rect = [origin.x, origin.y, origin.x + (r - l), origin.y + (b - t)] as const;
    setResize(resizeStart(node, rect, handle, toDiagram(e.clientX, e.clientY)));
  };
  const startResizeRef = useRef(startResize);
  startResizeRef.current = startResize;

  const onResizeStop = async (r: Resize) => {
    const rect = resizeEnd(r);
    const obj = objOf(r.node);
    if (!rect || !obj?.element) return;
    const id = r.node;
    setResized((p) => ({ ...p, [id]: rect }));
    const { ops, shift } = boundsOps(view.guid, obj.duid ?? obj.element, rect);
    const ok = await runAll(ops);
    if (ok) {
      await refresh();
      followShift(shift);
    }
    // the server's rect wins now (unless the shape was resized again meanwhile)
    setResized((p) => {
      if (p[id] !== rect) return p;
      const { [id]: _, ...rest } = p;
      return rest;
    });
  };
  const onResizeStopRef = useRef(onResizeStop);
  onResizeStopRef.current = onResizeStop;

  // a handle being dragged: the shape follows the pointer; Esc puts it back; the release sends one set_bounds
  const resizing = resize !== null;
  useEffect(() => {
    if (!resizing) return;
    const move = (e: PointerEvent) => {
      const r = resizeRef.current;
      const p = flow.current?.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      if (r && p) setResize(resizeMove(r, p));
    };
    const up = () => {
      const r = resizeRef.current;
      setResize(null);
      if (r) void onResizeStopRef.current(r);
    };
    const key = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || !resizeRef.current) return;
      e.preventDefault();
      e.stopPropagation();
      setResize(resizeCancel(resizeRef.current));
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("keydown", key, true);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", key, true);
    };
  }, [resizing, setResize]);

  const hide = async (sel: Selection | null) => {
    const ops = hideOps(sel, view);
    if (ops.length === 0) return;
    if (await runAll(ops)) select({ guid: view.guid, kind: "diagram" });
  };

  const edit: CanvasEdit | null = useMemo(
    () =>
      !editable
        ? null
        : {
            renaming,
            startRename: (node) => setRenaming(node),
            endRename: (node, typed) => {
              setRenaming(null);
              wrap.current?.focus({ preventScroll: true });
              const obj = objOf(node);
              const name = typed === null || !obj?.element ? null : newName(typed, obj.name);
              if (name !== null && obj?.element) {
                void runAll([{ op: "update_element", args: { el: obj.element, name } }]);
              }
            },
            pickAttribute: (attribute) => select({ guid: attribute, kind: "attribute" }),
            toolInUse: tool.step !== "idle",
            startLink: (node, e) => startLinkRef.current(node, e),
            startResize: (node, handle, e) => startResizeRef.current(node, handle, e),
            showRelated: (node) => {
              const obj = objOf(node);
              if (obj?.element) {
                select({
                  guid: obj.element,
                  kind: "element",
                  diagram: view.guid,
                  placement: obj.duid ?? undefined,
                  focus: "related",
                });
              }
            },
          },
    [editable, renaming, objOf, runAll, select, tool.step, view.guid],
  );

  const pickNode = (node: ObjectNode): Selection => {
    const { element, duid } = node.data.obj;
    return element
      ? { guid: element, kind: "element", diagram: view.guid, placement: duid ?? undefined }
      : { guid: view.guid, kind: "diagram" };
  };

  const pickEdge = (edge: LineEdge): Selection | null => {
    const line = edge.data?.line;
    if (!line) return null;
    const key = pairKey(line);
    const pair = (perPair.get(key) ?? 0) > 1 ? key : undefined;
    return line.connectors.length > 1
      ? { guid: line.id, kind: "bundle", diagram: view.guid, pair }
      : { guid: line.connectors[0], kind: "connector", diagram: view.guid, pair };
  };

  const openMenu = (
    e: ReactMouseEvent,
    sel: Selection | null,
    remove: Menu["remove"],
    note = false,
    hide = true,
  ) => {
    e.preventDefault();
    if (!sel || !editable) return;
    select(sel);
    const box = wrap.current?.getBoundingClientRect();
    if (!box) return;
    // inside the canvas (which clips), whichever corner was clicked
    const x = Math.max(0, Math.min(e.clientX - box.left, box.width - MENU_W));
    const y = Math.max(0, Math.min(e.clientY - box.top, box.height - MENU_H));
    setMenu({ x, y, sel, remove, note, hide });
  };

  // a message dragged up or down: it follows the pointer; Esc puts it back; the release puts it in its new place
  // in the order with one set_message_order (dropped where it already is: nothing)
  const draggingMessage = msgDrag !== null;
  useEffect(() => {
    if (!draggingMessage) return;
    const move = (e: PointerEvent) => {
      const d = msgDragRef.current;
      const p = flow.current?.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      if (d && p) setMsgDrag({ ...d, at: p.y });
    };
    const up = () => {
      // released: the message stays where it was dropped, whatever the pointer does until the server answers
      window.removeEventListener("pointermove", move);
      const d = msgDragRef.current;
      if (!d) return;
      const y = d.y + d.at - d.from;
      const order = Math.abs(d.at - d.from) < GRID ? null : droppedOrder(view.messages, d.guid, y);
      if (!order) {
        setMsgDrag(null);
        return;
      }
      void (async () => {
        if (
          await runAll([
            { op: "set_message_order", args: { diagram: view.guid, connectors: order } },
          ])
        )
          await refresh();
        // the server's place wins now
        setMsgDrag(null);
      })();
    };
    const key = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || !msgDragRef.current) return;
      e.preventDefault();
      e.stopPropagation();
      setMsgDrag(null);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up, { once: true });
    window.addEventListener("keydown", key, true);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", key, true);
    };
  }, [draggingMessage, setMsgDrag, view.messages, view.guid, runAll, refresh]);

  const messageByGuid = (guid: string) => view.messages.find((m) => m.guid === guid);
  const messageEdit: MessageEdit = {
    dragging: msgDrag?.guid ?? null,
    pick: (guid) => select({ guid, kind: "connector", diagram: view.guid }),
    menu: (guid, e) => {
      const m = messageByGuid(guid);
      openMenu(
        e,
        { guid, kind: "connector", diagram: view.guid },
        { kind: "connector", guid, what: `the message ${m?.name ?? ""}`.trim() },
        false,
        false,
      );
    },
    startDrag: (guid, e) => {
      const m = messageByGuid(guid);
      const p = flow.current?.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      if (!editable || tool.step !== "idle" || !m || !p) return;
      select({ guid, kind: "connector", diagram: view.guid });
      setMsgDrag({ guid, from: p.y, y: m.y, at: p.y });
    },
  };

  const nameOf = (guid: string) => view.objects.find((o) => o.element === guid)?.name ?? "?";

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (typing(e.target)) return;
    if (e.key === "Escape") {
      setMenu(null);
      setConfirming(null);
      return;
    }
    if (e.key !== "Delete" && e.key !== "Backspace") return;
    e.preventDefault();
    // not while the menu or a confirm is up: they are about something already
    if (!editable || menu || confirming) return;
    void hide(selection);
  };

  return (
    <CanvasEditContext.Provider value={edit}>
      {/* biome-ignore lint/a11y/noStaticElementInteractions: the canvas takes Del/Esc while it has the focus */}
      <div
        ref={wrap}
        className="panel dg-canvas"
        tabIndex={-1}
        onKeyDown={onKeyDown}
        // where a press started and where the pointer is (mouse, pen or touch), for the drag lag (see pressLag)
        onPointerDownCapture={(e) => {
          pressed.current = { x: e.clientX, y: e.clientY };
          pointerAt.current = pressed.current;
        }}
        onPointerMoveCapture={(e) => {
          pointerAt.current = { x: e.clientX, y: e.clientY };
        }}
        // the canvas keeps the keyboard focus after a click (the pane itself cancels the mousedown)
        onMouseDownCapture={(e) => {
          if (!typing(e.target) && !(e.target as HTMLElement).closest(".dg-menu, .confirm")) {
            wrap.current?.focus({ preventScroll: true });
            setMenu(null);
            setDropMenu(null);
          }
        }}
        onDragOver={(e) => {
          if (editable && e.dataTransfer.types.includes(ELEMENT_DRAG)) {
            e.preventDefault();
            e.dataTransfer.dropEffect = "copy";
          }
        }}
        onDrop={onDrop}
      >
        <Markers />
        <ReactFlow<ObjectNode, LineEdge>
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          nodesDraggable={editable && tool.step === "idle"}
          nodesConnectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          elementsSelectable={false}
          elevateNodesOnSelect={false}
          elevateEdgesOnSelect={false}
          disableKeyboardA11y
          deleteKeyCode={null}
          selectionKeyCode={null}
          multiSelectionKeyCode={null}
          zoomOnDoubleClick={false}
          colorMode="system"
          minZoom={0.1}
          maxZoom={4}
          fitView
          fitViewOptions={fit}
          onPaneClick={(e) =>
            tool.step !== "idle" ? clickTool(null, e) : select({ guid: view.guid, kind: "diagram" })
          }
          onNodeClick={(e, node) =>
            tool.step !== "idle" ? clickTool(node.id, e) : select(pickNode(node))
          }
          onInit={(instance) => {
            flow.current = instance;
            // the fitted view on whole screen pixels: shapes drawn crisp, and a drag by whole pixels moves a
            // shape by exactly that much (a fractional offset would put it a pixel short)
            void instance.fitView(fit).then(() => {
              const v = instance.getViewport();
              void instance.setViewport({ x: Math.round(v.x), y: Math.round(v.y), zoom: v.zoom });
            });
          }}
          onNodeDragStart={(_, node) => {
            const obj = node.data.obj;
            if (!obj.element) return;
            lag.current = pressLag(
              pressed.current,
              pointerAt.current,
              flow.current?.getZoom() ?? 1,
            );
            const [l, t, r, b] = obj.rect;
            // from where the shape is drawn now, with the STORED size (never the grown drawn height)
            const origin = placed[node.id] ?? { x: l, y: t };
            const rect = [origin.x, origin.y, origin.x + (r - l), origin.y + (b - t)] as const;
            setDrag(dragMove(dragStart(node.id, rect, origin), at(node.position)));
            select(pickNode(node));
          }}
          onNodeDrag={(_, node) => {
            const d = dragRef.current;
            if (d && d.node === node.id) setDrag(dragMove(d, at(node.position)));
          }}
          onNodeDragStop={(_, node) => void onDragStop(node.id, at(node.position))}
          onEdgeClick={(_, edge) => {
            const sel = pickEdge(edge);
            if (sel) select(sel);
          }}
          onNodeContextMenu={(e, node) => {
            const obj = node.data.obj;
            openMenu(
              e,
              pickNode(node),
              obj.element && obj.shape !== "note"
                ? { kind: "element", guid: obj.element, what: obj.name || "this element" }
                : null,
              obj.shape === "note",
            );
          }}
          onEdgeContextMenu={(e, edge) => {
            const sel = pickEdge(edge);
            const line = edge.data?.line;
            openMenu(
              e,
              sel,
              sel?.kind === "connector" && line
                ? {
                    kind: "connector",
                    guid: sel.guid,
                    what: `the ${line.type} ${nameOf(line.source)} → ${nameOf(line.target)}`,
                  }
                : null,
            );
          }}
          onPaneContextMenu={(e) => e.preventDefault()}
        >
          <Controls showInteractive={false} />
          <SequenceMessages messages={messages} edit={messageEdit} />
        </ReactFlow>
        {editable && toolbox.data && (
          <Toolbox
            toolbox={toolbox.data}
            state={tool}
            pick={(t) => {
              setLink(null);
              setTool((s) => pickTool(s, t));
            }}
          />
        )}
        {editable && toolbox.error && (
          <div className="dg-toolbox dg-tool-warn" role="alert">
            Toolbox: {messageOf(toolbox.error)}
          </div>
        )}
        {editable && <Hint state={tool} packageName={lastSegment(view.package)} />}
        {view.notice && (
          <div className="dg-notice" role="status">
            {view.notice}
          </div>
        )}
        {link && (
          <svg className="dg-link-line" aria-hidden="true">
            <line x1={link.x0} y1={link.y0} x2={link.x} y2={link.y} />
          </svg>
        )}
        {dropMenu && (
          <div
            className="dg-menu dg-drop-menu"
            role="menu"
            aria-label="Drop as"
            style={{ left: dropMenu.x, top: dropMenu.y }}
          >
            {dropMenu.choices.map((c) => (
              <button
                key={c.op}
                type="button"
                role="menuitem"
                onClick={() => void dropAs(dropMenu, c)}
              >
                {c.label}
              </button>
            ))}
            <button type="button" role="menuitem" onClick={() => setDropMenu(null)}>
              Cancel
            </button>
          </div>
        )}
        {menu && (
          <div className="dg-menu" role="menu" style={{ left: menu.x, top: menu.y }}>
            {menu.hide && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setMenu(null);
                  void hide(menu.sel);
                }}
              >
                {menu.note ? "Delete note" : "Hide from diagram"} <kbd>Del</kbd>
              </button>
            )}
            {menu.remove && (
              <button
                type="button"
                role="menuitem"
                className="danger"
                onClick={() => {
                  const r = menu.remove;
                  setMenu(null);
                  if (r) setConfirming(deleteFromModel(r.kind, r.guid, r.what));
                }}
              >
                Delete from model…
              </button>
            )}
          </div>
        )}
        {confirming && (
          <div className="dg-overlay">
            <Confirm
              message={confirming.message}
              choices={[
                {
                  label: "Delete",
                  primary: true,
                  act: async () => {
                    const c = confirming;
                    setConfirming(null);
                    if (await runAll([c])) select({ guid: view.guid, kind: "diagram" });
                  },
                },
              ]}
              onCancel={() => setConfirming(null)}
            />
          </div>
        )}
      </div>
    </CanvasEditContext.Provider>
  );
}

/** The server-rendered SVG; when it fails to load, the server's error in its place (until the URL changes). */
function ServerSvg({ src, alt }: { src: string; alt: string }) {
  const [failed, setFailed] = useState<{ src: string; error: string } | null>(null);
  const error = failed?.src === src ? failed.error : null;
  if (error) return <div className="panel error">{error}</div>;
  return (
    <div className="panel dg-svg">
      <img
        src={src}
        alt={alt}
        onError={() => void loadError(src).then((e) => setFailed({ src, error: e }))}
      />
    </div>
  );
}

export function DiagramPanel({ api, params }: IDockviewPanelProps<{ guid: string }>) {
  const model = useUi((s) => s.model);
  const { data, error, dataUpdatedAt } = useQuery({
    queryKey: ["diagram", model, params.guid],
    queryFn: ({ signal }) => getDiagram(model as string, params.guid, signal),
    enabled: model !== null,
  });
  // this tab shows the server's SVG instead of the canvas (the header's toggle; not saved)
  const svg = useUi((s) => s.svgDiagrams.includes(params.guid));
  useEffect(() => {
    if (data?.name) api.setTitle(data.name);
  }, [api, data?.name]);

  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  if (!data || model === null) return <div className="panel pad muted">Loading...</div>;
  const alt = data.name ?? "diagram";
  // the diagram as it is now: a new URL whenever the diagram's view is read again
  if (svg)
    return <ServerSvg src={`${diagramSvgPath(model, data.guid)}?at=${dataUpdatedAt}`} alt={alt} />;
  return <Canvas view={data} model={model} />;
}
