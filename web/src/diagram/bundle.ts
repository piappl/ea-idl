import type { DiagramView } from "../api/client";

export type DiagramLine = DiagramView["lines"][number];

/** One line as drawn: a single connector, or several of one type between one pair of elements. */
export type DrawnLine = {
  id: string;
  type: string;
  source: string;
  target: string;
  connectors: string[];
  label: string | null;
  /**
   * EA's direction, for the arrowheads, in this line's source to target orientation; for a
   * bundle the one all its connectors share, or `MIXED` when they disagree.
   */
  direction: string | null;
  /** What the server SVG writes at the line's middle (name above, «stereotype» below); none on a bundle. */
  midTop: string | null;
  midBottom: string | null;
};

/** The direction of a bundle whose connectors point different ways: drawn without arrowheads. */
export const MIXED = "Mixed";

const BUNDLE = "b:";

/** The id of a line drawn for several connectors. */
export const bundleId = (connectors: string[]) => `${BUNDLE}${[...connectors].sort().join(",")}`;

/** The connectors behind a bundle id, or null for any other id. */
export const bundleConnectors = (id: string): string[] | null =>
  id.startsWith(BUNDLE) ? id.slice(BUNDLE.length).split(",") : null;

const FLIP: Record<string, string> = {
  "Source -> Destination": "Destination -> Source",
  "Destination -> Source": "Source -> Destination",
};

/** The line's direction as seen from `source` to the other end; unset counts as "Unspecified". */
const directionFrom = (l: DiagramLine, source: string) => {
  const d = l.direction ?? "Unspecified";
  return l.source === source ? d : (FLIP[d] ?? d);
};

/** `type|a|b` with a < b: the same for a line and its reverse. */
export const pairKey = (l: Pick<DiagramLine, "type" | "source" | "target">) => {
  const [a, b] = l.source < l.target ? [l.source, l.target] : [l.target, l.source];
  return `${l.type}|${a}|${b}`;
};

const single = (l: DiagramLine): DrawnLine => ({
  id: l.connector,
  type: l.type,
  source: l.source,
  target: l.target,
  connectors: [l.connector],
  label: l.target_role ?? null,
  direction: l.direction ?? null,
  midTop: l.mid_top ?? null,
  midBottom: l.mid_bottom ?? null,
});

/**
 * Lines of one type between one unordered pair of elements become one line labelled `×N`,
 * unless their pair key is in `separate`: then each connector is drawn on its own, labelled
 * with its target role. Groups keep the order of their first line.
 */
export function bundleLines(lines: DiagramLine[], separate: Set<string>): DrawnLine[] {
  const groups = new Map<string, DiagramLine[]>();
  for (const l of lines) {
    const key = pairKey(l);
    const group = groups.get(key);
    if (group) group.push(l);
    else groups.set(key, [l]);
  }
  const drawn: DrawnLine[] = [];
  for (const [key, group] of groups) {
    if (group.length === 1 || separate.has(key)) {
      drawn.push(...group.map(single));
      continue;
    }
    const connectors = group.map((l) => l.connector).sort();
    const source = group[0].source;
    const directions = new Set(group.map((l) => directionFrom(l, source)));
    drawn.push({
      id: bundleId(connectors),
      type: group[0].type,
      source: group[0].source,
      target: group[0].target,
      connectors,
      label: `×${group.length}`,
      direction: directions.size === 1 ? [...directions][0] : MIXED,
      midTop: null,
      midBottom: null,
    });
  }
  return drawn;
}
