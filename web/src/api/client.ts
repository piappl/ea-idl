import type { components } from "./types";

type S = components["schemas"];
export type ModelInfo = S["ModelInfo"];
export type Me = S["Me"];
export type TreeNode = S["TreeNode"];
export type Details = S["Details"];
export type DiagramView = S["DiagramView"];
export type DiagramEntry = S["DiagramEntry"];
export type SessionInfo = S["SessionInfo"];
export type CommitOutcome = S["CommitOutcome"];
export type ResumePreview = S["ResumePreview"];
export type ViewSettings = S["DiagramViewSettings"];
export type Toolbox = S["Toolbox"];
export type Tool = S["Tool"];
export type DropChoice = S["DropChoice"];
export type Operand = S["Operand"];
export type Review = S["Review"];
export type ReviewDiagram = S["ReviewDiagram"];
export type IdlItem = S["IdlItem"];
export type IdlReview = S["IdlReview"];
export type Comment = S["Comment"];
export type CommentIn = S["CommentIn"];

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    /** For an edit outside the session's focus: GUIDs of the packages a wider focus would need. */
    public outside: string[] = [],
    /** The JSON error body as sent (a text refusal's `errors`, say); undefined when it was not JSON. */
    public body: unknown = undefined,
  ) {
    super(`${status}: ${detail}`);
    this.name = "ApiError";
  }
}

async function failure(res: Response): Promise<ApiError> {
  let detail = res.statusText;
  let outside: string[] = [];
  let body: unknown;
  try {
    body = await res.json();
    const b = body as { detail?: unknown; outside?: unknown } | null;
    if (typeof b?.detail === "string") detail = b.detail;
    else if (b?.detail !== undefined) detail = JSON.stringify(b.detail);
    if (Array.isArray(b?.outside)) {
      outside = b.outside.filter((g: unknown): g is string => typeof g === "string");
    }
  } catch {
    // non-JSON error body: keep statusText
  }
  return new ApiError(res.status, detail, outside, body);
}

export async function api<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { credentials: "same-origin", signal });
  if (!res.ok) throw await failure(res);
  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiError(res.status, "response body is not JSON");
  }
}

/** The 403 detail of a write the server refused because this page is on the read-only review link. */
export const READ_ONLY = "read-only review link";

let readOnlyRefused: () => void = () => {};
/**
 * Called when a write is refused as a reviewer's: this page thought it was the author's, but the browser has since
 * opened the review link (one role per browser), so the role is to be asked again.
 */
export function onReadOnlyRefusal(fn: () => void) {
  readOnlyRefused = fn;
}

/** The header the server requires on every write (a page on another site cannot send it: CSRF guard). */
export const WRITE_HEADER = { "X-Eaedit": "1" };

export async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers:
      body === undefined ? WRITE_HEADER : { ...WRITE_HEADER, "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const e = await failure(res);
    if (e.status === 403 && e.detail === READ_ONLY) readOnlyRefused();
    throw e;
  }
  return (await res.json()) as T;
}

/** Why `path` did not load as an image: the server's error, else a generic message. */
export async function loadError(path: string): Promise<string> {
  try {
    const res = await fetch(path, { credentials: "same-origin" });
    return res.ok ? "the image could not be shown" : (await failure(res)).message;
  } catch (e) {
    return errorMessage(e);
  }
}

const m = (model: string) => `/api/models/${encodeURIComponent(model)}`;

export const getModels = (signal?: AbortSignal) => api<ModelInfo[]>("/api/models", signal);

/** The viewer's role: the author, or a reviewer on the read-only review link. */
export const getMe = (signal?: AbortSignal) => api<Me>("/api/me", signal);

export const getTree = (model: string, parent?: string, signal?: AbortSignal) =>
  api<TreeNode[]>(
    `${m(model)}/tree${parent ? `?parent=${encodeURIComponent(parent)}` : ""}`,
    signal,
  );

export const getItem = (model: string, guid: string, signal?: AbortSignal) =>
  api<Details>(`${m(model)}/items/${encodeURIComponent(guid)}`, signal);

export const diagramSvgPath = (model: string, guid: string) =>
  `${m(model)}/diagrams/${encodeURIComponent(guid)}/svg`;

export const getDiagram = (model: string, guid: string, signal?: AbortSignal) =>
  api<DiagramView>(`${m(model)}/diagrams/${encodeURIComponent(guid)}`, signal);

/** What the canvas offers on the diagram: element, note and connector tools in sections, and reading problems. */
export const getToolbox = (model: string, guid: string, signal?: AbortSignal) =>
  api<Toolbox>(`${m(model)}/diagrams/${encodeURIComponent(guid)}/toolbox`, signal);

const viewPath = (model: string, guid: string) =>
  `${m(model)}/diagrams/${encodeURIComponent(guid)}/view`;

/** How the diagram is shown (kept next to the model, never in it): connectors drawn separately, notes on shapes. */
export const getViewSettings = (model: string, guid: string, signal?: AbortSignal) =>
  api<ViewSettings>(viewPath(model, guid), signal);

export const putViewSettings = (model: string, guid: string, settings: ViewSettings) =>
  send<ViewSettings>("PUT", viewPath(model, guid), settings);

export const getDiagrams = (model: string, signal?: AbortSignal) =>
  api<DiagramEntry[]>(`${m(model)}/diagrams`, signal);

export const getSession = (model: string, signal?: AbortSignal) =>
  api<SessionInfo>(`${m(model)}/session`, signal);

/** Open the model's editing session; `focus` are package GUIDs, [] meaning the whole model. */
export const openSession = (model: string, focus: string[], policy = "connected") =>
  send<SessionInfo>("POST", `${m(model)}/session`, { focus, policy });

/**
 * Resume the session saved in the working file (after a server restart), with its saved focus and policy; on an
 * open session whose model changed on disk, replay its changes onto the new file.
 */
export const resumeSession = (model: string) =>
  send<SessionInfo>("POST", `${m(model)}/session`, { resume: true });

/** What resuming (or replaying a stale session) would keep, from a dry run on the server; nothing changes. */
export const getResumePreview = (model: string) =>
  api<ResumePreview>(`${m(model)}/session/resume-preview`);

/** Give the open session a new focus (and policy), keeping its pending changes. */
export const refocusSession = (model: string, focus: string[], policy?: string | null) =>
  send<SessionInfo>("POST", `${m(model)}/session`, {
    refocus: true,
    focus,
    policy: policy ?? null,
  });

const expecting = (n?: number) => (n === undefined ? "" : `?expected_pending=${n}`);

/**
 * Discard the session, or the saved one when none is open. `expectedPending`: the change count the user was
 * shown; the server refuses (409) when it differs.
 */
export const discardSession = (model: string, expectedPending?: number) =>
  send<SessionInfo>("DELETE", `${m(model)}/session${expecting(expectedPending)}`);

/** `expectedPending`: the change count the user confirmed; the server refuses (409) when it differs. */
export const commitSession = (model: string, expectedPending?: number) =>
  send<CommitOutcome>("POST", `${m(model)}/session/commit${expecting(expectedPending)}`);

/** The session's changes grouped by item, with the diagrams each affects, integrity issues and warnings. */
export const getReview = (model: string, signal?: AbortSignal) =>
  api<Review>(`${m(model)}/review`, signal);

/** Diagram `guid` as the session started (`before`) or as it has it now (`after`), with change marks; `change`
 * (a serial): only the marks of what that change touched. */
export const getReviewDiagram = (
  model: string,
  guid: string,
  side: "before" | "after",
  change: number | null,
  signal?: AbortSignal,
) =>
  api<ReviewDiagram>(
    `${m(model)}/review/diagrams/${encodeURIComponent(guid)}?side=${side}${change === null ? "" : `&change=${change}`}`,
    signal,
  );

/** The IDL diff of the session's changes, per eaidl config (slow: the IDL is generated). */
export const getReviewIdl = (model: string, signal?: AbortSignal) =>
  api<IdlReview>(`${m(model)}/review/idl`, signal);

/** The generated IDL of an element or attribute (slow: the IDL is generated). */
export const getItemIdl = (model: string, guid: string, signal?: AbortSignal) =>
  api<IdlItem>(`${m(model)}/items/${encodeURIComponent(guid)}/idl`, signal);

/** Every comment of the model (or of the change package under review), oldest first. */
export const getComments = (model: string, signal?: AbortSignal) =>
  api<Comment[]>(`${m(model)}/comments`, signal);

/** Comment on a change (`{serial, session_id}`) or an item (`{guid}`); `name` is the commenter's display name. */
export const postComment = (model: string, body: CommentIn) =>
  send<Comment>("POST", `${m(model)}/comments`, body);

export const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));
