import { BaseEdge, type Edge, type EdgeProps } from "@xyflow/react";
import type { DrawnLine } from "./bundle";
import type { EndKind } from "./labels";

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

type Drawn = Exclude<EndKind, "none">;
type Side = "start" | "end";

/** A marker's id; selected lines use a variant painted in the selection colour. */
export const markerId = (kind: Drawn, side: Side, selected: boolean) =>
  `ea-${kind}-${side}${selected ? "-sel" : ""}`;

/**
 * The server SVG's markers, tip on the line's end: an open arrow (16x11), a filled arrow (16x12, a
 * control flow's), a hollow triangle (16x14), a hollow or filled diamond (16x12). The start variants are turned round.
 */
const SHAPES: Record<
  Drawn,
  { w: number; h: number; tip: number; cls: string; el: "polyline" | "polygon"; points: string }
> = {
  arrow: {
    w: 16,
    h: 11,
    tip: 15,
    cls: "dg-marker-open",
    el: "polyline",
    points: "0,0 15,5.5 0,11",
  },
  "filled-arrow": {
    w: 16,
    h: 12,
    tip: 16,
    cls: "dg-marker-filled",
    el: "polygon",
    points: "0,0 16,6 0,12",
  },
  triangle: { w: 16, h: 14, tip: 15, cls: "dg-marker-gen", el: "polygon", points: "0,0 15,7 0,14" },
  diamond: {
    w: 18,
    h: 12,
    tip: 16,
    cls: "dg-marker-gen",
    el: "polygon",
    points: "0,6 8,0 16,6 8,12",
  },
  "filled-diamond": {
    w: 18,
    h: 12,
    tip: 16,
    cls: "dg-marker-filled",
    el: "polygon",
    points: "0,6 8,0 16,6 8,12",
  },
};

function MarkerSet({ selected }: { selected: boolean }) {
  const sel = selected ? " sel" : "";
  return (
    <>
      {(Object.keys(SHAPES) as Drawn[]).flatMap((kind) =>
        (["start", "end"] as const).map((side) => {
          const s = SHAPES[kind];
          const Shape = s.el;
          return (
            <marker
              key={`${kind}-${side}`}
              id={markerId(kind, side, selected)}
              markerWidth={s.w}
              markerHeight={s.h}
              refX={s.tip}
              refY={s.h / 2}
              orient={side === "end" ? "auto" : "auto-start-reverse"}
              markerUnits="userSpaceOnUse"
            >
              <Shape className={`${s.cls}${sel}`} points={s.points} />
            </marker>
          );
        }),
      )}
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

const marker = (kind: EndKind, side: Side, selected: boolean) =>
  kind === "none" ? undefined : `url(#${markerId(kind, side, selected)})`;

export function LineEdgeView({ id, data, selected, source, target }: EdgeProps<LineEdge>) {
  if (!data) return null;
  const { line, a, b, bend } = data;
  const g = geometry(a, b, bend, source === target);
  const dash = line.dash;
  const kind =
    line.type === "NoteLink" ? "note" : line.ends.target === "triangle" ? "gen" : "plain";
  const pick = !!selected;
  const start = marker(line.ends.source, "start", pick);
  const end = marker(line.ends.target, "end", pick);
  const count = line.connectors.length > 1;
  const [lx, ly] = count ? g.mid : g.role;
  return (
    <g
      className={`dg-line dg-${kind}${selected ? " selected" : ""}`}
      data-connectors={line.connectors.join(",")}
      data-id={id}
    >
      {/* the connector's stereotypes and type as a tooltip (a type the canvas has no marker for is a plain line) */}
      <title>{line.title}</title>
      <BaseEdge
        path={g.d}
        markerStart={start}
        markerEnd={end}
        style={dash ? { strokeDasharray: dash } : undefined}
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
