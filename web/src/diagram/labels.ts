import type { DiagramView } from "../api/client";

export type DiagramObject = DiagramView["objects"][number];
export type Compartment = DiagramObject["compartments"][number];
export type EndKind = DiagramView["lines"][number]["source_end"]["kind"];

const short = (name: string) => {
  const i = name.lastIndexOf("::");
  return i < 0 ? name : name.slice(i + 2);
};

/** `«DataElement,idlStruct»` from (FQ) names, as EA and the server SVG write it. */
export const stereotypeLabel = (names: string[]) =>
  names.length ? `«${names.map(short).join(",")}»` : "";

/**
 * An attribute row as the server writes it (`+ name: type`): the visibility sign, drawn in its own
 * column like the server SVG, and the rest.
 */
export const splitSign = (text: string): [string, string] => [text.slice(0, 1), text.slice(2)];

/** The lines a requirement writes above its name: the «requirement» keyword, then its «stereotypes». */
export const requirementHead = (obj: Pick<DiagramObject, "stereotypes">) => {
  const stereo = stereotypeLabel(obj.stereotypes);
  return stereo ? ["«requirement»", stereo] : ["«requirement»"];
};

/**
 * The line a generic box writes above its name: its «stereotypes», else its kind (`kind`: drawn small).
 */
export const boxCaption = (obj: Pick<DiagramObject, "kind" | "stereotypes">) => {
  const stereo = stereotypeLabel(obj.stereotypes);
  return stereo ? { text: stereo, kind: false } : { text: obj.kind, kind: true };
};
