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
  /** EA's direction of the (first) connector, for its arrowheads. */
  direction: string | null;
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
    drawn.push({
      id: `b:${connectors.join(",")}`,
      type: group[0].type,
      source: group[0].source,
      target: group[0].target,
      connectors,
      label: `×${group.length}`,
      direction: group[0].direction ?? null,
    });
  }
  return drawn;
}
