import { type QueryClient, type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useUi } from "../state";
import { errorMessage } from "./client";
import { undo } from "./edit";
import type { components } from "./types";

export type LiveEvent = components["schemas"]["Event"];

/**
 * The queries an event makes stale. Which diagrams hold a touched item is not known here, so trees, diagrams
 * and the diagram list are invalidated broadly; items precisely when the event names them.
 */
export function keysFor(
  event: Pick<LiveEvent, "model" | "touched"> & { type?: LiveEvent["type"] },
): QueryKey[] {
  const model = event.model;
  // a comment changes nothing but the comments
  if (event.type === "comment") return [["comments", model]];
  // a view-settings change touches only the diagrams it names, not the model
  if (event.type === "view") {
    // the server draws "notes on shapes" into the diagram, so its drawing goes too
    return event.touched.length > 0
      ? event.touched.flatMap((guid) => [
          ["view", model, guid],
          ["diagram", model, guid],
        ])
      : [
          ["view", model],
          ["diagram", model],
        ];
  }
  const items: QueryKey[] =
    event.touched.length > 0
      ? event.touched.map((guid) => ["item", model, guid])
      : [["item", model]];
  return [
    ["tree", model],
    ["diagram", model],
    // the toolbox follows what a diagram shows (a Requirement tool once a Requirement is on it)
    ["toolbox", model],
    ["diagrams", model],
    ["session", model],
    ["changes", model],
    // the type options and stereotypes follow the model's elements
    ["catalogue", model],
    // package and diagram texts (a text tab keeps a dirty editor; see TextPanel)
    ["text", model],
    // the review screen (changes, before/after diagrams); the generated IDL goes by `idlRefresher`
    ["review", model],
    ...items,
  ];
}

/** Quiet time after the last change before generated IDL is asked for again (generating takes a second or two). */
export const IDL_QUIET_MS = 800;

/**
 * A change made the model's generated IDL (`["idl", model, ...]`: items' blocks and the review's diff) stale: it is
 * marked stale at once, and refetched once the changes stop for `IDL_QUIET_MS`, and then only where it is on
 * screen (a block off screen is disabled, and refetches when it shows). Returns the poke to call per change.
 */
export function idlRefresher(qc: QueryClient, model: string): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const queryKey = ["idl", model];
  return () => {
    qc.invalidateQueries({ queryKey, refetchType: "none" });
    clearTimeout(timer);
    timer = setTimeout(() => {
      void qc.refetchQueries({ queryKey, type: "active", stale: true });
    }, IDL_QUIET_MS);
  };
}

/** Every query of a model, for a (re)connect: events are not replayed, so anything may have been missed. */
export const allKeys = (model: string): QueryKey[] => [
  ...keysFor({ model, touched: [] }),
  ...keysFor({ model, touched: [], type: "view" }),
  ...keysFor({ model, touched: [], type: "comment" }),
];

/** Delay before reconnect attempt `attempt` (0-based): 500 ms doubling to a 10 s cap. */
export const backoffMs = (attempt: number) => Math.min(500 * 2 ** attempt, 10_000);

const invalidate = (qc: QueryClient, keys: QueryKey[]) => {
  for (const queryKey of keys) qc.invalidateQueries({ queryKey });
};

/** Events that settle the stale flag: a new, committed or discarded session no longer lags the file. */
const SETTLES_STALE = new Set(["session", "commit", "discard"]);

/** How long the top bar's "agent edited" chip stays. */
export const AGENT_CHIP_MS = 6000;
let agentTimer: ReturnType<typeof setTimeout> | undefined;

/** An op, undo or revert by an MCP client (actor `mcp:<client>`) raises the transient chip. */
function noteAgent(event: LiveEvent) {
  if (!event.actor?.startsWith("mcp:")) return;
  if (event.type !== "op" && event.type !== "undo" && event.type !== "revert") return;
  const { setAgent } = useUi.getState();
  // the items the edit itself touched (not their neighbours); 0: it took its last back; null: none counted
  setAgent({ client: event.actor.slice(4), count: event.items ?? null });
  clearTimeout(agentTimer);
  agentTimer = setTimeout(() => setAgent(null), AGENT_CHIP_MS);
}

/**
 * Subscribe to one model's change events; returns the disposer. Events are not replayed, so every
 * reconnect (not the first open, whose queries are fresh) invalidates all of the model's queries.
 */
export function connectLive(model: string, qc: QueryClient): () => void {
  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let attempt = 0;
  let closed = false;
  let opened = false;
  const idl = idlRefresher(qc, model);

  const connect = () => {
    const s = new EventSource(`/api/models/${encodeURIComponent(model)}/events`);
    source = s;
    s.onopen = () => {
      attempt = 0;
      if (opened) {
        invalidate(qc, allKeys(model));
        idl();
      }
      opened = true;
    };
    s.addEventListener("change", (msg) => {
      let event: LiveEvent;
      try {
        event = JSON.parse((msg as MessageEvent).data) as LiveEvent;
      } catch {
        invalidate(qc, allKeys(model));
        idl();
        return;
      }
      const { setStale } = useUi.getState();
      if (event.type === "stale") setStale(true);
      else if (SETTLES_STALE.has(event.type)) setStale(false);
      noteAgent(event);
      invalidate(qc, keysFor({ ...event, model }));
      // a view-settings change or a comment leaves the IDL as it is
      if (event.type !== "view" && event.type !== "comment") idl();
    });
    s.onerror = () => {
      s.close();
      source = null;
      if (closed) return;
      // a failed attempt never opens, but the next open is still a reconnect
      opened = true;
      timer = setTimeout(connect, backoffMs(attempt++));
    };
  };
  connect();
  return () => {
    closed = true;
    clearTimeout(timer);
    source?.close();
  };
}

/**
 * The model's event stream, kept open for the viewer's current role (`GET /api/me`): the server registers a stream
 * with the role its request had, so a change of role (the review link opened in this browser demotes an author
 * tab) closes the stream and opens another. No stream while the model or the role is not known.
 */
export class LiveFollower {
  private key: string | null = null;
  private dispose: (() => void) | null = null;

  constructor(private readonly qc: QueryClient) {}

  follow(model: string | null, role: string | null) {
    const key = model === null || role === null ? null : JSON.stringify([model, role]);
    if (key === this.key) return;
    this.dispose?.();
    this.dispose = null;
    this.key = key;
    if (model !== null && key !== null) this.dispose = connectLive(model, this.qc);
  }

  close() {
    this.follow(null, null);
  }
}

export function useLiveEvents(model: string | null, role: string | null) {
  const qc = useQueryClient();
  const [live] = useState(() => new LiveFollower(qc));
  useEffect(() => live.follow(model, role), [live, model, role]);
  useEffect(() => () => live.close(), [live]);
}

/** Text fields, and the text editor (Monaco: its input element varies by browser), keep their own Ctrl+Z. */
const typing = (t: unknown) => {
  const el = t as {
    tagName?: string;
    isContentEditable?: boolean;
    closest?: (selector: string) => unknown;
  } | null;
  return (
    !!el &&
    (el.isContentEditable === true ||
      ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName ?? "") ||
      !!el.closest?.(".monaco-editor"))
  );
};

/**
 * Ctrl/Cmd+Z (outside text fields) undoes the user's own last edit; a refusal is shown as a transient
 * status-bar message. Returns the disposer.
 */
export function attachUndoKey(model: string, qc: QueryClient, target: EventTarget): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const onKey = async (ev: Event) => {
    const e = ev as KeyboardEvent;
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== "z") return;
    if (typing(e.target)) return;
    e.preventDefault();
    if (e.repeat) return;
    try {
      await undo(model);
      invalidate(qc, allKeys(model));
    } catch (err) {
      useUi.getState().setNotice(errorMessage(err).replace(/^\d+: /, ""));
      clearTimeout(timer);
      timer = setTimeout(() => useUi.getState().setNotice(null), 4000);
    }
  };
  target.addEventListener("keydown", onKey);
  return () => {
    target.removeEventListener("keydown", onKey);
    clearTimeout(timer);
    useUi.getState().setNotice(null);
  };
}

export function useUndoKey(model: string | null) {
  const qc = useQueryClient();
  useEffect(() => (model === null ? undefined : attachUndoKey(model, qc, window)), [model, qc]);
}
