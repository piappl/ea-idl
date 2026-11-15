import { useQuery } from "@tanstack/react-query";
import { getSession } from "../api/client";
import { bundleConnectors } from "../diagram/bundle";
import { useUi } from "../state";
import { Legend } from "./Legend";

const selectionText = (kind: string, guid: string) => {
  const bundled = bundleConnectors(guid);
  return bundled ? `${bundled.length} connectors drawn as one line` : `${kind} ${guid}`;
};

export function StatusBar() {
  const model = useUi((s) => s.model);
  const selection = useUi((s) => s.selection);
  const stale = useUi((s) => s.stale);
  const notice = useUi((s) => s.notice);
  const open = useUi((s) => s.openDiagrams.length);
  const { data: session } = useQuery({
    queryKey: ["session", model],
    queryFn: ({ signal }) => getSession(model as string, signal),
    enabled: model !== null,
  });
  return (
    <div className="bar bottom">
      <span>{model ?? "no model"}</span>
      <span>
        Session: {session?.open ? "open" : "closed"} · {session?.pending ?? 0} pending
      </span>
      {(stale || session?.stale) && (
        <span className="stale" role="alert">
          model changed on disk
        </span>
      )}
      <span>{selection ? selectionText(selection.kind, selection.guid) : "nothing selected"}</span>
      {notice && (
        <span className="notice" role="status">
          {notice}
        </span>
      )}
      <span className="spacer" />
      <span>
        {open} diagram{open === 1 ? "" : "s"} open
      </span>
      <Legend />
    </div>
  );
}
