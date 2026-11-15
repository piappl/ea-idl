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

/**
 * What one op would do (its warnings: a linked association it would delete, say): the server runs it and undoes
 * it at once, logging and announcing nothing. A session is opened first when none is, as for `runOp`.
 */
export const previewOp = (
  model: string,
  op: string,
  args: Record<string, unknown>,
  defaultFocus: string,
): Promise<OpPreview> =>
  inSession(model, defaultFocus, () =>
    send<OpPreview>("POST", `${m(model)}/ops/preview`, { op, args }),
  );

async function inSession<T>(
  model: string,
  defaultFocus: string,
  call: () => Promise<T>,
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
  return call();
}
