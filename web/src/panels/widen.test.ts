import { afterEach, describe, expect, it, vi } from "vitest";
import openapi from "../api/openapi.json";
import { widenFocus } from "./widen";

type Call = { method: string; url: string; body?: unknown; headers?: HeadersInit };

/** fetch mock: `replies` are consumed in order; each is [status, json]. */
function mockFetch(replies: [number, unknown][]) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    calls.push({
      method: init?.method ?? "GET",
      url,
      body: init?.body ? JSON.parse(init.body as string) : undefined,
      headers: init?.headers,
    });
    const [status, body] = replies.shift() ?? [500, { detail: "unexpected call" }];
    return new Response(JSON.stringify(body), { status });
  });
  return calls;
}

const info = (pending: number, focus = ["{P}"], policy = "connected") => ({
  open: true,
  focus,
  policy,
  pending,
  stale: false,
  undoable: false,
  saved: 0,
  // the level a new session runs at (the server's default)
  follow_ons: openapi.components.schemas.SessionInfo.properties.follow_ons.default,
});

afterEach(() => vi.unstubAllGlobals());

describe("widenFocus", () => {
  it("refocuses with changes pending, keeping them and the policy", async () => {
    const wide = info(2, [], "package");
    const calls = mockFetch([
      [200, info(2, ["{P}"], "package")],
      [200, wide],
    ]);
    expect(await widenFocus("m")).toEqual({ kind: "widened", session: wide });
    expect(calls.map((c) => c.method)).toEqual(["GET", "POST"]);
    expect(calls[1].body).toEqual({ refocus: true, focus: [], policy: "package" });
    expect(calls[1].headers).toMatchObject({ "X-Eaedit": "1" });
  });

  it("does nothing for a session already wide, or none", async () => {
    let calls = mockFetch([[200, info(0, [])]]);
    expect(await widenFocus("m")).toEqual({ kind: "noop" });
    expect(calls).toHaveLength(1);
    calls = mockFetch([[200, { ...info(0, []), open: false }]]);
    expect(await widenFocus("m")).toEqual({ kind: "noop" });
    expect(calls).toHaveLength(1);
  });

  it("surfaces the server's refusal", async () => {
    mockFetch([
      [200, info(1)],
      [400, { detail: "boom" }],
    ]);
    await expect(widenFocus("m")).rejects.toThrow("boom");
  });
});
