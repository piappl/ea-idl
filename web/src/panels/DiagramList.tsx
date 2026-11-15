import { useQuery } from "@tanstack/react-query";
import { errorMessage, getDiagrams } from "../api/client";
import { useUi } from "../state";
import { KindIcon } from "./KindIcon";

/** The "Diagrams" home tab: every diagram of the model by package; a click opens it. */
export function DiagramList() {
  const model = useUi((s) => s.model);
  const select = useUi((s) => s.select);
  const openDiagram = useUi((s) => s.openDiagram);
  const { data, error, isPending } = useQuery({
    queryKey: ["diagrams", model],
    queryFn: ({ signal }) => getDiagrams(model as string, signal),
    enabled: model !== null,
  });
  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  if (isPending || !data) return <div className="panel pad muted">Loading...</div>;
  if (data.length === 0) return <div className="panel pad muted">This model has no diagrams.</div>;

  const groups = new Map<string, typeof data>();
  for (const d of data) groups.set(d.package, [...(groups.get(d.package) ?? []), d]);
  return (
    <div className="panel dlist">
      {[...groups].map(([pkg, ds]) => (
        <section key={pkg}>
          <h2>{pkg || "(no package)"}</h2>
          {ds.map((d) => (
            <button
              type="button"
              key={d.guid}
              className={`dl-row${d.change ? ` ${d.change === "new" ? "new" : "mod"}` : ""}`}
              onClick={() => {
                select({ guid: d.guid, kind: "diagram" });
                openDiagram(d.guid);
              }}
            >
              <KindIcon icon="diagram" />
              <span className="label">{d.name ?? "(unnamed)"}</span>
              <span
                className="badge-demo"
                title={
                  d.editable
                    ? "drawn on the canvas"
                    : "drawn by the server; editing on canvas comes later"
                }
              >
                {d.editable ? "canvas" : "SVG"}
              </span>
            </button>
          ))}
        </section>
      ))}
    </div>
  );
}
