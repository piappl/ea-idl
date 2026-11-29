import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { errorMessage, getDiagram, getItem, getTree, type TreeNode } from "../api/client";
import { ELEMENT_DRAG, ELEMENT_TYPE_DRAG } from "../diagram/connect";
import { useUi } from "../state";
import { KindIcon } from "./KindIcon";
import { LinkMarker } from "./LinkMarker";

type Ctx = {
  model: string;
  filter: string;
  expanded: Set<string>;
  toggle: (guid: string) => void;
  onDiagram: Set<string>;
  tabbable: string | undefined;
  setFocus: (guid: string) => void;
};

/** Move focus among the tree's rows as currently rendered. */
function focusRow(
  from: HTMLElement,
  pick: (rows: HTMLElement[], index: number) => HTMLElement | undefined,
) {
  const tree = from.closest<HTMLElement>('[role="tree"]');
  if (!tree) return;
  const rows = [...tree.querySelectorAll<HTMLElement>('[role="treeitem"]')];
  pick(rows, rows.indexOf(from))?.focus();
}

function useChildren(model: string, parent: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ["tree", model, parent ?? null],
    queryFn: ({ signal }) => getTree(model, parent, signal),
    enabled,
  });
}

/** ``expanded`` with every node of ``path`` added (the same set when nothing is new). */
export function withPath(expanded: Set<string>, path: string[]): Set<string> {
  if (path.every((g) => expanded.has(g))) return expanded;
  return new Set([...expanded, ...path]);
}

/** Whether the node or any already loaded descendant matches the filter. */
function matches(
  node: TreeNode,
  filter: string,
  read: (guid: string) => TreeNode[] | undefined,
): boolean {
  if ((node.name ?? "").toLowerCase().includes(filter)) return true;
  return (read(node.guid) ?? []).some((c) => matches(c, filter, read));
}

function Row({
  node,
  depth,
  parent,
  ctx,
}: {
  node: TreeNode;
  depth: number;
  parent: string | null;
  ctx: Ctx;
}) {
  const queryClient = useQueryClient();
  const selection = useUi((s) => s.selection);
  const select = useUi((s) => s.select);
  const openDiagram = useUi((s) => s.openDiagram);
  const author = useUi((s) => s.author);
  const filtering = ctx.filter !== "";
  const expanded = ctx.expanded.has(node.guid);
  const { data: kids, error } = useChildren(ctx.model, node.guid, expanded && node.has_children);
  const showKids = node.has_children && (expanded || (filtering && kids !== undefined));

  const selected = selection?.guid === node.guid;
  return (
    <>
      <div
        role="treeitem"
        aria-selected={selected}
        aria-expanded={node.has_children ? showKids : undefined}
        aria-level={depth + 1}
        data-guid={node.guid}
        tabIndex={ctx.tabbable === node.guid ? 0 : -1}
        onFocus={() => ctx.setFocus(node.guid)}
        className={`row${selected ? " selected" : ""}${
          node.change === "new" ? " new" : node.change === "modified" ? " mod" : ""
        }`}
        style={{ paddingLeft: 4 + depth * 14 }}
        // an element can be dragged onto an open diagram (see the canvas's drop); not by a reviewer
        draggable={author && node.kind === "element"}
        onDragStart={(e) => {
          if (!author || node.kind !== "element") return;
          e.dataTransfer.setData(ELEMENT_DRAG, node.guid);
          e.dataTransfer.setData(ELEMENT_TYPE_DRAG, node.type ?? "");
          e.dataTransfer.setData("text/plain", node.name ?? node.guid);
          e.dataTransfer.effectAllowed = "copy";
        }}
        onClick={() => select({ guid: node.guid, kind: node.kind })}
        onDoubleClick={() => node.kind === "diagram" && openDiagram(node.guid)}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          const row = e.currentTarget;
          switch (e.key) {
            case "Enter":
              select({ guid: node.guid, kind: node.kind });
              if (node.kind === "diagram") openDiagram(node.guid);
              break;
            case " ":
              select({ guid: node.guid, kind: node.kind });
              break;
            case "ArrowDown":
              focusRow(row, (rows, i) => rows[i + 1]);
              break;
            case "ArrowUp":
              focusRow(row, (rows, i) => rows[i - 1]);
              break;
            case "ArrowRight":
              if (node.has_children && !showKids) ctx.toggle(node.guid);
              else if (showKids) focusRow(row, (rows, i) => rows[i + 1]);
              break;
            case "ArrowLeft":
              if (node.has_children && showKids) ctx.toggle(node.guid);
              else if (parent) {
                focusRow(row, (rows) => rows.find((r) => r.dataset.guid === parent));
              }
              break;
            case "Home":
              focusRow(row, (rows) => rows[0]);
              break;
            case "End":
              focusRow(row, (rows) => rows[rows.length - 1]);
              break;
            default:
              return;
          }
          e.preventDefault();
        }}
      >
        <span
          role="none"
          className="twisty"
          onClick={(e) => {
            e.stopPropagation();
            if (node.has_children) ctx.toggle(node.guid);
          }}
          onDoubleClick={(e) => e.stopPropagation()}
        >
          {node.has_children ? (showKids ? "▾" : "▸") : ""}
        </span>
        {node.kind === "attribute" ? <span className="ico-gap" /> : <KindIcon icon={node.icon} />}
        {node.kind === "attribute" && <LinkMarker link={node.link} />}
        <span className="label">{node.name ?? "(unnamed)"}</span>
        {node.kind === "attribute" && node.type && (
          <span className={`type${node.link === "unknown" ? " unknown" : ""}`}>: {node.type}</span>
        )}
        {node.has_notes && (
          <span className="hasnote" title="has notes">
            ¶
          </span>
        )}
        {ctx.onDiagram.has(node.guid) && <span className="ondia" title="on open diagram" />}
        {node.kind === "package" && node.stereotype && (
          <span className="meta">«{node.stereotype}»</span>
        )}
      </div>
      {error && (
        <div className="error" style={{ paddingLeft: 18 + depth * 14 }}>
          {errorMessage(error)}
        </div>
      )}
      {showKids && (
        // biome-ignore lint/a11y/useSemanticElements: ARIA tree group, a fieldset is not a tree child
        <div role="group">
          {kids
            ?.filter(
              (c) =>
                !filtering ||
                matches(c, ctx.filter, (g) =>
                  queryClient.getQueryData<TreeNode[]>(["tree", ctx.model, g]),
                ),
            )
            .map((c) => (
              <Row key={c.guid} node={c} depth={depth + 1} parent={node.guid} ctx={ctx} />
            ))}
        </div>
      )}
    </>
  );
}

export function Tree() {
  const model = useUi((s) => s.model);
  const active = useUi((s) => s.activeDiagram);
  const queryClient = useQueryClient();
  const [filterText, setFilter] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [focusGuid, setFocusGuid] = useState<string | null>(null);
  const treeRef = useRef<HTMLDivElement>(null);

  // The remembered tab stop can leave the DOM (collapsed ancestor, filter); fall back to the first row.
  useEffect(() => {
    const tree = treeRef.current;
    if (focusGuid !== null && tree && !tree.querySelector('[role="treeitem"][tabindex="0"]')) {
      setFocusGuid(null);
    }
  });

  // biome-ignore lint/correctness/useExhaustiveDependencies: reset when the model changes
  useEffect(() => {
    setFilter("");
    setExpanded(new Set());
    setFocusGuid(null);
  }, [model]);
  const roots = useChildren(model ?? "", undefined, model !== null);

  // A link followed in the properties: expand the tree down to the item, then scroll its row into view.
  const reveal = useUi((s) => s.reveal);
  const revealItem = useUi((s) => s.revealItem);
  const [scrollTo, setScrollTo] = useState<string | null>(null);
  useEffect(() => {
    if (reveal === null || model === null) return;
    revealItem(null);
    void queryClient
      .fetchQuery({
        queryKey: ["item", model, reveal],
        queryFn: ({ signal }) => getItem(model, reveal, signal),
      })
      .then((d) => {
        if (d.path.length === 0 && d.kind === "connector") return;
        setFilter("");
        setExpanded((prev) => withPath(prev, d.path));
        setScrollTo(d.guid);
      })
      .catch(() => {});
  }, [reveal, model, queryClient, revealItem]);
  // the row appears once its parents' children load; scroll then
  useEffect(() => {
    if (scrollTo === null) return;
    const row = treeRef.current?.querySelector<HTMLElement>(
      `[role="treeitem"][data-guid="${CSS.escape(scrollTo)}"]`,
    );
    if (row) {
      row.scrollIntoView({ block: "nearest" });
      setScrollTo(null);
    }
  });
  const diagram = useQuery({
    queryKey: ["diagram", model, active],
    queryFn: ({ signal }) => getDiagram(model as string, active as string, signal),
    enabled: model !== null && active !== null,
  });

  const onDiagram = useMemo(
    () =>
      new Set(
        (active ? (diagram.data?.objects ?? []) : [])
          .map((o) => o.element)
          .filter((g): g is string => !!g),
      ),
    [active, diagram.data],
  );
  const filter = filterText.trim().toLowerCase();
  const visible = (roots.data ?? []).filter(
    (n) =>
      !filter ||
      matches(n, filter, (g) => queryClient.getQueryData<TreeNode[]>(["tree", model, g])),
  );
  const ctx: Ctx = {
    model: model ?? "",
    filter,
    expanded,
    onDiagram,
    tabbable: focusGuid ?? visible[0]?.guid,
    setFocus: setFocusGuid,
    toggle: (guid) =>
      setExpanded((prev) => {
        const next = new Set(prev);
        if (!next.delete(guid)) next.add(guid);
        return next;
      }),
  };

  return (
    <div className="panel">
      <div className="tree-filter">
        <input
          type="search"
          aria-label="Filter loaded nodes"
          placeholder="Filter loaded nodes"
          value={filterText}
          onChange={(e) => setFilter(e.target.value)}
        />
      </div>
      {roots.isPending && model !== null && <div className="pad muted">Loading...</div>}
      {roots.error && <div className="error">{errorMessage(roots.error)}</div>}
      <div role="tree" aria-label="Model" ref={treeRef}>
        {visible.map((n) => (
          <Row key={n.guid} node={n} depth={0} parent={null} ctx={ctx} />
        ))}
      </div>
    </div>
  );
}
