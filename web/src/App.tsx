import {
  type DockviewApi,
  DockviewReact,
  type DockviewReadyEvent,
  type IDockviewHeaderActionsProps,
  type IDockviewPanelHeaderProps,
  type IDockviewPanelProps,
} from "dockview-react";
import "dockview-react/dist/styles/dockview.css";
import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useRef } from "react";
import { getDiagram, getItem, getMe } from "./api/client";
import { useLiveEvents, useUndoKey } from "./api/live";
import { DiagramList } from "./panels/DiagramList";
import { PanelBoundary } from "./panels/PanelBoundary";
import { Properties } from "./panels/Properties";
import { StatusBar } from "./panels/StatusBar";
import { TopBar } from "./panels/TopBar";
import { Tree } from "./panels/Tree";
import { parseTextKey, type TextScope, textKey, useUi } from "./state";
import { guardUnload } from "./text/unload";

// The canvas (React Flow) loads with the first diagram opened, keeping it out of the initial chunk.
const DiagramPanel = lazy(() =>
  import("./diagram/DiagramPanel").then((m) => ({ default: m.DiagramPanel })),
);

function LazyDiagram(props: IDockviewPanelProps<{ guid: string }>) {
  return (
    <PanelBoundary>
      <Suspense fallback={<div className="panel pad muted">Loading...</div>}>
        <DiagramPanel {...props} />
      </Suspense>
    </PanelBoundary>
  );
}

// The text views (with Monaco, the editor) load with the first text opened: a chunk of their own.
const TextPanel = lazy(() => import("./text/TextPanel").then((m) => ({ default: m.TextPanel })));

/** A text tab: titled "<name> · text" once the package's or diagram's name is known. */
function LazyText({ api, params }: IDockviewPanelProps<{ scope: TextScope; guid: string }>) {
  const model = useUi((s) => s.model);
  const title = useTextTitle(params.guid);
  useEffect(() => api.setTitle(title), [api, title]);
  if (model === null) return null;
  return (
    <PanelBoundary>
      <Suspense fallback={<div className="panel pad muted">Loading the editor...</div>}>
        <TextPanel scope={params.scope} guid={params.guid} />
      </Suspense>
    </PanelBoundary>
  );
}

// The review (with its before/after canvases) loads when first opened: a chunk of its own.
const ReviewPanel = lazy(() =>
  import("./review/ReviewPanel").then((m) => ({ default: m.ReviewPanel })),
);

function LazyReview(props: IDockviewPanelProps) {
  return (
    <PanelBoundary>
      <Suspense fallback={<div className="panel pad muted">Loading...</div>}>
        <ReviewPanel {...props} />
      </Suspense>
    </PanelBoundary>
  );
}

const HOME = "home";
const REVIEW = "review";
const diagramPanelId = (guid: string) => `diagram:${guid}`;
const TEXT = "text:";
const textPanelId = (key: string) => `${TEXT}${key}`;

/** The centre group's header actions: the shown diagram's text, and the server SVG in place of the canvas. */
function CentreActions({ activePanel }: IDockviewHeaderActionsProps) {
  const openText = useUi((s) => s.openText);
  const author = useUi((s) => s.author);
  const id = activePanel?.id;
  const guid = id?.startsWith("diagram:") ? id.slice("diagram:".length) : null;
  if (guid === null) return null;
  return (
    <div className="dock-actions">
      <SvgToggle guid={guid} />
      <button
        type="button"
        className="small"
        title={author ? "Edit this diagram as text" : "Show this diagram as text"}
        onClick={() => openText("diagram", guid)}
      >
        Diagram text
      </button>
    </div>
  );
}

/** "Server SVG": this tab shows the server's drawing (read-only) instead of the canvas, or back. Only for a
 * diagram the canvas draws (the others show the SVG anyway). */
function SvgToggle({ guid }: { guid: string }) {
  const model = useUi((s) => s.model);
  const on = useUi((s) => s.svgDiagrams.includes(guid));
  const toggle = useUi((s) => s.toggleSvg);
  // the diagram tab's own query: read from its cache
  const { data } = useQuery({
    queryKey: ["diagram", model, guid],
    queryFn: ({ signal }) => getDiagram(model as string, guid, signal),
    enabled: model !== null,
  });
  if (!data?.editable) return null;
  return (
    <button
      type="button"
      className={`small dg-svg-toggle${on ? " on" : ""}`}
      aria-pressed={on}
      title={on ? "Back to the canvas" : "Show the server's SVG (read-only)"}
      onClick={() => toggle(guid)}
    >
      Server SVG
    </button>
  );
}

function Home() {
  return (
    <PanelBoundary>
      <DiagramList />
    </PanelBoundary>
  );
}

/** Tab without a close button, for the panes that must stay. */
function FixedTab({ api }: IDockviewPanelHeaderProps) {
  return <div className="fixed-tab">{api.title}</div>;
}

/** Whether a text tab with edits not applied may close: the user is asked. */
const mayClose = (key: string, title: string) =>
  !useUi.getState().editedTexts.includes(key) ||
  window.confirm(`Close ${title}? Your edits to it are not applied and will be lost.`);

/** "<name> · text" for a text tab, once the package's or diagram's name is known. */
function useTextTitle(guid: string) {
  const model = useUi((s) => s.model);
  const { data } = useQuery({
    queryKey: ["item", model, guid],
    queryFn: ({ signal }) => getItem(model as string, guid, signal),
    enabled: model !== null,
  });
  return data?.name ? `${data.name} · text` : "text";
}

/** A text tab: its title, marked while the text holds edits not applied, and a close that asks first then. */
function TextTab({ api, params }: IDockviewPanelHeaderProps<{ scope: TextScope; guid: string }>) {
  const key = textKey(params.scope, params.guid);
  const edited = useUi((s) => s.editedTexts.includes(key));
  const title = useTextTitle(params.guid);
  return (
    <div className="text-tab">
      <span className="text-tab-title" title={edited ? "Edited, not applied" : undefined}>
        {edited ? "● " : ""}
        {title}
      </span>
      <button
        type="button"
        className="text-tab-close"
        aria-label="Close"
        onPointerDown={(e) => e.stopPropagation()}
        onClick={(e) => {
          e.stopPropagation();
          if (mayClose(key, title)) api.close();
        }}
      >
        ×
      </button>
    </div>
  );
}

const tabComponents = { fixed: FixedTab, text: TextTab };

const components = {
  tree: () => (
    <PanelBoundary>
      <Tree />
    </PanelBoundary>
  ),
  properties: () => (
    <PanelBoundary>
      <Properties />
    </PanelBoundary>
  ),
  home: Home,
  diagram: LazyDiagram,
  text: LazyText,
  review: LazyReview,
};

/**
 * Keep dockview's centre group in step with the store's open diagrams. The fixed
 * "Diagrams" home panel always stays, so the centre group never disappears and
 * new diagram tabs always have a reference inside it.
 */
function sync(
  api: DockviewApi,
  open: string[],
  active: string | null,
  texts: string[],
  activeText: string | null,
  review: { open: boolean; active: boolean },
) {
  const home = api.getPanel(HOME);
  if (review.open && !api.getPanel(REVIEW)) {
    api.addPanel({
      id: REVIEW,
      component: "review",
      title: "Δ Review",
      position: home ? { referencePanel: home, direction: "within" } : undefined,
    });
  }
  for (const guid of open) {
    if (api.getPanel(diagramPanelId(guid))) continue;
    api.addPanel({
      id: diagramPanelId(guid),
      component: "diagram",
      title: "Diagram",
      params: { guid },
      position: home ? { referencePanel: home, direction: "within" } : undefined,
    });
  }
  for (const key of texts) {
    if (api.getPanel(textPanelId(key))) continue;
    api.addPanel({
      id: textPanelId(key),
      component: "text",
      tabComponent: "text",
      title: "text",
      params: parseTextKey(key),
      position: home ? { referencePanel: home, direction: "within" } : undefined,
    });
  }
  for (const panel of [...api.panels]) {
    if (panel.id.startsWith("diagram:") && !open.includes(panel.id.slice("diagram:".length))) {
      api.removePanel(panel);
    }
    if (panel.id.startsWith(TEXT) && !texts.includes(panel.id.slice(TEXT.length))) {
      api.removePanel(panel);
    }
    if (panel.id === REVIEW && !review.open) api.removePanel(panel);
  }
  const shown = review.active
    ? api.getPanel(REVIEW)
    : activeText
      ? api.getPanel(textPanelId(activeText))
      : active
        ? api.getPanel(diagramPanelId(active))
        : home;
  shown?.api.setActive();
}

export function App() {
  const apiRef = useRef<DockviewApi | null>(null);
  const openDiagrams = useUi((s) => s.openDiagrams);
  const activeDiagram = useUi((s) => s.activeDiagram);
  const openTexts = useUi((s) => s.openTexts);
  const activeText = useUi((s) => s.activeText);
  const reviewOpen = useUi((s) => s.reviewOpen);
  const reviewActive = useUi((s) => s.reviewActive);
  const model = useUi((s) => s.model);
  const author = useUi((s) => s.author);
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: ({ signal }) => getMe(signal) });
  useEffect(() => {
    if (me) useUi.getState().setAuthor(me.role === "author");
  }, [me]);
  useLiveEvents(model);
  useUndoKey(author ? model : null);
  // reloading or closing the page with a text tab edited asks first, as closing the tab does
  useEffect(() => guardUnload(() => useUi.getState().editedTexts.length > 0), []);

  useEffect(() => {
    if (apiRef.current) {
      sync(apiRef.current, openDiagrams, activeDiagram, openTexts, activeText, {
        open: reviewOpen,
        active: reviewActive,
      });
    }
  }, [openDiagrams, activeDiagram, openTexts, activeText, reviewOpen, reviewActive]);

  const onReady = (event: DockviewReadyEvent) => {
    const api = event.api;
    apiRef.current = api;
    api.addPanel({ id: "tree", component: "tree", title: "Model", tabComponent: "fixed" });
    api.addPanel({
      id: HOME,
      component: "home",
      title: "Diagrams",
      tabComponent: "fixed",
      position: { referencePanel: "tree", direction: "right" },
    });
    api.addPanel({
      id: "properties",
      component: "properties",
      title: "Properties",
      tabComponent: "fixed",
      position: { referencePanel: HOME, direction: "right" },
    });
    api.getPanel("tree")?.api.setSize({ width: 300 });
    api.getPanel("properties")?.api.setSize({ width: 420 });
    api.onDidRemovePanel((p) => {
      if (p.id.startsWith("diagram:")) useUi.getState().closeDiagram(p.id.slice("diagram:".length));
      if (p.id.startsWith(TEXT)) useUi.getState().closeText(p.id.slice(TEXT.length));
      if (p.id === REVIEW) useUi.getState().closeReview();
    });
    api.onDidActivePanelChange(({ panel, origin }) => {
      // the user showing the home tab means no diagram is shown; api changes come from sync
      if (panel?.id === HOME && origin === "user") useUi.getState().activateDiagram(null);
      else if (panel?.id.startsWith("diagram:")) {
        useUi.getState().activateDiagram(panel.id.slice("diagram:".length));
      } else if (panel?.id.startsWith(TEXT)) {
        useUi.getState().activateText(panel.id.slice(TEXT.length));
      } else if (panel?.id === REVIEW) {
        useUi.getState().activateReview();
      }
    });
    const ui = useUi.getState();
    sync(api, ui.openDiagrams, ui.activeDiagram, ui.openTexts, ui.activeText, {
      open: ui.reviewOpen,
      active: ui.reviewActive,
    });
  };

  return (
    <div className="app">
      <TopBar />
      <DockviewReact
        className="dock dockview-theme-eaedit"
        components={components}
        tabComponents={tabComponents}
        rightHeaderActionsComponent={CentreActions}
        onReady={onReady}
      />
      <StatusBar />
    </div>
  );
}
