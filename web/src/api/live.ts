import { type QueryClient, type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useUi } from "../state";
import { errorMessage } from "./client";
import { undo } from "./edit";
import type { components } from "./types";

export type LiveEvent = components["schemas"]["Event"];

/**
 * The queries an event makes stale. Which diagrams hold a touched item is not known here, so trees, diagrams
 * and the diagram list are invalidated broadly; items precisely when the event names them.
 */
export function keysFor(event: Pick<LiveEvent, "model" | "touched">): QueryKey[] {
  const model = event.model;
  const items: QueryKey[] =
    event.touched.length > 0
      ? event.touched.map((guid) => ["item", model, guid])
      : [["item", model]];
  return [
    ["tree", model],
    ["diagram", model],
    ["diagrams", model],
    ["session", model],
    ["changes", model],
    ...items,
  ];
}

/** Every query of a model, for a (re)connect: events are not replayed, so anything may have been missed. */
export const allKeys = (model: string): QueryKey[] => keysFor({ model, touched: [] });

/** Delay before reconnect attempt `attempt` (0-based): 500 ms doubling to a 10 s cap. */
export const backoffMs = (attempt: number) => Math.min(500 * 2 ** attempt, 10_000);

const invalidate = (qc: QueryClient, keys: QueryKey[]) => {
  for (const queryKey of keys) qc.invalidateQueries({ queryKey });
};

/** Subscribe to the model's change events and keep every view fresh. */
export function useLiveEvents(model: string | null) {
  const qc = useQueryClient();
  useEffect(() => {
    if (model === null) return;
    let source: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let closed = false;

    const connect = () => {
      source = new EventSource(`/api/models/${encodeURIComponent(model)}/events`);
      source.onopen = () => {
        attempt = 0;
        invalidate(qc, allKeys(model));
      };
      source.addEventListener("change", (msg) => {
        let event: LiveEvent;
        try {
          event = JSON.parse((msg as MessageEvent).data) as LiveEvent;
        } catch {
          invalidate(qc, allKeys(model));
          return;
        }
        useUi.getState().setStale(event.type === "stale");
        invalidate(qc, keysFor({ ...event, model }));
      });
      source.onerror = () => {
        source?.close();
        source = null;
        if (closed) return;
        timer = setTimeout(connect, backoffMs(attempt++));
      };
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(timer);
      source?.close();
    };
  }, [model, qc]);
}

const typing = (t: EventTarget | null) =>
  t instanceof HTMLElement &&
  (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName));

/** Ctrl/Cmd+Z (outside text fields) undoes the user's own last edit; a refusal is shown in the status bar. */
export function useUndoKey(model: string | null) {
  const qc = useQueryClient();
  useEffect(() => {
    if (model === null) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onKey = async (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== "z")
        return;
      if (typing(e.target)) return;
      e.preventDefault();
      const { setNotice } = useUi.getState();
      try {
        await undo(model);
        invalidate(qc, allKeys(model));
      } catch (err) {
        setNotice(errorMessage(err).replace(/^\d+: /, ""));
        clearTimeout(timer);
        timer = setTimeout(() => useUi.getState().setNotice(null), 4000);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      clearTimeout(timer);
    };
  }, [model, qc]);
}
