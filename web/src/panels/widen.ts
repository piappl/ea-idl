import { getSession, refocusSession, type SessionInfo } from "../api/client";

export type Widened = { kind: "noop" } | { kind: "widened"; session: SessionInfo };

/**
 * Widen the session to the whole model, keeping its pending changes and policy: the server re-opens the session
 * with the new scope and replays every change (a wider scope allows whatever the narrower one did). It asks the
 * server first, not the cache, so a session already wide (or gone) is left alone.
 */
export async function widenFocus(model: string): Promise<Widened> {
  const now = await getSession(model);
  if (!now.open || now.focus.length === 0) return { kind: "noop" };
  return { kind: "widened", session: await refocusSession(model, [], now.policy) };
}
