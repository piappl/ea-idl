import { discardSession, getSession, openSession } from "../api/client";

export type Widened = { kind: "noop" } | { kind: "pending"; pending: number } | { kind: "widened" };

/**
 * Re-open the session on the whole model. The scope is fixed when a session opens, so this discards the
 * (empty) session and opens a new one. It asks the server first, not the cache: with changes pending (an
 * agent's op may have arrived since the last fetch) nothing is touched, and the discard itself is refused by
 * the server (409) if the count is not 0 any more. When the new session cannot open, the old scope is restored.
 */
export async function widenFocus(model: string): Promise<Widened> {
  const now = await getSession(model);
  if (!now.open || now.focus.length === 0) return { kind: "noop" };
  if (now.pending > 0) return { kind: "pending", pending: now.pending };
  await discardSession(model, 0);
  try {
    await openSession(model, [], "connected");
  } catch (e) {
    await openSession(model, now.focus, now.policy ?? "connected");
    throw e;
  }
  return { kind: "widened" };
}
