import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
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

/** Where `focus` puts the user in the pane `root`: the name field (selected), the note text, or the related list. */
function focusIn(root: HTMLElement, focus: NonNullable<Selection["focus"]>) {
  if (focus === "related") {
    root.querySelector(".related-off")?.scrollIntoView({ block: "center" });
    return;
  }
  const field = root.querySelector<HTMLInputElement | HTMLTextAreaElement>(
    focus === "name" ? ".ptitle input[aria-label='Name']" : "textarea[aria-label='Note text']",
  );
  field?.focus();
  field?.select();
}

export function Properties() {
  const model = useUi((s) => s.model);
  const selection = useUi((s) => s.selection);
  const { data, error, isPending } = useQuery({
    queryKey: ["item", model, selection?.guid],
    queryFn: ({ signal }) => getItem(model as string, (selection as { guid: string }).guid, signal),
    enabled: model !== null && selection !== null && selection.kind !== "bundle",
  });
  const pane = useRef<HTMLDivElement>(null);
  // a pick asking for a field (a new element's name, say) is served once, when its item is shown
  const served = useRef<Selection | null>(null);
  useEffect(() => {
    if (!selection?.focus || served.current === selection || data?.guid !== selection.guid) return;
    if (!pane.current) return;
    served.current = selection;
    focusIn(pane.current, selection.focus);
  });

  if (!selection) return <div className="panel pad muted">Select an item in the tree.</div>;
  if (selection.kind === "bundle") return <Bundle sel={selection} />;
  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  if (isPending || !data) return <div className="panel pad muted">Loading...</div>;

  return (
    <div className="panel props pad" ref={pane}>
      {/* keyed by item: an edit in progress belongs to the item it was typed for */}
      <Body key={data.guid} d={data} sel={selection} />
    </div>
  );
}
