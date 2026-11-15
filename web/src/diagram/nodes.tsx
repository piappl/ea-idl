import { Handle, type Node, type NodeProps, Position } from "@xyflow/react";
import { type Compartment, type DiagramObject, splitSign, stereotypeLabel } from "./labels";
import { plainNote } from "./note";

export type { DiagramObject };

export type ObjectNode = Node<{ obj: DiagramObject }, "cls" | "note" | "dangling">;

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

function Badge({ count }: { count: number }) {
  if (count <= 0) return null;
  return (
    <span className="dg-badge" title={`${count} connector(s) to elements not on this diagram`}>
      +{count}
    </span>
  );
}

/** One compartment as the server SVG draws it: its heading, then its rows. */
function CompartmentView({ c }: { c: Compartment }) {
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
          <div key={r.attribute ?? i} className="dg-row" data-attribute={r.attribute ?? undefined}>
            <span className="dg-vis">{sign}</span>
            {text}
          </div>
        );
      })}
    </div>
  );
}

export function ClassNode({ data, selected }: NodeProps<ObjectNode>) {
  const { obj } = data;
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
        <div className="dg-name">{obj.display_name ?? obj.name}</div>
      </div>
      {parts.length > 0 && (
        <div className="dg-rows">
          {parts.map((c, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: compartments have no id of their own
            <CompartmentView key={i} c={c} />
          ))}
        </div>
      )}
      <Badge count={obj.off_diagram} />
    </div>
  );
}

export function NoteNode({ data, selected }: NodeProps<ObjectNode>) {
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
      <Badge count={obj.off_diagram} />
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

export const nodeTypes = { cls: ClassNode, note: NoteNode, dangling: DanglingNode };

export const nodeType = (obj: DiagramObject): ObjectNode["type"] =>
  obj.element === null ? "dangling" : obj.kind === "Note" ? "note" : "cls";
