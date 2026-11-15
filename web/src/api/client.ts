import type { components } from "./types";

type S = components["schemas"];
export type ModelInfo = S["ModelInfo"];
export type TreeNode = S["TreeNode"];
export type Details = S["Details"];
export type DiagramView = S["DiagramView"];

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
  ) {
    super(`${status}: ${detail}`);
    this.name = "ApiError";
  }
}

export async function api<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { credentials: "same-origin", signal });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (body?.detail !== undefined) detail = JSON.stringify(body.detail);
    } catch {
      // non-JSON error body: keep statusText
    }
    throw new ApiError(res.status, detail);
  }
  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiError(res.status, "response body is not JSON");
  }
}

const m = (model: string) => `/api/models/${encodeURIComponent(model)}`;

export const getModels = (signal?: AbortSignal) => api<ModelInfo[]>("/api/models", signal);

export const getTree = (model: string, parent?: string, signal?: AbortSignal) =>
  api<TreeNode[]>(
    `${m(model)}/tree${parent ? `?parent=${encodeURIComponent(parent)}` : ""}`,
    signal,
  );

export const getItem = (model: string, guid: string, signal?: AbortSignal) =>
  api<Details>(`${m(model)}/items/${encodeURIComponent(guid)}`, signal);

export const getDiagram = (model: string, guid: string, signal?: AbortSignal) =>
  api<DiagramView>(`${m(model)}/diagrams/${encodeURIComponent(guid)}`, signal);

export const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));
