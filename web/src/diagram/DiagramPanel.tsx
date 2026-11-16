import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Controls, ReactFlow, type ReactFlowInstance } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { IDockviewPanelProps } from "dockview-react";
import {
  type KeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  type DiagramView,
  diagramSvgPath,
  errorMessage,
  getDiagram,
  loadError,
} from "../api/client";
import { Confirm, flash, messageOf, useOp } from "../panels/fields";
import { type Selection, useUi } from "../state";
import { bundleConnectors, bundleLines, pairKey } from "./bundle";
import { edgeTypes, type LineEdge, Markers, type Rect } from "./edges";
import {
  type Drag,
  deleteFromModel,
  dragCancel,
  dragEnd,
  dragMove,
  dragShown,
  dragStart,
  hideOps,
  newName,
  type PlannedOp,
  pressLag,
} from "./edit";
import { type CanvasEdit, CanvasEditContext, nodeType, nodeTypes, type ObjectNode } from "./nodes";
import { useViewSettings } from "./viewSettings";

const BEND = 22; // px between connectors of one pair drawn separately...
const SPREAD = 120; // ...packed closer when there are many

type XY = { x: number; y: number };

/** Room the right-click menu needs (see `.dg-menu`). */
const MENU_W = 200;
const MENU_H = 72;

function build(
  view: DiagramView,
  separate: string[],
  selection: Selection | null,
  moved: Record<string, XY>,
  editable: boolean,
) {
  const maxZ = Math.max(0, ...view.objects.map((o) => o.z));
  const rects = new Map<string, Rect>();
  const nodes: ObjectNode[] = view.objects.map((obj, i) => {
    const [l, t, r, b] = obj.rect;
    // EA grows a class box to show all its rows (lines meet the grown box); data-rect keeps the stored one
    const height = Math.max(b - t, obj.drawn_height);
    let id = obj.element ?? `dangling:${i}`;
    if (rects.has(id)) id = `${id}#${i}`; // an element placed twice: lines go to the first
    // where a drag has the shape now, or where a finished move put it until the server's answer is in
    const at = moved[id] ?? { x: l, y: t };
    rects.set(id, [at.x, at.y, at.x + (r - l), at.y + height]);
    return {
      id,
      type: nodeType(obj),
      position: at,
      width: r - l,
      height,
      // EA draws a lower sequence on top
      zIndex: maxZ - obj.z,
      data: { obj },
      selected: obj.element !== null && selection?.guid === obj.element,
      draggable: editable && obj.element !== null,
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
    });
  }
  return { nodes, edges, perPair };
}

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
};

function Canvas({ view, model }: { view: DiagramView; model: string }) {
  const select = useUi((s) => s.select);
  const selection = useUi((s) => s.selection);
  const qc = useQueryClient();
  const { settings } = useViewSettings(view.guid);
  // a session opened by an edit here is focused on the diagram's package and those of the elements on it;
  // without them (nothing to open a session on) the canvas does not edit
  const run = useOp(view.packages);
  const editable = view.packages.length > 0;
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
  const [confirming, setConfirming] = useState<(PlannedOp & { message: string }) | null>(null);

  const moved = useMemo(
    () => (drag ? { ...placed, [drag.node]: dragShown(drag) } : placed),
    [placed, drag],
  );
  const { nodes, edges, perPair } = useMemo(
    () => build(view, settings.separate, selection, moved, editable),
    [view, settings, selection, moved, editable],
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

  const onDragStop = async (id: string, at: XY) => {
    const d = dragRef.current;
    setDrag(null);
    if (!d || d.node !== id) return;
    const rect = dragEnd(dragMove(d, at));
    const obj = objOf(id);
    if (!rect || !obj?.element) return;
    const shown = { x: rect[0], y: rect[1] };
    setPlaced((p) => ({ ...p, [id]: shown }));
    const ok = await runAll([
      {
        op: "set_bounds",
        args: { diagram: view.guid, element: obj.duid ?? obj.element, rect },
      },
    ]);
    if (ok) await refresh();
    // the server's position wins now (unless the shape was moved again meanwhile)
    setPlaced((p) => {
      if (p[id] !== shown) return p;
      const { [id]: _, ...rest } = p;
      return rest;
    });
  };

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
          },
    [editable, renaming, objOf, runAll, select],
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
  ) => {
    e.preventDefault();
    if (!sel || !editable) return;
    select(sel);
    const box = wrap.current?.getBoundingClientRect();
    if (!box) return;
    // inside the canvas (which clips), whichever corner was clicked
    const x = Math.max(0, Math.min(e.clientX - box.left, box.width - MENU_W));
    const y = Math.max(0, Math.min(e.clientY - box.top, box.height - MENU_H));
    setMenu({ x, y, sel, remove, note });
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
          }
        }}
      >
        <Markers />
        <ReactFlow<ObjectNode, LineEdge>
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          nodesDraggable={editable}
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
          fitViewOptions={{ padding: 0.05, maxZoom: 1 }}
          onPaneClick={() => select({ guid: view.guid, kind: "diagram" })}
          onNodeClick={(_, node) => select(pickNode(node))}
          onInit={(instance) => {
            flow.current = instance;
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
              obj.element && obj.kind !== "Note"
                ? { kind: "element", guid: obj.element, what: obj.name || "this element" }
                : null,
              obj.kind === "Note",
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
        </ReactFlow>
        {menu && (
          <div className="dg-menu" role="menu" style={{ left: menu.x, top: menu.y }}>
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

/** The server-rendered SVG; when it fails to load, the server's error in its place. */
function ServerSvg({ src, alt }: { src: string; alt: string }) {
  const [error, setError] = useState<string | null>(null);
  if (error) return <div className="panel error">{error}</div>;
  return (
    <div className="panel dg-svg">
      <img src={src} alt={alt} onError={() => void loadError(src).then(setError)} />
    </div>
  );
}

export function DiagramPanel({ api, params }: IDockviewPanelProps<{ guid: string }>) {
  const model = useUi((s) => s.model);
  const { data, error } = useQuery({
    queryKey: ["diagram", model, params.guid],
    queryFn: ({ signal }) => getDiagram(model as string, params.guid, signal),
    enabled: model !== null,
  });
  useEffect(() => {
    if (data?.name) api.setTitle(data.name);
  }, [api, data?.name]);

  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  if (!data || model === null) return <div className="panel pad muted">Loading...</div>;
  if (!data.editable) {
    return <ServerSvg src={diagramSvgPath(model, data.guid)} alt={data.name ?? "diagram"} />;
  }
  return <Canvas view={data} model={model} />;
}
