import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { getSession } from "../api/client";
import { useUi } from "../state";

/** The one "model changed on disk" alert, shown by the top bar. */
export function StaleAlert() {
  const model = useUi((s) => s.model);
  const stale = useUi((s) => s.stale);
  const { data: session, dataUpdatedAt } = useQuery({
    queryKey: ["session", model],
    queryFn: ({ signal }) => getSession(model as string, signal),
    enabled: model !== null,
  });
  // a fresh session answer that is not stale settles a flag an event set
  // biome-ignore lint/correctness/useExhaustiveDependencies: dataUpdatedAt marks each new answer
  useEffect(() => {
    if (session?.stale === false) useUi.getState().setStale(false);
  }, [session?.stale, dataUpdatedAt]);
  if (!stale && !session?.stale) return null;
  return (
    <span className="stale" role="alert">
      model changed on disk
    </span>
  );
}
