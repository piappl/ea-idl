import {
  ApiError,
  api,
  type CommitOutcome,
  commitSession,
  discardSession,
  getSession as fetchSession,
  getItem,
  openSession as postSession,
  refocusSession,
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

/**
 * Revert a change as `getChanges` listed it, whoever made it, as if it had never run. Its `serial` and `session_id`
 * go along (a serial counts only in its session), so a list gone stale (another tab undid an earlier change, or a
 * commit started a new session) is a 409 instead of reverting another change. The server answers 400 naming the
 * later change that depends on it (`depends_on`; nothing changes then), 404 for no such change.
 */
export const revert = (
  model: string,
  change: Pick<ChangeEntry, "index" | "serial" | "session_id">,
) =>
  send<SessionInfo>("POST", `${m(model)}/ops/${change.index}/revert`, {
    serial: change.serial,
    session_id: change.session_id,
  });

/** Undo the user's own last edit; the server answers 409 when the last change is not theirs. */
export const undo = (model: string) => send<OpOutcome>("POST", `${m(model)}/ops/undo`);

const post = (model: string, op: string, args: Record<string, unknown>) =>
  send<OpOutcome>("POST", `${m(model)}/ops`, { op, args });

const noSession = (e: unknown) =>
  e instanceof ApiError && e.status === 409 && e.detail === "no session";

/** Asks the user a yes/no question. */
export type Ask = (question: string) => Promise<boolean>;

const confirmAsk: Ask = async (question) => window.confirm(question);

/** The packages' qualified names, for a question (a GUID where the name cannot be had). */
const packageNames = (model: string, guids: string[]) =>
  Promise.all(
    guids.map((g) =>
      getItem(model, g).then(
        (d) => d.qualified_name || d.name || g,
        () => g,
      ),
    ),
  );

const focusList = (focus: string | string[]) => (typeof focus === "string" ? [focus] : focus);

/**
 * `call` in the session (opened first when there is none: connected policy, focus = `defaultFocus`, the package(s)
 * of the edited item). Refused as outside the session's focus (the server names the packages): `ask` whether to
 * widen the focus to them; on yes, refocus (keeping the policy and the changes) and call once more. Any other
 * error, a declined widening, and a second refusal surface as ApiError.
 */
async function widening<T>(
  model: string,
  defaultFocus: string | string[],
  ask: Ask,
  call: () => Promise<T>,
  onOpen?: () => void,
): Promise<T> {
  try {
    return await inSession(model, focusList(defaultFocus), call, onOpen);
  } catch (e) {
    if (!(e instanceof ApiError && e.outside.length > 0)) throw e;
    const names = await packageNames(model, e.outside);
    const many = names.length > 1;
    const question = `${names.join(", ")} ${many ? "are" : "is"} outside this session's focus — widen to include ${many ? "them" : "it"} and retry?`;
    if (!(await ask(question))) throw e;
    const session = await fetchSession(model);
    const focus = [...session.focus, ...e.outside.filter((g) => !session.focus.includes(g))];
    await refocusSession(model, focus, session.policy);
    return call();
  }
}

/** Run one op: in a session opened when there is none, with the focus widened on a yes (see `widening`). */
export const runOp = (
  model: string,
  op: string,
  args: Record<string, unknown>,
  defaultFocus: string | string[],
  ask: Ask = confirmAsk,
): Promise<OpOutcome> => widening(model, defaultFocus, ask, () => post(model, op, args));

export type TextScope = "package" | "diagram";
export type TextView = components["schemas"]["TextView"];
export type TextPlanRequest = components["schemas"]["TextPlanRequest"];
export type TextPlan = components["schemas"]["PlanResultOut"];
export type TextApplyOutcome = components["schemas"]["TextApplyOutcome"];
export type TextError = components["schemas"]["TextErrorOut"];

const textPath = (model: string, scope: TextScope, guid: string) =>
  `${m(model)}/text/${scope}/${encodeURIComponent(guid)}`;

/** A package or diagram as text, with the fingerprints (`base`) to send back with the edited text. */
export const getText = (model: string, scope: TextScope, guid: string, signal?: AbortSignal) =>
  api<TextView>(textPath(model, scope, guid), signal);

/** What an edited text would change (its errors, conflicts and warnings); nothing runs. */
export const planText = (model: string, scope: TextScope, guid: string, body: TextPlanRequest) =>
  send<TextPlan>("POST", `${textPath(model, scope, guid)}/plan`, body);

/**
 * Apply an edited text as one change, in a session opened when there is none (focus `defaultFocus`) and with the
 * focus widened on a yes, as for `runOp`. A text with errors is an ApiError whose `body.errors` lists them.
 */
export const applyText = (
  model: string,
  scope: TextScope,
  guid: string,
  body: TextPlanRequest,
  defaultFocus: string | string[],
  ask: Ask = confirmAsk,
): Promise<TextApplyOutcome> =>
  widening(model, defaultFocus, ask, () =>
    send<TextApplyOutcome>("POST", `${textPath(model, scope, guid)}/apply`, body),
  );

/** The text errors a refused apply carries (none for any other refusal). */
export function refusalErrors(e: unknown): TextError[] {
  const errors = e instanceof ApiError ? (e.body as { errors?: unknown } | null)?.errors : null;
  return Array.isArray(errors) ? (errors as TextError[]) : [];
}

/** A preview, and `cancel` to call when the op will not be run after all. */
export type Previewed = OpPreview & { cancel: () => Promise<void> };

/**
 * What one op would do (its warnings, and what it would delete: a linked association, say): the server runs it and
 * undoes it at once, logging and announcing nothing. A session is opened first when none is, and the focus widened
 * on a yes, as for `runOp`; `cancel` discards a session opened for the preview (checked against 0 changes, so
 * nothing else is lost), and so does a preview that fails.
 */
export async function previewOp(
  model: string,
  op: string,
  args: Record<string, unknown>,
  defaultFocus: string | string[],
  ask: Ask = confirmAsk,
): Promise<Previewed> {
  let opened = false;
  const discardOpened = async () => {
    if (opened) await discardSession(model, 0);
  };
  let preview: OpPreview;
  try {
    preview = await widening(
      model,
      defaultFocus,
      ask,
      () => send<OpPreview>("POST", `${m(model)}/ops/preview`, { op, args }),
      () => {
        opened = true;
      },
    );
  } catch (e) {
    // a refused preview leaves no empty session of its own behind (checked against 0 changes)
    await discardOpened().catch(() => {});
    throw e;
  }
  return { ...preview, cancel: discardOpened };
}

/** `call`, opening a session first when there is none (`onOpen` is told when this call opened it). */
async function inSession<T>(
  model: string,
  defaultFocus: string[],
  call: () => Promise<T>,
  onOpen: () => void = () => {},
): Promise<T> {
  try {
    return await call();
  } catch (e) {
    if (!noSession(e)) throw e;
  }
  try {
    await postSession(model, defaultFocus, "connected");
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
