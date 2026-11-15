import { create } from "zustand";

export type Selection = { guid: string; kind: string };

type Ui = {
  model: string | null;
  selection: Selection | null;
  openDiagrams: string[];
  activeDiagram: string | null;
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
  setModel: (model) =>
    set((s) =>
      s.model === model ? s : { model, selection: null, openDiagrams: [], activeDiagram: null },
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
