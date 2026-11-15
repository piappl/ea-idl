import {
  ApiError,
  api,
  type CommitOutcome,
  commitSession,
  discardSession,
  getSession as fetchSession,
  openSession as postSession,
  type SessionInfo,
  send,
} from "./client";
import type { components } from "./types";

export type OpOutcome = components["schemas"]["OpOutcome"];
export type OpPreview = components["schemas"]["OpPreview"];
export type ChangeEntry = components["schemas"]["ChangeEntry"];

const m = (model: string) => `/api/models/${encodeURIComponent(model)}`;

export const openSession = (model: string, focus: string[], policy = "connected") =>
  postSession(model, focus, policy);
export const getSession = (model: string): Promise<SessionInfo> => fetchSession(model);
export const getChanges = (model: string, signal?: AbortSignal) =>
  api<ChangeEntry[]>(`${m(model)}/changes`, signal);
export const commit = (model: string, expectedPending?: number): Promise<CommitOutcome> =>
  commitSession(model, expectedPending);
export const discard = (model: string, expectedPending?: number) =>
  discardSession(model, expectedPending);

/** Undo the user's own last edit; the server answers 409 when the last change is not theirs. */
export const undo = (model: string) => send<OpOutcome>("POST", `${m(model)}/ops/undo`);

const post = (model: string, op: string, args: Record<string, unknown>) =>
  send<OpOutcome>("POST", `${m(model)}/ops`, { op, args });

const noSession = (e: unknown) =>
  e instanceof ApiError && e.status === 409 && e.detail === "no session";

/**
 * Run one op. With no session open, open one (connected policy, focus = `defaultFocus`, the package of the
 * edited item) and retry exactly once; any other error, and a second "no session", surfaces as ApiError.
 */
export const runOp = (
  model: string,
  op: string,
  args: Record<string, unknown>,
  defaultFocus: string,
): Promise<OpOutcome> => inSession(model, defaultFocus, () => post(model, op, args));

/** A preview, and `cancel` to call when the op will not be run after all. */
export type Previewed = OpPreview & { cancel: () => Promise<void> };

/**
 * What one op would do (its warnings, and what it would delete: a linked association, say): the server runs it and
 * undoes it at once, logging and announcing nothing. A session is opened first when none is, as for `runOp`;
 * `cancel` discards a session opened for the preview (checked against 0 changes, so nothing else is lost).
 */
export async function previewOp(
  model: string,
  op: string,
  args: Record<string, unknown>,
  defaultFocus: string,
): Promise<Previewed> {
  let opened = false;
  const preview = await inSession(
    model,
    defaultFocus,
    () => send<OpPreview>("POST", `${m(model)}/ops/preview`, { op, args }),
    () => {
      opened = true;
    },
  );
  return {
    ...preview,
    cancel: async () => {
      if (opened) await discardSession(model, 0);
    },
  };
}

/** `call`, opening a session first when there is none (`onOpen` is told when this call opened it). */
async function inSession<T>(
  model: string,
  defaultFocus: string,
  call: () => Promise<T>,
  onOpen: () => void = () => {},
): Promise<T> {
  try {
    return await call();
  } catch (e) {
    if (!noSession(e)) throw e;
  }
  try {
    await postSession(model, [defaultFocus], "connected");
  } catch (openError) {
    // A 409 may mean a session opened meanwhile (another tab or op): try the op once more. If it
    // still finds no session, the refusal (e.g. a saved session exists) is the error to show.
    if (!(openError instanceof ApiError && openError.status === 409)) throw openError;
    try {
      return await call();
    } catch (e) {
      throw noSession(e) ? openError : e;
    }
  }
  onOpen();
  return call();
}
