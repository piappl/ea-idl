import { useQuery } from "@tanstack/react-query";
import { type Node, ReactFlow, type ReactFlowInstance, type Viewport } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { type ReactNode, useMemo, useRef, useState } from "react";
import {
  type DiagramView,
  errorMessage,
  getReviewDiagram,
  type ReviewDiagram,
} from "../api/client";
import { build } from "../diagram/DiagramPanel";
import { edgeTypes, type LineEdge, Markers } from "../diagram/edges";
import { SequenceMessages } from "../diagram/messages";
import { nodeTypes } from "../diagram/nodes";
import { useViewSettings } from "../diagram/viewSettings";
import { useUi } from "../state";

export type Side = "before" | "after";
export type Mode = "side" | "overlay";
type Marks = ReviewDiagram["marks"];

/** The CSS class of each marked GUID on one side: removed shows before, added after, changed on both. */
export function markClasses(marks: Marks, side: Side): Record<string, string> {
  const out: Record<string, string> = {};
  for (const g of side === "before" ? marks.removed : marks.added) {
    out[g] = side === "before" ? "rv-removed" : "rv-added";
  }
  for (const g of marks.changed) out[g] = "rv-changed";
  return out;
}

/** Before and after side by side, or after over before at `opacity` (0–100). */
export function BeforeAfterLayout({
  mode,
  opacity,
  before,
  after,
}: {
  mode: Mode;
  opacity: number;
  before: ReactNode;
  after: ReactNode;
}) {
  if (mode === "overlay") {
    return (
      <div className="rv-ba overlay">
        <div className="rv-layer rv-before">{before}</div>
        <div className="rv-layer rv-after" style={{ opacity: opacity / 100 }}>
          {after}
        </div>
      </div>
    );
  }
  return (
    <div className="rv-ba side">
      <div className="rv-pane rv-before">
        <span className="rv-pane-label">Before</span>
        {before}
      </div>
      <div className="rv-pane rv-after">
        <span className="rv-pane-label">After</span>
        {after}
      </div>
    </div>
  );
}

type Rect = [number, number, number, number];

/** Room kept around the marked shapes when the canvases fit to them. */
const AROUND = 120;

/**
 * The box both sides fit to, so they line up: around the marked shapes of either side when there are any (the
 * change is what the user came to see), else around every shape.
 */
export function bounds(views: (DiagramView | null)[], marked: Set<string>): Rect | null {
  const box = around(views, (g) => marked.has(g));
  if (!box) return around(views, () => true);
  return [box[0] - AROUND, box[1] - AROUND, box[2] + AROUND, box[3] + AROUND];
}

function around(views: (DiagramView | null)[], pick: (guid: string) => boolean): Rect | null {
  let box: Rect | null = null;
  for (const v of views) {
    for (const o of v?.objects ?? []) {
      if (!o.element || !pick(o.element)) continue;
      const [l, t, r, b] = o.rect;
      const bottom = Math.max(b, t + o.drawn_height);
      box = box
        ? [Math.min(box[0], l), Math.min(box[1], t), Math.max(box[2], r), Math.max(box[3], bottom)]
        : [l, t, r, bottom];
    }
  }
  return box;
}

const nodeKinds = { ...nodeTypes, bounds: () => null };
const FIT = { padding: 0.05, maxZoom: 1, nodes: [{ id: "rv-bounds" }] };

/** One side, read-only: no dragging, selecting or editing; the marks as coloured outlines. */
function SideCanvas({
  view,
  marks,
  side,
  box,
  onInit,
  onMove,
}: {
  view: DiagramView | null;
  marks: Marks;
  side: Side;
  box: Rect | null;
  onInit: (i: ReactFlowInstance<Node, LineEdge>) => void;
  onMove: (v: Viewport) => void;
}) {
  const { settings } = useViewSettings(view?.guid);
  const classes = useMemo(() => markClasses(marks, side), [marks, side]);
  const { nodes, edges, messages } = useMemo(() => {
    if (!view) return { nodes: [] as Node[], edges: [] as LineEdge[], messages: [] };
    const drawn = build(view, settings.separate, null, {}, {}, false, null, classes);
    const all: Node[] = [...drawn.nodes];
    if (box) {
      all.push({
        id: "rv-bounds",
        type: "bounds",
        position: { x: box[0], y: box[1] },
        width: box[2] - box[0],
        height: box[3] - box[1],
        data: {},
        selectable: false,
        draggable: false,
        style: { pointerEvents: "none" },
      });
    }
    return { nodes: all, edges: drawn.edges, messages: drawn.messages };
  }, [view, settings, classes, box]);
  if (!view) {
    return (
      <div className="rv-missing muted">
        {side === "before" ? "Not in the model before the session." : "Deleted by the session."}
      </div>
    );
  }
  return (
    <div className="dg-canvas rv-canvas" data-side={side}>
      <ReactFlow<Node, LineEdge>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeKinds}
        edgeTypes={edgeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        disableKeyboardA11y
        deleteKeyCode={null}
        selectionKeyCode={null}
        multiSelectionKeyCode={null}
        zoomOnDoubleClick={false}
        colorMode="system"
        minZoom={0.1}
        maxZoom={4}
        fitView
        fitViewOptions={FIT}
        onInit={onInit}
        onMove={(event, v) => {
          // only the user's pan or zoom is passed on (the other side's own move must not echo back)
          if (event) onMove(v);
        }}
      >
        <SequenceMessages messages={messages} />
      </ReactFlow>
    </div>
  );
}

/** One side's server SVG as an image; a side the diagram is not on gets the note instead. */
function SvgSide({ url, side, missing }: { url: string; side: Side; missing: boolean }) {
  const [broken, setBroken] = useState(false);
  if (missing || broken) {
    return (
      <div className="rv-missing muted">
        {side === "before" ? "Not in the model before the session." : "Deleted by the session."}
      </div>
    );
  }
  return (
    <img
      className="rv-svg"
      data-side={side}
      src={url}
      alt={`${side} diagram`}
      onError={() => setBroken(true)}
    />
  );
}

/** A diagram the canvas cannot draw: the server's SVG before and after, side by side or overlaid. */
export function ServerSvgBeforeAfter({
  model,
  diagram,
  missing,
  initialMode = "side",
}: {
  model: string;
  diagram: string;
  missing: Record<Side, boolean>;
  initialMode?: Mode;
}) {
  const [mode, setMode] = useState<Mode>(initialMode);
  const [opacity, setOpacity] = useState(50);
  const url = (s: Side) =>
    `/api/models/${encodeURIComponent(model)}/review/diagrams/${encodeURIComponent(diagram)}/svg?side=${s}`;
  const pane = (s: Side) => <SvgSide url={url(s)} side={s} missing={missing[s]} />;
  return (
    <div className="rv-ba-wrap rv-svg-wrap">
      <div className="rv-ba-tools">
        <span className="seg">
          {(
            [
              ["side", "Side by side"],
              ["overlay", "Overlay"],
            ] as const
          ).map(([m, label]) => (
            <button
              key={m}
              type="button"
              aria-pressed={mode === m}
              className={mode === m ? "on" : undefined}
              onClick={() => setMode(m)}
            >
              {label}
            </button>
          ))}
        </span>
        {mode === "overlay" && (
          <label className="rv-opacity">
            Before
            <input
              type="range"
              min={0}
              max={100}
              value={opacity}
              aria-label="After opacity"
              onChange={(e) => setOpacity(Number(e.target.value))}
            />
            After
          </label>
        )}
        <span className="rv-legend muted">server-drawn: changes are not marked</span>
      </div>
      <BeforeAfterLayout
        mode={mode}
        opacity={opacity}
        before={pane("before")}
        after={pane("after")}
      />
    </div>
  );
}

/**
 * Diagram `diagram` before the session and after it, with the marks of change `change` only (a serial) or of
 * every change (null). The two sides pan and zoom together.
 */
export function BeforeAfter({ diagram, change }: { diagram: string; change: number | null }) {
  const model = useUi((s) => s.model);
  const [mode, setMode] = useState<Mode>("side");
  const [opacity, setOpacity] = useState(50);
  const side = (s: Side) => ({
    queryKey: ["review", model, "diagram", diagram, s, change],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      getReviewDiagram(model as string, diagram, s, change, signal),
    enabled: model !== null,
  });
  const before = useQuery(side("before"));
  const after = useQuery(side("after"));
  const flows = useRef<Partial<Record<Side, ReactFlowInstance<Node, LineEdge>>>>({});
  const box = useMemo(() => {
    const marked = new Set(
      [before.data, after.data].flatMap((d) =>
        d ? [...d.marks.added, ...d.marks.changed, ...d.marks.removed] : [],
      ),
    );
    return bounds([before.data?.view ?? null, after.data?.view ?? null], marked);
  }, [before.data, after.data]);
  const follow = (from: Side) => (v: Viewport) => {
    void flows.current[from === "before" ? "after" : "before"]?.setViewport(v);
  };

  const failed = before.error ?? after.error;
  if (failed) return <div className="error">{errorMessage(failed)}</div>;
  if (!before.data || !after.data) return <div className="rv-ba-wait muted">Loading…</div>;
  const view = after.data.view ?? before.data.view;
  if (view && !view.editable) {
    return (
      <ServerSvgBeforeAfter
        model={model as string}
        diagram={diagram}
        missing={{ before: before.data.view === null, after: after.data.view === null }}
      />
    );
  }
  const canvas = (s: Side, d: ReviewDiagram) => (
    <SideCanvas
      // another diagram, change or mode is a new canvas, fitted again (React Flow fits only when it starts);
      // a refetch of the same one keeps where the user panned
      key={`${diagram}|${change}|${s}|${mode}`}
      view={d.view}
      marks={d.marks}
      side={s}
      box={box}
      onInit={(i) => {
        flows.current[s] = i;
      }}
      onMove={follow(s)}
    />
  );
  return (
    <div className="rv-ba-wrap">
      <Markers />
      <div className="rv-ba-tools">
        <span className="seg">
          {(
            [
              ["side", "Side by side"],
              ["overlay", "Overlay"],
            ] as const
          ).map(([m, label]) => (
            <button
              key={m}
              type="button"
              aria-pressed={mode === m}
              className={mode === m ? "on" : undefined}
              onClick={() => setMode(m)}
            >
              {label}
            </button>
          ))}
        </span>
        {mode === "overlay" && (
          <label className="rv-opacity">
            Before
            <input
              type="range"
              min={0}
              max={100}
              value={opacity}
              aria-label="After opacity"
              onChange={(e) => setOpacity(Number(e.target.value))}
            />
            After
          </label>
        )}
        <span className="rv-legend">
          <span className="rv-key rv-added">added</span>
          <span className="rv-key rv-changed">changed</span>
          <span className="rv-key rv-removed">removed</span>
        </span>
      </div>
      <BeforeAfterLayout
        mode={mode}
        opacity={opacity}
        before={canvas("before", before.data)}
        after={canvas("after", after.data)}
      />
    </div>
  );
}
