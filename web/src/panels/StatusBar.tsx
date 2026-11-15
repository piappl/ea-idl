import { useUi } from "../state";

export function StatusBar() {
  const model = useUi((s) => s.model);
  const selection = useUi((s) => s.selection);
  const open = useUi((s) => s.openDiagrams.length);
  return (
    <div className="bar bottom">
      <span>{model ?? "no model"}</span>
      <span>
        {selection
          ? selection.kind === "bundle"
            ? `${selection.guid.split(",").length} connectors drawn as one line`
            : `${selection.kind} ${selection.guid}`
          : "nothing selected"}
      </span>
      <span className="spacer" />
      <span>
        {open} diagram{open === 1 ? "" : "s"} open · read-only
      </span>
    </div>
  );
}
