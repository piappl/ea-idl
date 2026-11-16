/**
 * Ask before the page unloads (reload, close, navigate away) while `edited()` says a text tab holds edits not
 * applied: the browser shows its own "leave site?" prompt. Returns the function that removes the guard.
 */
export function guardUnload(edited: () => boolean, target: EventTarget = window): () => void {
  const onUnload = (event: Event) => {
    if (!edited()) return;
    event.preventDefault();
    // older browsers prompt only when returnValue is set
    (event as BeforeUnloadEvent).returnValue = "";
  };
  target.addEventListener("beforeunload", onUnload);
  return () => target.removeEventListener("beforeunload", onUnload);
}
