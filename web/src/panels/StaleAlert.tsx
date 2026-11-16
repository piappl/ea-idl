import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  errorMessage,
  getResumePreview,
  getSession,
  resumeSession,
  type SessionInfo,
} from "../api/client";
import { useUi } from "../state";

export const changes = (n: number) => `${n} ${n === 1 ? "change" : "changes"}`;

/**
 * Resume the saved session, or replay a stale one onto the file as it is now: the server re-opens it and replays
 * every change. A dry run first says whether a change no longer applies; then the user decides (null: cancelled).
 * A replay that still stopped at one (the file changed again) says so.
 */
export async function resume(model: string): Promise<SessionInfo | null> {
  const dry = await getResumePreview(model);
  if (
    dry.kept < dry.total &&
    !window.confirm(
      `Replay will keep ${dry.kept} of ${changes(dry.total)}; the rest are saved to ${dry.rejected}. Continue?`,
    )
  ) {
    return null;
  }
  const info = await resumeSession(model);
  if (info.notice) window.alert(info.notice);
  return info;
}

/** The one "model changed on disk" alert, shown by the top bar, with a button to replay the session's changes. */
export function StaleAlert() {
  const model = useUi((s) => s.model);
  const stale = useUi((s) => s.stale);
  const author = useUi((s) => s.author);
  const queryClient = useQueryClient();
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
  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
    } catch (e) {
      window.alert(errorMessage(e));
    }
    queryClient.invalidateQueries();
  };
  const replay = () => act(() => resume(model as string));
  // the top bar's Discard button follows this alert: the other way on
  return (
    <span className="stale" role="alert">
      model changed on disk
      {author && session?.open && (
        <button type="button" onClick={replay}>
          Replay my changes onto the new file
        </button>
      )}
    </span>
  );
}
