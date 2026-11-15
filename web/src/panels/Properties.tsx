import { useQuery } from "@tanstack/react-query";
import { type Details, errorMessage, getItem } from "../api/client";
import { type Selection, useUi } from "../state";
import { Attribute } from "./props/Attribute";
import { Bundle } from "./props/Bundle";
import { Connector } from "./props/Connector";
import { Diagram } from "./props/Diagram";
import { Element } from "./props/Element";
import { Note } from "./props/Note";
import { Package } from "./props/Package";

function Body({ d, sel }: { d: Details; sel: Selection }) {
  switch (d.kind) {
    case "element":
      return d.type === "Note" ? <Note d={d} /> : <Element d={d} />;
    case "attribute":
      return <Attribute d={d} />;
    case "package":
      return <Package d={d} />;
    case "diagram":
      return <Diagram d={d} />;
    case "connector":
      return <Connector d={d} sel={sel} />;
    default:
      return <div className="notes">{d.notes}</div>;
  }
}

export function Properties() {
  const model = useUi((s) => s.model);
  const selection = useUi((s) => s.selection);
  const { data, error, isPending } = useQuery({
    queryKey: ["item", model, selection?.guid],
    queryFn: ({ signal }) => getItem(model as string, (selection as { guid: string }).guid, signal),
    enabled: model !== null && selection !== null && selection.kind !== "bundle",
  });

  if (!selection) return <div className="panel pad muted">Select an item in the tree.</div>;
  if (selection.kind === "bundle") return <Bundle sel={selection} />;
  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  if (isPending || !data) return <div className="panel pad muted">Loading...</div>;

  return (
    <div className="panel props pad">
      {/* keyed by item: an edit in progress belongs to the item it was typed for */}
      <Body key={data.guid} d={data} sel={selection} />
    </div>
  );
}
