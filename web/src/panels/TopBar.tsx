import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { errorMessage, getModels } from "../api/client";
import { useUi } from "../state";

export function TopBar() {
  const model = useUi((s) => s.model);
  const setModel = useUi((s) => s.setModel);
  const { data, error } = useQuery({
    queryKey: ["models"],
    queryFn: ({ signal }) => getModels(signal),
  });

  useEffect(() => {
    if (data && data.length > 0 && !data.some((m) => m.name === model)) {
      setModel((data.find((m) => m.default) ?? data[0]).name);
    }
  }, [data, model, setModel]);

  const current = data?.find((m) => m.name === model);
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
        <span className="muted" title={current.path}>
          {current.path.split(/[\\/]/).pop()}
        </span>
      )}
      {current?.layers.map((l) => (
        <span key={l} className="chip">
          {l}
        </span>
      ))}
      <span className="spacer" />
      <span className="muted">local · single user</span>
    </div>
  );
}
