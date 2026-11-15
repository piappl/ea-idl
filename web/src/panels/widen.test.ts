import { afterEach, describe, expect, it, vi } from "vitest";
import { widenFocus } from "./widen";

type Call = { method: string; url: string; body?: unknown };

/** fetch mock: `replies` are consumed in order; each is [status, json]. */
function mockFetch(replies: [number, unknown][]) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    calls.push({
      method: init?.method ?? "GET",
      url,
      body: init?.body ? JSON.parse(init.body as string) : undefined,
    });
    const [status, body] = replies.shift() ?? [500, { detail: "unexpected call" }];
    return new Response(JSON.stringify(body), { status });
  });
  return calls;
}

const info = (pending: number, focus = ["{P}"]) => ({
  open: true,
  focus,
  policy: "connected",
  pending,
  stale: false,
  undoable: false,
});

afterEach(() => vi.unstubAllGlobals());

describe("widenFocus", () => {
  it("refuses with changes pending and touches nothing", async () => {
    const calls = mockFetch([[200, info(2)]]);
    expect(await widenFocus("m")).toEqual({ kind: "pending", pending: 2 });
    expect(calls.map((c) => c.method)).toEqual(["GET"]);
  });

  it("discards with the count it checked, then opens the whole model", async () => {
    const calls = mockFetch([
      [200, info(0)],
      [200, { ...info(0), open: false }],
      [200, info(0, [])],
    ]);
    expect(await widenFocus("m")).toEqual({ kind: "widened" });
    expect(calls[1]).toMatchObject({ method: "DELETE" });
    expect(calls[1].url).toContain("expected_pending=0");
    expect(calls[2].body).toEqual({ focus: [], policy: "connected" });
  });

  it("surfaces the server's mismatch refusal and opens nothing", async () => {
    const detail = "the session has 1 change(s), not 0; reload first";
    const calls = mockFetch([
      [200, info(0)],
      [409, { detail }],
    ]);
    await expect(widenFocus("m")).rejects.toThrow(detail);
    expect(calls.map((c) => c.method)).toEqual(["GET", "DELETE"]);
  });

  it("restores the old scope when opening the wide session fails", async () => {
    const calls = mockFetch([
      [200, info(0)],
      [200, { ...info(0), open: false }],
      [400, { detail: "boom" }],
      [200, info(0)],
    ]);
    await expect(widenFocus("m")).rejects.toThrow("boom");
    expect(calls[3].body).toEqual({ focus: ["{P}"], policy: "connected" });
  });
});
