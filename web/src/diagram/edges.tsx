import { BaseEdge, type Edge, type EdgeProps } from "@xyflow/react";
import type { DrawnLine } from "./bundle";
import { lineStyle } from "./labels";

export type Rect = readonly [number, number, number, number];

export type LineEdge = Edge<
  {
    line: DrawnLine;
    /** The ends' rects in the line's direction (source, target). */
    a: Rect;
    b: Rect;
    /** Sideways bend in px, for connectors of one pair drawn separately. */
    bend: number;
  },
  "line"
>;

type P = [number, number];

const centre = ([l, t, r, b]: Rect): P => [(l + r) / 2, (t + b) / 2];

/** Where the ray from the rect's centre towards `p` leaves the rect. */
export function clip(rect: Rect, p: P): P {
  const [cx, cy] = centre(rect);
  const dx = p[0] - cx;
  const dy = p[1] - cy;
  if (dx === 0 && dy === 0) return [cx, cy];
  const hw = (rect[2] - rect[0]) / 2;
  const hh = (rect[3] - rect[1]) / 2;
  const s = Math.min(dx ? hw / Math.abs(dx) : Infinity, dy ? hh / Math.abs(dy) : Infinity);
  return [cx + dx * s, cy + dy * s];
}

/** Path, plus where a count label (middle) and a role label (near the target) go. */
function geometry(a: Rect, b: Rect, bend: number, self: boolean) {
  if (self) {
    const [, t, r, bottom] = a;
    const y = t + (bottom - t) * 0.3;
    const x = r - (r - a[0]) * 0.3;
    const k = 30 + Math.abs(bend);
    return {
      d: `M ${r},${y} C ${r + k},${y} ${x},${t - k} ${x},${t}`,
      mid: [r + k * 0.6, t - k * 0.6] as P,
      role: [x + 6, t - 8] as P,
    };
  }
  const ca = centre(a);
  const cb = centre(b);
  if (bend === 0) {
    const s = clip(a, cb);
    const e = clip(b, ca);
    const at = (k: number): P => [s[0] + (e[0] - s[0]) * k, s[1] + (e[1] - s[1]) * k];
    return { d: `M ${s[0]},${s[1]} L ${e[0]},${e[1]}`, mid: at(0.5), role: at(0.85) };
  }
  const len = Math.hypot(cb[0] - ca[0], cb[1] - ca[1]) || 1;
  const n: P = [-(cb[1] - ca[1]) / len, (cb[0] - ca[0]) / len];
  // a quadratic's middle sits halfway to its control point
  const c: P = [(ca[0] + cb[0]) / 2 + n[0] * bend * 2, (ca[1] + cb[1]) / 2 + n[1] * bend * 2];
  const s = clip(a, c);
  const e = clip(b, c);
  const at = (k: number): P => [
    (1 - k) ** 2 * s[0] + 2 * (1 - k) * k * c[0] + k ** 2 * e[0],
    (1 - k) ** 2 * s[1] + 2 * (1 - k) * k * c[1] + k ** 2 * e[1],
  ];
  // separate lines fan out most in the middle: their role labels go there
  return { d: `M ${s[0]},${s[1]} Q ${c[0]},${c[1]} ${e[0]},${e[1]}`, mid: at(0.5), role: at(0.5) };
}

type MarkerKind = "open" | "open-start" | "triangle";

/** A marker's id; selected lines use a variant painted in the selection colour. */
export const markerId = (kind: MarkerKind, selected: boolean) =>
  `ea-arrow-${kind}${selected ? "-sel" : ""}`;

/** The server SVG's markers: an open arrow (16x11) and a hollow triangle (16x14). */
function MarkerSet({ selected }: { selected: boolean }) {
  const sel = selected ? " sel" : "";
  return (
    <>
      {(["open", "open-start"] as const).map((kind) => (
        <marker
          key={kind}
          id={markerId(kind, selected)}
          markerWidth="16"
          markerHeight="11"
          refX="15"
          refY="5.5"
          orient={kind === "open" ? "auto" : "auto-start-reverse"}
          markerUnits="userSpaceOnUse"
        >
          <polyline className={`dg-marker-open${sel}`} points="0,0 15,5.5 0,11" />
        </marker>
      ))}
      <marker
        id={markerId("triangle", selected)}
        markerWidth="16"
        markerHeight="14"
        refX="15"
        refY="7"
        orient="auto"
        markerUnits="userSpaceOnUse"
      >
        <polygon className={`dg-marker-gen${sel}`} points="0,0 15,7 0,14" />
      </marker>
    </>
  );
}

/** Marker definitions the edges reference; rendered once per canvas. */
export function Markers() {
  return (
    <svg className="dg-defs" aria-hidden="true">
      <defs>
        <MarkerSet selected={false} />
        <MarkerSet selected={true} />
      </defs>
    </svg>
  );
}

export function LineEdgeView({ id, data, selected, source, target }: EdgeProps<LineEdge>) {
  if (!data) return null;
  const { line, a, b, bend } = data;
  const g = geometry(a, b, bend, source === target);
  const look = lineStyle(line.type, line.direction);
  const kind = line.type === "NoteLink" ? "note" : look.end === "triangle" ? "gen" : "plain";
  const pick = !!selected;
  const end = look.end ? `url(#${markerId(look.end, pick)})` : undefined;
  const start = look.start ? `url(#${markerId("open-start", pick)})` : undefined;
  const count = line.connectors.length > 1;
  const [lx, ly] = count ? g.mid : g.role;
  return (
    <g
      className={`dg-line dg-${kind}${selected ? " selected" : ""}`}
      data-connectors={line.connectors.join(",")}
      data-id={id}
    >
      <BaseEdge
        path={g.d}
        markerStart={start}
        markerEnd={end}
        style={look.dash ? { strokeDasharray: look.dash } : undefined}
        interactionWidth={10}
      />
      {line.midTop && (
        <text className="dg-line-mid" x={g.mid[0]} y={g.mid[1] - 4} textAnchor="middle">
          {line.midTop}
        </text>
      )}
      {line.midBottom && (
        <text className="dg-line-mid" x={g.mid[0]} y={g.mid[1] + 13} textAnchor="middle">
          {line.midBottom}
        </text>
      )}
      {line.label && (
        <text
          className={count ? "dg-line-count" : "dg-line-role"}
          x={lx}
          y={ly - 4}
          textAnchor="middle"
        >
          {count ? line.label : `+${line.label}`}
        </text>
      )}
    </g>
  );
}

export const edgeTypes = { line: LineEdgeView };
