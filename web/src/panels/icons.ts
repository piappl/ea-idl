import type { TreeNode } from "../api/client";

export type IconName = TreeNode["icon"];

export type IconStyle = {
  glyph: string;
  label: string;
  /** Light theme background and text colour. */
  bg: string;
  fg: string;
  /** Dark theme variants. */
  dbg: string;
  dfg: string;
};

const CLASS = { bg: "#e6e6e6", fg: "#555", dbg: "#3a3d42", dfg: "#c4c8cf" };

/** One entry per server icon (`TreeNode.icon`); the server decides which one an item gets. */
export const ICONS: Record<IconName, IconStyle> = {
  package: {
    glyph: "▤",
    label: "Package",
    bg: "#e9d9a6",
    fg: "#6a5310",
    dbg: "#4a4023",
    dfg: "#e6d28e",
  },
  diagram: {
    glyph: "◇",
    label: "Diagram",
    bg: "#d6e4ff",
    fg: "#2a4e9c",
    dbg: "#243a63",
    dfg: "#a9c6ff",
  },
  struct: {
    glyph: "S",
    label: "Struct",
    bg: "#ffe9a8",
    fg: "#7a5600",
    dbg: "#4d3d12",
    dfg: "#ffd876",
  },
  enum: { glyph: "E", label: "Enum", bg: "#c9ecd0", fg: "#1d6b33", dbg: "#1f4a2a", dfg: "#8fdca0" },
  typedef: {
    glyph: "T",
    label: "Typedef",
    bg: "#d8def7",
    fg: "#33428a",
    dbg: "#2b3359",
    dfg: "#aab7f0",
  },
  union: {
    glyph: "U",
    label: "Union",
    bg: "#f6d3e5",
    fg: "#8c2a5d",
    dbg: "#4f2540",
    dfg: "#eca3c8",
  },
  map: { glyph: "M", label: "Map", bg: "#cdeef1", fg: "#1f6a72", dbg: "#1d444a", dfg: "#8fd6dd" },
  class: { glyph: "C", label: "Class", ...CLASS },
  note: { glyph: "N", label: "Note", bg: "#fff3a6", fg: "#6d6200", dbg: "#4a4420", dfg: "#f0e07a" },
  interface: { glyph: "I", label: "Interface", ...CLASS },
  enumeration: { glyph: "E", label: "Enumeration", ...CLASS },
  part: { glyph: "P", label: "Part", ...CLASS },
  activity: { glyph: "A", label: "Activity", ...CLASS },
  other: { glyph: "·", label: "Other", ...CLASS },
};

export const iconStyle = (icon: IconName): IconStyle => ICONS[icon] ?? ICONS.other;
