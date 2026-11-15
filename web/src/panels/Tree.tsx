import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { getDiagram, getTree, type TreeNode } from "../api/client";
import { useUi } from "../state";
import { LinkMarker } from "./LinkMarker";

const ICONS: Record<TreeNode["kind"], string> = {
  package: "▣",
  element: "◻",
  diagram: "◫",
  attribute: "·",
};

type Ctx = {
  model: string;
  filter: string;
  expanded: Set<string>;
  toggle: (guid: string) => void;
  onDiagram: Set<string>;
};

function useChildren(model: string, parent: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ["tree", model, parent ?? null],
    queryFn: ({ signal }) => getTree(model, parent, signal),
    enabled,
  });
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

function Row({ node, depth, ctx }: { node: TreeNode; depth: number; ctx: Ctx }) {
  const queryClient = useQueryClient();
  const selection = useUi((s) => s.selection);
  const select = useUi((s) => s.select);
  const openDiagram = useUi((s) => s.openDiagram);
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
        tabIndex={0}
        className={`row${selected ? " selected" : ""}`}
        style={{ paddingLeft: 4 + depth * 14 }}
        onClick={() => select({ guid: node.guid, kind: node.kind })}
        onDoubleClick={() => node.kind === "diagram" && openDiagram(node.guid)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            if (node.kind === "diagram") openDiagram(node.guid);
            else select({ guid: node.guid, kind: node.kind });
          } else if (e.key === " " || e.key === "ArrowRight" || e.key === "ArrowLeft") {
            if (node.has_children) ctx.toggle(node.guid);
            e.preventDefault();
          }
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
        <span className="icon" title={node.kind}>
          {ICONS[node.kind]}
        </span>
        {node.kind === "attribute" && <LinkMarker link={node.link} />}
        <span className="label">{node.name ?? "(unnamed)"}</span>
        {node.kind === "attribute" && node.type && (
          <span className={`type${node.link === "unknown" ? " unknown" : ""}`}>: {node.type}</span>
        )}
        {node.stereotype && <span className="chip">{node.stereotype}</span>}
        {node.has_notes && (
          <span className="muted" title="has notes">
            ¶
          </span>
        )}
        {ctx.onDiagram.has(node.guid) && (
          <span className="dot" title="on the active diagram">
            ●
          </span>
        )}
      </div>
      {error && (
        <div className="error" style={{ paddingLeft: 18 + depth * 14 }}>
          {String(error)}
        </div>
      )}
      {showKids &&
        kids
          ?.filter(
            (c) =>
              !filtering ||
              matches(c, ctx.filter, (g) =>
                queryClient.getQueryData<TreeNode[]>(["tree", ctx.model, g]),
              ),
          )
          .map((c) => <Row key={c.guid} node={c} depth={depth + 1} ctx={ctx} />)}
    </>
  );
}

export function Tree() {
  const model = useUi((s) => s.model);
  const active = useUi((s) => s.activeDiagram);
  const queryClient = useQueryClient();
  const [filterText, setFilter] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const roots = useChildren(model ?? "", undefined, model !== null);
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
  const ctx: Ctx = {
    model: model ?? "",
    filter,
    expanded,
    onDiagram,
    toggle: (guid) =>
      setExpanded((prev) => {
        const next = new Set(prev);
        if (!next.delete(guid)) next.add(guid);
        return next;
      }),
  };

  const visible = (roots.data ?? []).filter(
    (n) =>
      !filter ||
      matches(n, filter, (g) => queryClient.getQueryData<TreeNode[]>(["tree", model, g])),
  );
  return (
    <div className="panel">
      <div className="tree-filter">
        <input
          type="search"
          placeholder="Filter loaded nodes"
          value={filterText}
          onChange={(e) => setFilter(e.target.value)}
        />
      </div>
      {roots.isPending && model !== null && <div className="pad muted">Loading...</div>}
      {roots.error && <div className="error">{String(roots.error)}</div>}
      {visible.map((n) => (
        <Row key={n.guid} node={n} depth={0} ctx={ctx} />
      ))}
    </div>
  );
}
