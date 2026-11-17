import { create } from "zustand";

export type TextScope = "package" | "diagram";

/** A text tab's key: its scope and the package's or diagram's GUID. */
export const textKey = (scope: TextScope, guid: string) => `${scope}:${guid}`;

/** The scope and GUID of a `textKey`. */
export function parseTextKey(key: string): { scope: TextScope; guid: string } {
  const i = key.indexOf(":");
  return { scope: key.slice(0, i) as TextScope, guid: key.slice(i + 1) };
}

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

/**
 * An agent's (MCP) latest edit: its client, and how many items the edit itself touched (`Event.items`): 0 when it
 * took its last edit back, null when no item is counted.
 */
export type AgentEdit = { client: string; count: number | null };

type Ui = {
  model: string | null;
  selection: Selection | null;
  openDiagrams: string[];
  activeDiagram: string | null;
  /** Open text tabs, as `textKey`s (`package:{guid}`, `diagram:{guid}`). */
  openTexts: string[];
  /** The text tab shown over the active diagram; null when a diagram (or the home tab) is shown. */
  activeText: string | null;
  /** The text tabs whose editor holds edits not applied (closing them, or switching models, asks first). */
  editedTexts: string[];
  /** Open diagram tabs showing the server's SVG instead of the canvas (the header's toggle; not saved). */
  svgDiagrams: string[];
  toggleSvg: (guid: string) => void;
  /** The model changed on disk under the session (a `stale` event); cleared on the next non-stale event. */
  stale: boolean;
  /** A transient status-bar message. */
  notice: string | null;
  /** The latest edit an agent (MCP) made, for the top bar's chip; cleared after a few seconds. */
  agent: AgentEdit | null;
  /** Whether this viewer may change the model (`GET /api/me`): false for the read-only review link, whose page
   * offers no edit (no toolbox, no Commit, read-only properties and text); false until the server has said. */
  author: boolean;
  /** The review tab is open, and whether it is the one shown in the centre. */
  reviewOpen: boolean;
  reviewActive: boolean;
  /** GUIDs of the items the change picked on the review screen is about: ringed on the open diagrams. */
  reviewRing: string[];
  /** An item the tree should expand to and scroll to (a link in the properties was followed); null when none. */
  reveal: string | null;
  revealItem: (guid: string | null) => void;
  setAuthor: (author: boolean) => void;
  setStale: (stale: boolean) => void;
  setNotice: (notice: string | null) => void;
  setAgent: (agent: AgentEdit | null) => void;
  setModel: (model: string) => void;
  select: (sel: Selection | null) => void;
  openDiagram: (guid: string) => void;
  closeDiagram: (guid: string) => void;
  activateDiagram: (guid: string | null) => void;
  openText: (scope: TextScope, guid: string) => void;
  closeText: (key: string) => void;
  activateText: (key: string) => void;
  setTextEdited: (key: string, edited: boolean) => void;
  openReview: () => void;
  closeReview: () => void;
  activateReview: () => void;
  setReviewRing: (guids: string[]) => void;
};

export const useUi = create<Ui>((set) => ({
  model: null,
  selection: null,
  openDiagrams: [],
  activeDiagram: null,
  openTexts: [],
  activeText: null,
  editedTexts: [],
  svgDiagrams: [],
  stale: false,
  notice: null,
  agent: null,
  author: false,
  reviewOpen: false,
  reviewActive: false,
  reviewRing: [],
  reveal: null,
  revealItem: (reveal) => set({ reveal }),
  setAuthor: (author) => set({ author }),
  setStale: (stale) => set({ stale }),
  setNotice: (notice) => set({ notice }),
  setAgent: (agent) => set({ agent }),
  setModel: (model) =>
    set((s) =>
      s.model === model
        ? s
        : {
            model,
            selection: null,
            openDiagrams: [],
            activeDiagram: null,
            openTexts: [],
            activeText: null,
            editedTexts: [],
            svgDiagrams: [],
            stale: false,
            reviewRing: [],
            reveal: null,
          },
    ),
  select: (selection) => set({ selection }),
  openDiagram: (guid) =>
    set((s) => ({
      openDiagrams: s.openDiagrams.includes(guid) ? s.openDiagrams : [...s.openDiagrams, guid],
      activeDiagram: guid,
      activeText: null,
      reviewActive: false,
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
      return { openDiagrams, activeDiagram, svgDiagrams: s.svgDiagrams.filter((g) => g !== guid) };
    }),
  toggleSvg: (guid) =>
    set((s) => ({
      svgDiagrams: s.svgDiagrams.includes(guid)
        ? s.svgDiagrams.filter((g) => g !== guid)
        : [...s.svgDiagrams, guid],
    })),
  activateDiagram: (activeDiagram) => set({ activeDiagram, activeText: null, reviewActive: false }),
  openText: (scope, guid) =>
    set((s) => {
      const key = textKey(scope, guid);
      return {
        openTexts: s.openTexts.includes(key) ? s.openTexts : [...s.openTexts, key],
        activeText: key,
        reviewActive: false,
      };
    }),
  closeText: (key) =>
    set((s) => ({
      openTexts: s.openTexts.filter((k) => k !== key),
      activeText: s.activeText === key ? null : s.activeText,
      editedTexts: s.editedTexts.filter((k) => k !== key),
    })),
  activateText: (activeText) => set({ activeText, reviewActive: false }),
  setTextEdited: (key, edited) =>
    set((s) => {
      if (s.editedTexts.includes(key) === edited) return s;
      return {
        editedTexts: edited ? [...s.editedTexts, key] : s.editedTexts.filter((k) => k !== key),
      };
    }),
  openReview: () => set({ reviewOpen: true, reviewActive: true }),
  closeReview: () => set({ reviewOpen: false, reviewActive: false, reviewRing: [] }),
  activateReview: () => set({ reviewActive: true }),
  setReviewRing: (reviewRing) => set({ reviewRing }),
}));
