import { Handle, type Node, type NodeProps, Position } from "@xyflow/react";
import { attributeLabel, compartmentOrder, type DiagramObject, stereotypeLabel } from "./labels";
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

export function ClassNode({ data, selected }: NodeProps<ObjectNode>) {
  const { obj } = data;
  const stereo = stereotypeLabel(obj.stereotypes);
  const rows = obj.literals.length
    ? obj.literals.map((l, i) => ({ key: `l${i}`, vis: "", text: l }))
    : compartmentOrder(obj.attributes).map((a) => ({
        key: a.guid,
        vis: "+",
        text: attributeLabel(a),
      }));
  return (
    <div
      className={`dg-node dg-class${obj.fill ? " ea-fill" : ""}${selected ? " selected" : ""}`}
      style={obj.fill ? { background: obj.fill } : undefined}
      data-guid={obj.element ?? ""}
      data-rect={rectAttr(obj)}
      title={obj.notes ?? undefined}
    >
      <Anchors />
      <div className={`dg-head${stereo ? "" : " plain"}${rows.length ? "" : " bare"}`}>
        {stereo && <div className="dg-stereo">{stereo}</div>}
        <div className="dg-name">{obj.display_name ?? obj.name}</div>
      </div>
      {rows.length > 0 && (
        <div className="dg-rows">
          {rows.map((r) => (
            <div key={r.key} className="dg-row">
              <span className="dg-vis">{r.vis}</span>
              {r.text}
            </div>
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
  obj.element === null ? "dangling" : obj.kind === "Note" || obj.kind === "Text" ? "note" : "cls";
