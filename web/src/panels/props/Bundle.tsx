import { useQueries } from "@tanstack/react-query";
import { errorMessage, getItem } from "../../api/client";
import { bundleConnectors } from "../../diagram/bundle";
import { type Selection, useUi } from "../../state";
import { ReadFields, SeparateToggle, text } from "./shared";

/** A line on a diagram that stands for several connectors: list them, offer to split them. */
export function Bundle({ sel }: { sel: Selection }) {
  const model = useUi((s) => s.model);
  const select = useUi((s) => s.select);
  const guids = bundleConnectors(sel.guid) ?? [];
  const items = useQueries({
    queries: guids.map((g) => ({
      queryKey: ["item", model, g],
      queryFn: ({ signal }: { signal: AbortSignal }) => getItem(model as string, g, signal),
      enabled: model !== null,
    })),
  });
  const first = items[0]?.data;
  const pick = (guid: string) =>
    select({ guid, kind: "connector", diagram: sel.diagram, pair: sel.pair });
  return (
    <div className="panel props pad">
      <h1>{guids.length} connectors</h1>
      <ReadFields
        rows={[
          ["Type", first?.type ?? ""],
          ["Source", text(first?.fields.source)],
          ["Target", text(first?.fields.target)],
        ]}
      />
      {sel.diagram && sel.pair && <SeparateToggle diagram={sel.diagram} pair={sel.pair} />}
      <h2>Connectors</h2>
      <table>
        <thead>
          <tr>
            <th>Name</th>
            <th>Source</th>
            <th>Target</th>
          </tr>
        </thead>
        <tbody>
          {guids.map((g, i) => {
            const d = items[i]?.data;
            const err = items[i]?.error;
            const f = d?.fields ?? {};
            return (
              <tr
                key={g}
                className="click"
                tabIndex={0}
                onClick={() => pick(g)}
                onKeyDown={(e) => e.key === "Enter" && pick(g)}
              >
                {err ? (
                  <td colSpan={3} className="unknown">
                    {errorMessage(err)}
                  </td>
                ) : (
                  <>
                    <td>{d ? d.name : "..."}</td>
                    <td>{[f.source_role, f.source_card].filter(Boolean).join(" ")}</td>
                    <td>{[f.target_role, f.target_card].filter(Boolean).join(" ")}</td>
                  </>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
