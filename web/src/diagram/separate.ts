import { create } from "zustand";

/**
 * Per diagram, the bundle pair keys (`type|a|b`, see `pairKey`) drawn as separate lines.
 * Session-only for now; persisting it per diagram comes with editing.
 */
type Separate = {
  byDiagram: Record<string, string[]>;
  toggle: (diagram: string, pair: string) => void;
};

export const useSeparate = create<Separate>((set) => ({
  byDiagram: {},
  toggle: (diagram, pair) =>
    set((s) => {
      const keys = s.byDiagram[diagram] ?? [];
      const next = keys.includes(pair) ? keys.filter((k) => k !== pair) : [...keys, pair];
      return { byDiagram: { ...s.byDiagram, [diagram]: next } };
    }),
}));
