import {
  type DockviewApi,
  DockviewReact,
  type DockviewReadyEvent,
  type IDockviewPanelHeaderProps,
  type IDockviewPanelProps,
} from "dockview-react";
import "dockview-react/dist/styles/dockview.css";
import { lazy, Suspense, useEffect, useRef } from "react";
import { useLiveEvents, useUndoKey } from "./api/live";
import { DiagramList } from "./panels/DiagramList";
import { PanelBoundary } from "./panels/PanelBoundary";
import { Properties } from "./panels/Properties";
import { StatusBar } from "./panels/StatusBar";
import { TopBar } from "./panels/TopBar";
import { Tree } from "./panels/Tree";
import { useUi } from "./state";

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

const HOME = "home";
const diagramPanelId = (guid: string) => `diagram:${guid}`;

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

const tabComponents = { fixed: FixedTab };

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
};

/**
 * Keep dockview's centre group in step with the store's open diagrams. The fixed
 * "Diagrams" home panel always stays, so the centre group never disappears and
 * new diagram tabs always have a reference inside it.
 */
function sync(api: DockviewApi, open: string[], active: string | null) {
  const home = api.getPanel(HOME);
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
  for (const panel of [...api.panels]) {
    if (panel.id.startsWith("diagram:") && !open.includes(panel.id.slice("diagram:".length))) {
      api.removePanel(panel);
    }
  }
  (active ? api.getPanel(diagramPanelId(active)) : home)?.api.setActive();
}

export function App() {
  const apiRef = useRef<DockviewApi | null>(null);
  const openDiagrams = useUi((s) => s.openDiagrams);
  const activeDiagram = useUi((s) => s.activeDiagram);
  const model = useUi((s) => s.model);
  useLiveEvents(model);
  useUndoKey(model);

  useEffect(() => {
    if (apiRef.current) sync(apiRef.current, openDiagrams, activeDiagram);
  }, [openDiagrams, activeDiagram]);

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
    api.getPanel("properties")?.api.setSize({ width: 340 });
    api.onDidRemovePanel((p) => {
      if (p.id.startsWith("diagram:")) useUi.getState().closeDiagram(p.id.slice("diagram:".length));
    });
    api.onDidActivePanelChange(({ panel, origin }) => {
      // the user showing the home tab means no diagram is shown; api changes come from sync
      if (panel?.id === HOME && origin === "user") useUi.getState().activateDiagram(null);
      else if (panel?.id.startsWith("diagram:")) {
        useUi.getState().activateDiagram(panel.id.slice("diagram:".length));
      }
    });
    const { openDiagrams: open, activeDiagram: active } = useUi.getState();
    sync(api, open, active);
  };

  return (
    <div className="app">
      <TopBar />
      <DockviewReact
        className="dock dockview-theme-eaedit"
        components={components}
        tabComponents={tabComponents}
        onReady={onReady}
      />
      <StatusBar />
    </div>
  );
}
