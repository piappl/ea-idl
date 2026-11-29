import { Handle, type Node, type NodeProps, Position, useStore } from "@xyflow/react";
import {
  type CSSProperties,
  createContext,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  useContext,
  useRef,
} from "react";
import { useUi } from "../state";
import { HANDLES, type HandleDir } from "./edit";
import {
  boxCaption,
  type Compartment,
  type DiagramObject,
  splitSign,
  stereotypeLabel,
} from "./labels";
import { plainNote } from "./note";
import { drawOperands, LIFELINE_HEAD } from "./sequence";

export type { DiagramObject };

export type ObjectNode = Node<
  { obj: DiagramObject },
  "cls" | "note" | "box" | "lifeline" | "fragment" | "dangling"
>;

/** What the canvas lets its shapes do; without a provider (read-only) the shapes do nothing. */
export type CanvasEdit = {
  /** The node whose name is being edited in place. */
  renaming: string | null;
  startRename: (node: string) => void;
  /** End an in-place rename: `typed` null = cancelled. */
  endRename: (node: string, typed: string | null) => void;
  /** An attribute row was clicked. */
  pickAttribute: (attribute: string) => void;
  /** A toolbox tool is in use: no connect handle then. */
  toolInUse: boolean;
  /** The connect handle of a node was pressed. */
  startLink: (node: string, e: ReactPointerEvent) => void;
  /** A resize handle of a node was pressed. */
  startResize: (node: string, handle: HandleDir, e: ReactPointerEvent) => void;
  /** The "+N" badge of a node was clicked. */
  showRelated: (node: string) => void;
};

export const CanvasEditContext = createContext<CanvasEdit | null>(null);

/** The name as an input over the header: Enter or leaving it commits, Esc cancels. */
function RenameInput({ node, name }: { node: string; name: string }) {
  const edit = useContext(CanvasEditContext);
  const done = useRef(false);
  const end = (typed: string | null) => {
    if (done.current) return;
    done.current = true;
    edit?.endRename(node, typed);
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    e.stopPropagation();
    if (e.key === "Enter") end(e.currentTarget.value);
    else if (e.key === "Escape") end(null);
  };
  return (
    <input
      className="dg-rename nodrag nopan"
      aria-label="Name on diagram"
      defaultValue={name}
      // biome-ignore lint/a11y/noAutofocus: the user asked to edit this name by double-clicking it
      autoFocus
      onFocus={(e) => e.currentTarget.select()}
      onKeyDown={onKey}
      onBlur={(e) => end(e.currentTarget.value)}
    />
  );
}

export const rectAttr = (obj: DiagramObject) => obj.rect.join(",");

/** Edges need a handle on each end; the edge itself computes where it meets the border. */
function Anchors() {
  return (
    <>
      <Handle type="target" position={Position.Top} className="dg-anchor" isConnectable={false} />
      <Handle type="source" position={Position.Top} className="dg-anchor" isConnectable={false} />
    </>
  );
}

/** "+N": connectors to elements not on the diagram; a click lists them in the properties pane. */
function Badge({ node, count }: { node: string; count: number }) {
  const edit = useContext(CanvasEditContext);
  if (count <= 0) return null;
  const title = `${count} connector(s) to elements not on this diagram`;
  if (!edit) {
    return (
      <span className="dg-badge" title={title}>
        +{count}
      </span>
    );
  }
  return (
    <button
      type="button"
      className="dg-badge nodrag nopan"
      title={`${title} – click to list`}
      onClick={(e) => {
        e.stopPropagation();
        edit.showRelated(node);
      }}
    >
      +{count}
    </button>
  );
}

/** The → handle on the right edge of a selected shape: drag it onto another shape to connect. */
function LinkHandle({ node, selected }: { node: string; selected: boolean }) {
  const edit = useContext(CanvasEditContext);
  // the same size on screen at any zoom (never smaller than drawn at 100 %)
  const zoom = useStore((s) => s.transform[2]);
  if (!edit || !selected || edit.toolInUse) return null;
  return (
    <span
      className="dg-handle nodrag nopan"
      style={zoom < 1 ? { transform: `scale(${1 / zoom})` } : undefined}
      title="Drag to another element: association (Shift = generalization)"
      role="img"
      aria-label="Connect"
      onPointerDown={(e) => {
        e.stopPropagation();
        e.preventDefault();
        edit.startLink(node, e);
      }}
    >
      <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
        <path d="M2 8h10M8 3.5 12.5 8 8 12.5" />
      </svg>
    </span>
  );
}

/** Resize handles on the corners and edges of a selected shape; a drag on one resizes it (Esc cancels). */
function ResizeHandles({ node, selected }: { node: string; selected: boolean }) {
  const edit = useContext(CanvasEditContext);
  // the same size on screen at any zoom (never smaller than drawn at 100 %)
  const zoom = useStore((s) => s.transform[2]);
  if (!edit || !selected || edit.toolInUse || edit.renaming === node) return null;
  const scale = zoom < 1 ? 1 / zoom : 1;
  return (
    <>
      {HANDLES.map((h) => (
        <span
          key={h}
          className={`dg-resize dg-resize-${h} nodrag nopan`}
          style={{ "--dg-resize-scale": scale } as CSSProperties}
          data-handle={h}
          role="img"
          aria-label={`Resize ${h}`}
          onPointerDown={(e) => {
            e.stopPropagation();
            e.preventDefault();
            edit.startResize(node, h, e);
          }}
        />
      ))}
    </>
  );
}

/** One compartment as the server SVG draws it: its heading, then its rows. */
function CompartmentView({ c }: { c: Compartment }) {
  const edit = useContext(CanvasEditContext);
  const picked = useUi((s) => (s.selection?.kind === "attribute" ? s.selection.guid : null));
  return (
    <div className={`dg-comp dg-comp-${c.kind}`}>
      {c.title && <div className="dg-ctitle">{c.title}</div>}
      {c.rows.map((r, i) => {
        if (c.kind === "notes") {
          return (
            // biome-ignore lint/suspicious/noArrayIndexKey: note lines may repeat
            <div key={i} className="dg-nrow">
              {r.text}
            </div>
          );
        }
        const [sign, text] = splitSign(r.text);
        return (
          // biome-ignore lint/a11y/useKeyWithClickEvents lint/a11y/noStaticElementInteractions: a mouse shortcut; the properties pane lists the same attributes
          <div
            key={r.attribute ?? i}
            className={`dg-row${r.attribute && r.attribute === picked ? " selected" : ""}`}
            data-attribute={r.attribute ?? undefined}
            onClick={
              edit && r.attribute
                ? (e) => {
                    e.stopPropagation();
                    edit.pickAttribute(r.attribute as string);
                  }
                : undefined
            }
          >
            <span className="dg-vis">{sign}</span>
            {text}
          </div>
        );
      })}
    </div>
  );
}

export function ClassNode({ id, data, selected }: NodeProps<ObjectNode>) {
  const { obj } = data;
  const edit = useContext(CanvasEditContext);
  const stereo = stereotypeLabel(obj.stereotypes);
  const parts = obj.compartments;
  return (
    <div
      className={`dg-node dg-class${obj.fill ? " ea-fill" : ""}${selected ? " selected" : ""}`}
      style={obj.fill ? { background: obj.fill } : undefined}
      data-guid={obj.element ?? ""}
      data-rect={rectAttr(obj)}
      title={obj.notes ?? undefined}
    >
      <Anchors />
      <div
        className={`dg-head${stereo || obj.parent_name ? "" : " plain"}${obj.parent_name ? " parent" : ""}${parts.length ? "" : " bare"}`}
      >
        {obj.parent_name && <div className="dg-parent">{obj.parent_name}</div>}
        {stereo && <div className="dg-stereo">{stereo}</div>}
        {edit?.renaming === id ? (
          <RenameInput node={id} name={obj.name ?? ""} />
        ) : (
          // biome-ignore lint/a11y/noStaticElementInteractions: double-click to rename, as in EA; the properties pane has the field
          <div
            className="dg-name"
            onDoubleClick={
              edit && obj.element
                ? (e) => {
                    e.stopPropagation();
                    edit.startRename(id);
                  }
                : undefined
            }
          >
            {obj.display_name ?? obj.name}
          </div>
        )}
      </div>
      {parts.length > 0 && (
        <div className="dg-rows">
          {parts.map((c, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: compartments have no id of their own
            <CompartmentView key={i} c={c} />
          ))}
        </div>
      )}
      <Badge node={id} count={obj.off_diagram} />
      <ResizeHandles node={id} selected={selected} />
      <LinkHandle node={id} selected={selected} />
    </div>
  );
}

export function NoteNode({ id, data, selected }: NodeProps<ObjectNode>) {
  const { obj } = data;
  const [l, t, r, b] = obj.rect;
  const w = r - l - 0.5;
  const h = b - t - 0.5;
  const f = 12; // folded corner, as the server SVG draws it
  return (
    <div
      className={`dg-node dg-note${obj.fill ? " ea-fill" : ""}${selected ? " selected" : ""}`}
      data-guid={obj.element ?? ""}
      data-rect={rectAttr(obj)}
    >
      <Anchors />
      <svg className="dg-note-shape" width={r - l} height={b - t} aria-hidden="true">
        <polygon
          className="dg-note-body"
          style={obj.fill ? { fill: obj.fill } : undefined}
          points={`0.5,0.5 ${w - f},0.5 ${w},${f + 0.5} ${w},${h} 0.5,${h}`}
        />
        <polygon
          className="dg-note-fold"
          points={`${w - f},0.5 ${w},${f + 0.5} ${w - f},${f + 0.5}`}
        />
      </svg>
      <div className="dg-note-text">
        {plainNote(obj.notes).map((line, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: note lines may repeat
          <div key={i}>{line}</div>
        ))}
      </div>
      <Badge node={id} count={obj.off_diagram} />
      <ResizeHandles node={id} selected={selected} />
      <LinkHandle node={id} selected={selected} />
    </div>
  );
}

export function DanglingNode({ data, selected }: NodeProps<ObjectNode>) {
  return (
    <div
      className={`dg-node dg-dangling${selected ? " selected" : ""}`}
      data-guid=""
      data-rect={rectAttr(data.obj)}
      title="Object whose element is missing"
    >
      <Anchors />
    </div>
  );
}

/**
 * Any other kind (Part, Component, State, ...): a box in the renderer's fill with its «stereotypes», or its
 * kind in small text, above its name; no compartments; the same handles and menu as a class.
 */
export function BoxNode({ id, data, selected }: NodeProps<ObjectNode>) {
  const { obj } = data;
  const edit = useContext(CanvasEditContext);
  const caption = boxCaption(obj);
  return (
    <div
      className={`dg-node dg-box${obj.fill ? " ea-fill" : ""}${selected ? " selected" : ""}`}
      style={obj.fill ? { background: obj.fill } : undefined}
      data-guid={obj.element ?? ""}
      data-rect={rectAttr(obj)}
      data-kind={obj.kind}
      title={obj.notes ?? obj.kind}
    >
      <Anchors />
      <div className="dg-head bare">
        <div className={caption.kind ? "dg-kind" : "dg-stereo"}>{caption.text}</div>
        {edit?.renaming === id ? (
          <RenameInput node={id} name={obj.name ?? ""} />
        ) : (
          // biome-ignore lint/a11y/noStaticElementInteractions: double-click to rename, as in EA; the properties pane has the field
          <div
            className="dg-name"
            onDoubleClick={
              edit && obj.element
                ? (e) => {
                    e.stopPropagation();
                    edit.startRename(id);
                  }
                : undefined
            }
          >
            {obj.display_name ?? obj.name}
          </div>
        )}
      </div>
      <Badge node={id} count={obj.off_diagram} />
      <ResizeHandles node={id} selected={selected} />
      <LinkHandle node={id} selected={selected} />
    </div>
  );
}

/** The name, double-click to rename it in place (as in EA); `shown` is the text drawn there. */
function RenameableName({
  id,
  obj,
  className,
}: {
  id: string;
  obj: DiagramObject;
  className: string;
}) {
  const edit = useContext(CanvasEditContext);
  if (edit?.renaming === id) return <RenameInput node={id} name={obj.name ?? ""} />;
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: double-click to rename, as in EA; the properties pane has the field
    <div
      className={className}
      onDoubleClick={
        edit && obj.element
          ? (e) => {
              e.stopPropagation();
              edit.startRename(id);
            }
          : undefined
      }
    >
      {obj.display_name ?? obj.name}
    </div>
  );
}

/**
 * A sequence diagram's lifeline, as the server renderer draws it: a head box with the role (and classifier), then
 * a dashed line down the middle to the bottom of its rect. Only the head and the line take the pointer.
 */
export function LifelineNode({ id, data, selected, height }: NodeProps<ObjectNode>) {
  const { obj } = data;
  const head = Math.min(LIFELINE_HEAD, height ?? obj.rect[3] - obj.rect[1]);
  return (
    <div
      className={`dg-node dg-lifeline${selected ? " selected" : ""}`}
      data-guid={obj.element ?? ""}
      data-rect={rectAttr(obj)}
      data-kind={obj.kind}
      title={obj.notes ?? obj.kind}
    >
      <Anchors />
      <div
        className={`dg-lifeline-head${obj.fill ? " ea-fill" : ""}`}
        style={{ height: head, ...(obj.fill ? { background: obj.fill } : {}) }}
      >
        <RenameableName id={id} obj={obj} className="dg-name dg-lifeline-name" />
      </div>
      <svg className="dg-lifeline-line" aria-hidden="true">
        <line className="dg-lifeline-hit" x1="50%" y1={head} x2="50%" y2="100%" />
        <line className="dg-lifeline-dash" x1="50%" y1={head} x2="50%" y2="100%" />
      </svg>
      <Badge node={id} count={obj.off_diagram} />
      <ResizeHandles node={id} selected={selected} />
    </div>
  );
}

/**
 * A combined fragment (alt, opt, loop, ...), as the server renderer draws it: an unfilled frame with its operator
 * and name in a tab at the top left. Only the frame's edge and the tab take the pointer, so what is inside stays
 * reachable.
 */
export function FragmentNode({ id, data, selected }: NodeProps<ObjectNode>) {
  const { obj } = data;
  return (
    <div
      className={`dg-node dg-fragment${selected ? " selected" : ""}`}
      data-guid={obj.element ?? ""}
      data-rect={rectAttr(obj)}
      data-kind={obj.kind}
      title={obj.notes ?? obj.kind}
    >
      <Anchors />
      <svg className="dg-fragment-frame" aria-hidden="true">
        <rect className="dg-fragment-hit" x="0" y="0" width="100%" height="100%" />
        <rect className="dg-fragment-edge" x="0.5" y="0.5" width="100%" height="100%" />
        {drawOperands(obj.operands ?? []).map((o) => (
          <g key={o.guid} className="dg-operand">
            {o.divider && (
              <line className="dg-operand-divider" x1="0" x2="100%" y1={o.top} y2={o.top} />
            )}
            {o.label && (
              <text className="dg-operand-guard" x="5" y={o.textY}>
                {o.label}
              </text>
            )}
          </g>
        ))}
      </svg>
      <div className="dg-fragment-tab">
        <RenameableName id={id} obj={obj} className="dg-name dg-fragment-name" />
      </div>
      <Badge node={id} count={obj.off_diagram} />
      <ResizeHandles node={id} selected={selected} />
    </div>
  );
}

export const nodeTypes = {
  cls: ClassNode,
  note: NoteNode,
  box: BoxNode,
  lifeline: LifelineNode,
  fragment: FragmentNode,
  dangling: DanglingNode,
};

const NODE_TYPES = {
  class: "cls",
  note: "note",
  box: "box",
  lifeline: "lifeline",
  fragment: "fragment",
} as const;

/** The node for an object: the shape the server picked for its kind (a missing element: dangling). */
export const nodeType = (obj: DiagramObject): ObjectNode["type"] =>
  obj.element === null ? "dangling" : NODE_TYPES[obj.shape];
