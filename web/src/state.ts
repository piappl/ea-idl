import { create } from "zustand";

/**
 * What the properties pane shows. A line picked on a diagram also carries that diagram and,
 * when several connectors of one type join the same pair, the pair key (see `pairKey`);
 * `kind: "bundle"` has `guid` = the drawn line's id (see `bundleId` / `bundleConnectors`).
 */
export type Selection = {
  guid: string;
  kind: string;
  diagram?: string;
  pair?: string;
  /** The placement (DUID) picked on the diagram, for an element placed there more than once. */
  placement?: string;
  /** Where the properties pane puts the user once it shows the item: the name field, the note text, or the
   * "Related, not on this diagram" list. */
  focus?: "name" | "text" | "related";
};

type Ui = {
  model: string | null;
  selection: Selection | null;
  openDiagrams: string[];
  activeDiagram: string | null;
  /** The model changed on disk under the session (a `stale` event); cleared on the next non-stale event. */
  stale: boolean;
  /** A transient status-bar message. */
  notice: string | null;
  setStale: (stale: boolean) => void;
  setNotice: (notice: string | null) => void;
  setModel: (model: string) => void;
  select: (sel: Selection | null) => void;
  openDiagram: (guid: string) => void;
  closeDiagram: (guid: string) => void;
  activateDiagram: (guid: string | null) => void;
};

export const useUi = create<Ui>((set) => ({
  model: null,
  selection: null,
  openDiagrams: [],
  activeDiagram: null,
  stale: false,
  notice: null,
  setStale: (stale) => set({ stale }),
  setNotice: (notice) => set({ notice }),
  setModel: (model) =>
    set((s) =>
      s.model === model
        ? s
        : { model, selection: null, openDiagrams: [], activeDiagram: null, stale: false },
    ),
  select: (selection) => set({ selection }),
  openDiagram: (guid) =>
    set((s) => ({
      openDiagrams: s.openDiagrams.includes(guid) ? s.openDiagrams : [...s.openDiagrams, guid],
      activeDiagram: guid,
    })),
  closeDiagram: (guid) =>
    set((s) => {
      const i = s.openDiagrams.indexOf(guid);
      if (i < 0) return s;
      const openDiagrams = s.openDiagrams.filter((g) => g !== guid);
      const activeDiagram =
        s.activeDiagram === guid
          ? (openDiagrams[Math.min(i, openDiagrams.length - 1)] ?? null)
          : s.activeDiagram;
      return { openDiagrams, activeDiagram };
    }),
  activateDiagram: (activeDiagram) => set({ activeDiagram }),
}));
