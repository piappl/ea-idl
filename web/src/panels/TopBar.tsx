import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  commitSession,
  discardSession,
  errorMessage,
  getItem,
  getModels,
  getSession,
} from "../api/client";
import { useUi } from "../state";
import { widenFocus } from "./widen";

const LAYER_TIPS: Record<string, string> = {
  NAFv4: "NAFv4 MDG detected in model",
  IDL: "An eaidl config is attached: IDL views and shorthands enabled",
};

export function TopBar() {
  const model = useUi((s) => s.model);
  const setModel = useUi((s) => s.setModel);
  const stale = useUi((s) => s.stale);
  const queryClient = useQueryClient();
  const { data, error } = useQuery({
    queryKey: ["models"],
    queryFn: ({ signal }) => getModels(signal),
  });
  const { data: session } = useQuery({
    queryKey: ["session", model],
    queryFn: ({ signal }) => getSession(model as string, signal),
    enabled: model !== null,
  });
  const focusGuid = session?.open ? session.focus[0] : undefined;
  const { data: focusItem } = useQuery({
    queryKey: ["item", model, focusGuid],
    queryFn: ({ signal }) => getItem(model as string, focusGuid as string, signal),
    enabled: model !== null && focusGuid !== undefined,
  });

  useEffect(() => {
    if (data && data.length > 0 && !data.some((m) => m.name === model)) {
      setModel((data.find((m) => m.default) ?? data[0]).name);
    }
  }, [data, model, setModel]);

  const current = data?.find((m) => m.name === model);
  const file = current?.path.split(/[\\/]/).pop() ?? "";
  const pending = session?.pending ?? 0;
  const refresh = () => queryClient.invalidateQueries();
  const fail = (e: unknown) => window.alert(errorMessage(e));

  const commit = async () => {
    if (model === null) return;
    if (pending === 0) return window.alert("Nothing to commit.");
    const plural = pending === 1 ? "change" : "changes";
    if (!window.confirm(`Commit ${pending} ${plural} to ${file}?`)) return;
    try {
      await commitSession(model);
    } catch (e) {
      fail(e);
    }
    refresh();
  };
  const discard = async () => {
    if (model === null || pending === 0) return;
    if (!window.confirm(`Discard ${pending} ${pending === 1 ? "change" : "changes"}?`)) return;
    try {
      await discardSession(model, pending);
    } catch (e) {
      fail(e);
    }
    refresh();
  };
  // A session's scope is fixed when it opens, so widening re-opens it (see widenFocus).
  const widen = async () => {
    if (model === null) return;
    try {
      const r = await widenFocus(model);
      if (r.kind === "pending") {
        window.alert(
          `Commit or discard the ${r.pending} pending change(s) before widening the focus.`,
        );
      }
    } catch (e) {
      fail(e);
    }
    refresh();
  };

  const focused = session?.open && session.focus.length > 0;
  return (
    <div className="bar">
      <span className="brand">eaedit</span>
      {data && (
        <select value={model ?? ""} onChange={(e) => setModel(e.target.value)} aria-label="Model">
          {data.map((m) => (
            <option key={m.name} value={m.name}>
              {m.name}
            </option>
          ))}
        </select>
      )}
      {error && <span className="error">{errorMessage(error)}</span>}
      {current && (
        <b className="file" title={current.path}>
          {file}
        </b>
      )}
      {current?.layers.map((l) => (
        <span key={l} className="chip on" title={LAYER_TIPS[l] ?? l}>
          {l}
        </span>
      ))}
      <span className="chip">local · single user</span>
      {session?.open &&
        (focused ? (
          <button
            type="button"
            className="chip focus"
            title="Edits are limited to this package. Click to widen to the whole model."
            onClick={widen}
          >
            focus: {focusItem?.name ?? "…"} · {session.policy ?? "connected"}
          </button>
        ) : (
          <span className="chip" title="Edits are allowed anywhere in the model">
            whole model
          </span>
        ))}
      <span className="spacer" />
      {(stale || session?.stale) && (
        <span className="stale" role="alert">
          model changed on disk
        </span>
      )}
      {pending > 0 && <span className="pending">● {pending} pending</span>}
      <button type="button" onClick={discard} disabled={pending === 0}>
        Discard
      </button>
      <button type="button" className="primary" onClick={commit}>
        Commit
      </button>
    </div>
  );
}
