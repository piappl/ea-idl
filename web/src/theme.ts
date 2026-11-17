import { create } from "zustand";

/** The theme the person picked: "auto" follows the system's light or dark setting. */
export type ThemeChoice = "auto" | "light" | "dark";
export type Theme = "light" | "dark";

const KEY = "eaedit.theme";
const ORDER: ThemeChoice[] = ["auto", "light", "dark"];

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export const resolveTheme = (choice: ThemeChoice, systemDark: boolean): Theme =>
  choice === "auto" ? (systemDark ? "dark" : "light") : choice;

export const nextChoice = (choice: ThemeChoice): ThemeChoice =>
  ORDER[(ORDER.indexOf(choice) + 1) % ORDER.length];

/** The stored choice; "auto" when none, an unknown value, or storage blocked. */
export function readChoice(store: Store | null): ThemeChoice {
  try {
    const v = store?.getItem(KEY);
    return v === "light" || v === "dark" ? v : "auto";
  } catch {
    return "auto";
  }
}

/** Remember the choice (auto is the default, so it is removed); blocked storage only loses the memory. */
export function writeChoice(store: Store | null, choice: ThemeChoice): void {
  try {
    if (choice === "auto") store?.removeItem(KEY);
    else store?.setItem(KEY, choice);
  } catch {
    // the choice still applies to this page
  }
}

const storage = (): Store | null => {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
};

const query = () =>
  typeof window !== "undefined" ? window.matchMedia?.("(prefers-color-scheme: dark)") : undefined;

type ThemeState = { choice: ThemeChoice; theme: Theme; setChoice: (c: ThemeChoice) => void };

/** The theme in use: the page's `data-theme` (which the CSS reads) and the editors' theme follow it. */
export const useTheme = create<ThemeState>((set) => {
  const choice = typeof window !== "undefined" ? readChoice(storage()) : "auto";
  return {
    choice,
    theme: resolveTheme(choice, query()?.matches ?? false),
    setChoice: (c) => {
      writeChoice(storage(), c);
      set({ choice: c, theme: resolveTheme(c, query()?.matches ?? false) });
    },
  };
});

/** Bind the store to the page: set `data-theme` now and on every change, and follow the system while on auto. */
export function startTheme(): void {
  const apply = (t: Theme) => {
    document.documentElement.dataset.theme = t;
  };
  apply(useTheme.getState().theme);
  useTheme.subscribe((s) => apply(s.theme));
  query()?.addEventListener?.("change", (e) => {
    const { choice } = useTheme.getState();
    useTheme.setState({ theme: resolveTheme(choice, e.matches) });
  });
}

/** Monaco's theme for the theme in use. */
export const useEditorTheme = () => useTheme((s) => (s.theme === "dark" ? "vs-dark" : "vs"));
