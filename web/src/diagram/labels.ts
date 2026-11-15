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

const DASHED = new Set(["Usage", "Dependency", "Abstraction", "Realisation", "Realization"]);

/** The SVG dash array the server renderer draws a connector of this type with; null for solid. */
export function lineDash(type: string): string | null {
  if (type === "NoteLink") return "4 3";
  return DASHED.has(type) ? "5 3" : null;
}
