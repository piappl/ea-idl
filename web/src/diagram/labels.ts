import type { DiagramView } from "../api/client";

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
