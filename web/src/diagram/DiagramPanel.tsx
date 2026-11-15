import { useQuery } from "@tanstack/react-query";
import { Controls, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { IDockviewPanelProps } from "dockview-react";
import { useEffect, useMemo, useState } from "react";
import {
  type DiagramView,
  diagramSvgPath,
  errorMessage,
  getDiagram,
  loadError,
} from "../api/client";
import { type Selection, useUi } from "../state";
import { bundleConnectors, bundleLines, pairKey } from "./bundle";
import { edgeTypes, type LineEdge, Markers, type Rect } from "./edges";
import { nodeType, nodeTypes, type ObjectNode } from "./nodes";
import { useSeparate } from "./separate";

const NO_KEYS: string[] = [];
const BEND = 22; // px between connectors of one pair drawn separately...
const SPREAD = 120; // ...packed closer when there are many

function build(view: DiagramView, separate: string[], selection: Selection | null) {
  const maxZ = Math.max(0, ...view.objects.map((o) => o.z));
  const rects = new Map<string, Rect>();
  const nodes: ObjectNode[] = view.objects.map((obj, i) => {
    const [l, t, r, b] = obj.rect;
    // EA grows a class box to show all its rows (lines meet the grown box); data-rect keeps the stored one
    const height = Math.max(b - t, obj.drawn_height);
    let id = obj.element ?? `dangling:${i}`;
    if (rects.has(id)) id = `${id}#${i}`; // an element placed twice: lines go to the first
    rects.set(id, [l, t, r, t + height]);
    return {
      id,
      type: nodeType(obj),
      position: { x: l, y: t },
      width: r - l,
      height,
      // EA draws a lower sequence on top
      zIndex: maxZ - obj.z,
      data: { obj },
      selected: obj.element !== null && selection?.guid === obj.element,
      draggable: false,
      connectable: false,
    };
  });

  const perPair = new Map<string, number>();
  for (const l of view.lines) perPair.set(pairKey(l), (perPair.get(pairKey(l)) ?? 0) + 1);
  const drawn = bundleLines(view.lines, new Set(separate));
  const seen = new Map<string, number>();
  const bundled = new Set((selection && bundleConnectors(selection.guid)) ?? []);
  const edges: LineEdge[] = [];
  for (const line of drawn) {
    const a = rects.get(line.source);
    const b = rects.get(line.target);
    if (!a || !b) continue;
    const key = pairKey(line);
    const n = separate.includes(key) ? (perPair.get(key) ?? 1) : 1;
    const i = seen.get(key) ?? 0;
    seen.set(key, i + 1);
    // spread around the straight line, the same way whichever way each connector points
    const flip = line.source < line.target ? 1 : -1;
    const step = n > 1 ? Math.min(BEND, SPREAD / (n - 1)) : 0;
    const bend = (i - (n - 1) / 2) * step * flip;
    const picked =
      selection?.guid === line.id ||
      (selection?.kind === "connector" && line.connectors.includes(selection.guid)) ||
      (selection?.kind === "bundle" && line.connectors.some((c) => bundled.has(c)));
    edges.push({
      id: line.id,
      type: "line",
      source: line.source,
      target: line.target,
      data: { line, a, b, bend },
      selected: picked,
      zIndex: 0,
    });
  }
  return { nodes, edges, perPair };
}

function Canvas({ view }: { view: DiagramView }) {
  const select = useUi((s) => s.select);
  const selection = useUi((s) => s.selection);
  const separate = useSeparate((s) => s.byDiagram[view.guid] ?? NO_KEYS);
  const { nodes, edges, perPair } = useMemo(
    () => build(view, separate, selection),
    [view, separate, selection],
  );

  return (
    <div className="panel dg-canvas">
      <Markers />
      <ReactFlow<ObjectNode, LineEdge>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        elevateNodesOnSelect={false}
        elevateEdgesOnSelect={false}
        colorMode="system"
        minZoom={0.1}
        maxZoom={4}
        fitView
        fitViewOptions={{ padding: 0.05, maxZoom: 1 }}
        onPaneClick={() => select({ guid: view.guid, kind: "diagram" })}
        onNodeClick={(_, node) => {
          const element = node.data.obj.element;
          select(
            element
              ? { guid: element, kind: "element", diagram: view.guid }
              : { guid: view.guid, kind: "diagram" },
          );
        }}
        onEdgeClick={(_, edge) => {
          const line = edge.data?.line;
          if (!line) return;
          const key = pairKey(line);
          const pair = (perPair.get(key) ?? 0) > 1 ? key : undefined;
          select(
            line.connectors.length > 1
              ? { guid: line.id, kind: "bundle", diagram: view.guid, pair }
              : { guid: line.connectors[0], kind: "connector", diagram: view.guid, pair },
          );
        }}
      >
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

/** The server-rendered SVG; when it fails to load, the server's error in its place. */
function ServerSvg({ src, alt }: { src: string; alt: string }) {
  const [error, setError] = useState<string | null>(null);
  if (error) return <div className="panel error">{error}</div>;
  return (
    <div className="panel dg-svg">
      <img src={src} alt={alt} onError={() => void loadError(src).then(setError)} />
    </div>
  );
}

export function DiagramPanel({ api, params }: IDockviewPanelProps<{ guid: string }>) {
  const model = useUi((s) => s.model);
  const { data, error } = useQuery({
    queryKey: ["diagram", model, params.guid],
    queryFn: ({ signal }) => getDiagram(model as string, params.guid, signal),
    enabled: model !== null,
  });
  useEffect(() => {
    if (data?.name) api.setTitle(data.name);
  }, [api, data?.name]);

  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  if (!data || model === null) return <div className="panel pad muted">Loading...</div>;
  if (!data.editable) {
    return <ServerSvg src={diagramSvgPath(model, data.guid)} alt={data.name ?? "diagram"} />;
  }
  return <Canvas view={data} />;
}
