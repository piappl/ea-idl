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

export async function api<T>(path: string): Promise<T> {
  const res = await fetch(path, { credentials: "same-origin" });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // non-JSON error body: keep statusText
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

const m = (model: string) => `/api/models/${encodeURIComponent(model)}`;

export const getModels = () => api<ModelInfo[]>("/api/models");

export const getTree = (model: string, parent?: string) =>
  api<TreeNode[]>(`${m(model)}/tree${parent ? `?parent=${encodeURIComponent(parent)}` : ""}`);

export const getItem = (model: string, guid: string) =>
  api<Details>(`${m(model)}/items/${encodeURIComponent(guid)}`);

export const getDiagram = (model: string, guid: string) =>
  api<DiagramView>(`${m(model)}/diagrams/${encodeURIComponent(guid)}`);
