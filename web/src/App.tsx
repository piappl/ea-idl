import { useQuery } from "@tanstack/react-query";
import {
  type DockviewApi,
  DockviewReact,
  type DockviewReadyEvent,
  type IDockviewPanelHeaderProps,
  type IDockviewPanelProps,
} from "dockview-react";
import "dockview-react/dist/styles/dockview.css";
import { useEffect, useRef } from "react";
import { errorMessage, getItem } from "./api/client";
import { Properties } from "./panels/Properties";
import { StatusBar } from "./panels/StatusBar";
import { TopBar } from "./panels/TopBar";
import { Tree } from "./panels/Tree";
import { useUi } from "./state";

const HOME = "home";
const diagramPanelId = (guid: string) => `diagram:${guid}`;

function Home() {
  return <div className="panel pad muted">Double-click a diagram in the tree to open it.</div>;
}

/** Placeholder until the canvas lands: shows the opened diagram's name. */
function DiagramPlaceholder({ api, params }: IDockviewPanelProps<{ guid: string }>) {
  const model = useUi((s) => s.model);
  const { data, error } = useQuery({
    queryKey: ["item", model, params.guid],
    queryFn: ({ signal }) => getItem(model as string, params.guid, signal),
    enabled: model !== null,
  });
  useEffect(() => {
    if (data?.name) api.setTitle(data.name);
  }, [api, data?.name]);
  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  return <div className="panel pad">{data ? data.name : "Loading..."}</div>;
}

/** Tab without a close button, for the panes that must stay. */
function FixedTab({ api }: IDockviewPanelHeaderProps) {
  return <div className="fixed-tab">{api.title}</div>;
}

const tabComponents = { fixed: FixedTab };

const components = {
  tree: () => <Tree />,
  properties: () => <Properties />,
  home: Home,
  diagram: DiagramPlaceholder,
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
