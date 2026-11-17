/**
 * The viewer's role across the tabs of one browser. The role is the browser's cookie: a page loaded with `?token=`
 * (the review link, or the author's) sets it for every tab. That page says so on a `BroadcastChannel`, and every
 * other tab asks `/api/me` again, so a tab demoted to reviewer drops its author controls and reconnects its event
 * stream at once. A tab also asks again when it becomes visible: the fallback where `BroadcastChannel` is missing.
 */

export const ROLE_CHANNEL = "eaedit-role";

function channel(): BroadcastChannel | null {
  return typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(ROLE_CHANNEL);
}

/** Tell the browser's other tabs that this page's token may have changed their role. */
export function announceRole(): void {
  const c = channel();
  if (c === null) return;
  c.postMessage("token");
  c.close();
}

/**
 * Call `changed` when another tab announced a token (`announceRole`), or when this tab becomes visible. Returns
 * the function that stops watching.
 */
export function watchRole(
  changed: () => void,
  doc: Pick<Document, "visibilityState" | "addEventListener" | "removeEventListener"> = document,
): () => void {
  const c = channel();
  if (c !== null) c.onmessage = () => changed();
  const visible = () => {
    if (doc.visibilityState === "visible") changed();
  };
  doc.addEventListener("visibilitychange", visible);
  return () => {
    c?.close();
    doc.removeEventListener("visibilitychange", visible);
  };
}
