import { bundleConnectors } from "../diagram/bundle";
import { useUi } from "../state";

const selectionText = (kind: string, guid: string) => {
  const bundled = bundleConnectors(guid);
  return bundled ? `${bundled.length} connectors drawn as one line` : `${kind} ${guid}`;
};

export function StatusBar() {
  const model = useUi((s) => s.model);
  const selection = useUi((s) => s.selection);
  const open = useUi((s) => s.openDiagrams.length);
  return (
    <div className="bar bottom">
      <span>{model ?? "no model"}</span>
      <span>{selection ? selectionText(selection.kind, selection.guid) : "nothing selected"}</span>
      <span className="spacer" />
      <span>
        {open} diagram{open === 1 ? "" : "s"} open · read-only
      </span>
    </div>
  );
}
