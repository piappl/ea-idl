import type { DiagramView } from "../api/client";
import type { EndKind } from "./labels";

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
   * What the server SVG draws at this line's source and target end; for a bundle the ends all its
   * connectors share in its orientation, or none when they disagree.
   */
  ends: Ends;
  /** What the server SVG writes at the line's middle (name above, «stereotype» below); none on a bundle. */
  midTop: string | null;
  midBottom: string | null;
  /** The SVG dash array the server draws the line with (a bundle: its one type's); null for solid. */
  dash: string | null;
  /** Its tooltip: the type after the stereotypes (a bundle: those of all its connectors, each once). */
  title: string;
};

export type Ends = { source: EndKind; target: EndKind };

/** The ends of a bundle whose connectors disagree: drawn plain. */
export const PLAIN: Ends = { source: "none", target: "none" };

const BUNDLE = "b:";

/** The id of a line drawn for several connectors. */
export const bundleId = (connectors: string[]) => `${BUNDLE}${[...connectors].sort().join(",")}`;

/** The connectors behind a bundle id, or null for any other id. */
export const bundleConnectors = (id: string): string[] | null =>
  id.startsWith(BUNDLE) ? id.slice(BUNDLE.length).split(",") : null;

/** The line's ends as seen from `source` to the other end. */
const endsFrom = (l: DiagramLine, source: string): Ends =>
  l.source === source
    ? { source: l.source_end.kind, target: l.target_end.kind }
    : { source: l.target_end.kind, target: l.source_end.kind };

/** `type|a|b` with a < b: the same for a line and its reverse. */
export const pairKey = (l: Pick<DiagramLine, "type" | "source" | "target">) => {
  const [a, b] = l.source < l.target ? [l.source, l.target] : [l.target, l.source];
  return `${l.type}|${a}|${b}`;
};

/** `«a, b» Type`, or the type alone without stereotypes. */
const lineTitle = (type: string, stereotypes: string[]) => {
  const names = [...new Set(stereotypes)];
  return names.length ? `«${names.join(", ")}» ${type}` : type;
};

const single = (l: DiagramLine): DrawnLine => ({
  id: l.connector,
  type: l.type,
  source: l.source,
  target: l.target,
  connectors: [l.connector],
  label: l.target_role ?? null,
  ends: endsFrom(l, l.source),
  midTop: l.mid_top ?? null,
  midBottom: l.mid_bottom ?? null,
  dash: l.dash ?? null,
  title: lineTitle(l.type, l.stereotypes),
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
    const ends = new Set(group.map((l) => JSON.stringify(endsFrom(l, source))));
    drawn.push({
      id: bundleId(connectors),
      type: group[0].type,
      source: group[0].source,
      target: group[0].target,
      connectors,
      label: `×${group.length}`,
      ends: ends.size === 1 ? endsFrom(group[0], source) : PLAIN,
      midTop: null,
      midBottom: null,
      dash: group[0].dash ?? null,
      title: lineTitle(
        group[0].type,
        group.flatMap((l) => l.stereotypes),
      ),
    });
  }
  return drawn;
}
