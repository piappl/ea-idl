import type { DiagramView } from "../api/client";
import { MIXED } from "./bundle";

export type DiagramObject = DiagramView["objects"][number];
type Attr = DiagramObject["attributes"][number];

const short = (name: string) => {
  const i = name.lastIndexOf("::");
  return i < 0 ? name : name.slice(i + 2);
};

/** `«DataElement,idlStruct»` from (FQ) names, as EA and the server SVG write it. */
export const stereotypeLabel = (names: string[]) =>
  names.length ? `«${names.map(short).join(",")}»` : "";

/** `name: type [lower..upper]`; multiplicity left out for 1..1 (and when unset). */
export const attributeLabel = (a: Attr) => {
  const one = (a.lower ?? "1") === "1" && (a.upper ?? "1") === "1";
  const mult = one ? "" : ` [${a.lower ?? ""}..${a.upper ?? ""}]`;
  return `${a.name ?? ""}${a.type ? `: ${a.type}` : ""}${mult}`;
};

/** EA's class compartment is alphabetic (case-insensitive), whatever the stored positions. */
export const compartmentOrder = (attrs: Attr[]) =>
  [...attrs].sort((x, y) => {
    const a = x.name ?? "";
    const b = y.name ?? "";
    const ci = a.toLowerCase().localeCompare(b.toLowerCase());
    return ci || (a < b ? -1 : a > b ? 1 : 0);
  });

export type LineStyle = {
  start: "open" | null;
  end: "open" | "triangle" | null;
  /** SVG dash array, or null for a solid line. */
  dash: string | null;
};

const DASHED = new Set(["Usage", "Dependency", "Abstraction", "Realisation", "Realization"]);
const TRIANGLE = new Set(["Generalization", "Realisation", "Realization"]);

/**
 * Arrowheads and dashing as the server renderer draws them: generalizations and realisations get a
 * hollow triangle at the target, dependencies an open arrow, note links a dashed line, and the rest
 * (associations…) open arrows by EA's direction; "Unspecified" has none, and neither has
 * a bundle whose connectors point different ways (`MIXED`).
 */
export function lineStyle(type: string, direction: string | null | undefined): LineStyle {
  if (type === "NoteLink") return { start: null, end: null, dash: "4 3" };
  const dash = DASHED.has(type) ? "5 3" : null;
  if (direction === MIXED) return { start: null, end: null, dash };
  if (TRIANGLE.has(type)) return { start: null, end: "triangle", dash };
  if (dash) return { start: null, end: "open", dash };
  const both = direction === "Bi-Directional";
  return {
    start: both || direction === "Destination -> Source" ? "open" : null,
    end: both || direction === "Source -> Destination" ? "open" : null,
    dash,
  };
}
