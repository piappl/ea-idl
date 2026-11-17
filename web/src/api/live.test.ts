import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./client";
import { previewOp, revert, runOp } from "./edit";
import { backoffMs, IDL_QUIET_MS, idlRefresher, keysFor } from "./live";

type Call = { method: string; url: string; body?: unknown };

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

afterEach(() => vi.unstubAllGlobals());

const ev = (type: string, touched: string[] = []) =>
  ({ seq: 1, type, model: "m", touched, actor: null }) as never;

describe("keysFor", () => {
  // the toolbox follows what a diagram shows (a Requirement tool once a Requirement is on it)
  it("invalidates broad keys plus one item key per touched guid", () => {
    expect(keysFor(ev("op", ["{A}", "{B}"]))).toEqual([
      ["tree", "m"],
      ["diagram", "m"],
      ["toolbox", "m"],
      ["diagrams", "m"],
      ["session", "m"],
      ["changes", "m"],
      ["catalogue", "m"],
      ["text", "m"],
      ["review", "m"],
      ["item", "m", "{A}"],
      ["item", "m", "{B}"],
    ]);
  });
  it("a view event invalidates the view settings and the drawing of the diagrams it names", () => {
    expect(keysFor({ model: "m", touched: ["{D}"], type: "view" })).toEqual([
      ["view", "m", "{D}"],
      ["diagram", "m", "{D}"],
    ]);
    expect(keysFor({ model: "m", touched: [], type: "view" })).toEqual([
      ["view", "m"],
      ["diagram", "m"],
    ]);
  });
  it("invalidates every item of the model when nothing is named", () => {
    expect(keysFor(ev("commit"))).toContainEqual(["item", "m"]);
  });
  it("without touched guids on an undo, invalidates all items", () => {
    expect(keysFor(ev("undo"))).toContainEqual(["item", "m"]);
  });
  it("a revert invalidates like an op: the model's broad keys and the items it names", () => {
    expect(keysFor(ev("revert", ["{A}"]))).toEqual(keysFor(ev("op", ["{A}"])));
  });
  it("a comment invalidates the comments only, not the model", () => {
    expect(keysFor(ev("comment", ["{A}"]))).toEqual([["comments", "m"]]);
  });
});

describe("revert", () => {
  it("posts to the change's revert route, naming the change as listed", async () => {
    const calls = mockFetch([[200, { open: true }]]);
    await revert("m", { index: 3, serial: 7, session_id: "ab12" });
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual(["POST /api/models/m/ops/3/revert"]);
    expect(calls[0].body).toEqual({ serial: 7, session_id: "ab12" });
  });
});

describe("idlRefresher", () => {
  it("marks IDL stale at once but refetches it (on screen only) once, after the ops stop", () => {
    vi.useFakeTimers();
    try {
      const calls: string[] = [];
      const qc = {
        invalidateQueries: (f: { queryKey: unknown; refetchType?: string }) =>
          calls.push(`invalidate ${JSON.stringify(f.queryKey)} ${f.refetchType}`),
        refetchQueries: (f: { queryKey: unknown; type?: string; stale?: boolean }) =>
          calls.push(`refetch ${JSON.stringify(f.queryKey)} ${f.type} ${f.stale}`),
      };
      const poke = idlRefresher(qc as never, "m");
      poke();
      vi.advanceTimersByTime(IDL_QUIET_MS - 100);
      poke();
      vi.advanceTimersByTime(IDL_QUIET_MS - 100);
      poke();
      expect(calls.filter((c) => c.startsWith("refetch"))).toEqual([]);
      expect(calls).toEqual(Array(3).fill('invalidate ["idl","m"] none'));
      vi.advanceTimersByTime(IDL_QUIET_MS);
      expect(calls.filter((c) => c.startsWith("refetch"))).toEqual([
        'refetch ["idl","m"] active true',
      ]);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("backoffMs", () => {
  it("doubles from 500 ms and caps at 10 s", () => {
    expect([0, 1, 2, 3, 4, 5, 6, 20].map(backoffMs)).toEqual([
      500, 1000, 2000, 4000, 8000, 10000, 10000, 10000,
    ]);
  });
});

describe("runOp", () => {
  const outcome = { guid: null, index: 0, touched: [], warnings: [] };
  it("runs directly when a session is open", async () => {
    const calls = mockFetch([[200, outcome]]);
    await runOp("m", "rename", { guid: "{A}" }, "{P}");
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("/api/models/m/ops");
    expect(calls[0].body).toEqual({ op: "rename", args: { guid: "{A}" } });
  });
  it("opens a connected session on the default focus on 409 no session, then retries once", async () => {
    const calls = mockFetch([
      [409, { detail: "no session" }],
      [200, { open: true }],
      [200, outcome],
    ]);
    await runOp("m", "rename", {}, "{P}");
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST /api/models/m/ops",
      "POST /api/models/m/session",
      "POST /api/models/m/ops",
    ]);
    expect(calls[1].body).toMatchObject({ focus: ["{P}"], policy: "connected" });
  });
  it("never loops: a second no session surfaces", async () => {
    const calls = mockFetch([
      [409, { detail: "no session" }],
      [200, { open: true }],
      [409, { detail: "no session" }],
    ]);
    await expect(runOp("m", "rename", {}, "{P}")).rejects.toBeInstanceOf(ApiError);
    expect(calls).toHaveLength(3);
  });
  it("surfaces other errors without opening a session", async () => {
    const calls = mockFetch([[409, { detail: "outside focus" }]]);
    await expect(runOp("m", "rename", {}, "{P}")).rejects.toThrow("outside focus");
    expect(calls).toHaveLength(1);
  });
  it("surfaces a refused session open (saved session) as is, never discarding it", async () => {
    const saved =
      "changes from an earlier session are saved: resume or discard them in the top bar";
    const calls = mockFetch([
      [409, { detail: "no session" }],
      [409, { detail: saved }],
      [409, { detail: "no session" }],
    ]);
    await expect(runOp("m", "rename", {}, "{P}")).rejects.toThrow(saved);
    expect(calls.map((c) => c.method)).toEqual(["POST", "POST", "POST"]);
  });
  it("sends the write header on every write", async () => {
    const seen: unknown[] = [];
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      seen.push(init?.headers);
      return new Response(JSON.stringify(outcome), { status: 200 });
    });
    await runOp("m", "rename", {}, "{P}");
    expect(seen[0]).toMatchObject({ "X-Eaedit": "1" });
  });
  it("opens the session on every package of a default focus list", async () => {
    const calls = mockFetch([
      [409, { detail: "no session" }],
      [200, { open: true }],
      [200, outcome],
    ]);
    await runOp("m", "rename", {}, ["{P}", "{Q}"]);
    expect(calls[1].body).toMatchObject({ focus: ["{P}", "{Q}"], policy: "connected" });
  });
  it("outside the focus: asks with the package names, widens the focus and retries once", async () => {
    const refusal = { detail: "outside the focus", outside: ["{T}"] };
    const calls = mockFetch([
      [400, refusal],
      [200, { qualified_name: "Model::core::common::types" }],
      [200, { open: true, focus: ["{P}"], policy: "package" }],
      [200, { open: true }],
      [200, outcome],
    ]);
    const asked: string[] = [];
    const ask = async (q: string) => {
      asked.push(q);
      return true;
    };
    await expect(runOp("m", "rename", {}, "{P}", ask)).resolves.toEqual(outcome);
    expect(asked).toEqual([
      "Model::core::common::types is outside this session's focus — widen to include it and retry?",
    ]);
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST /api/models/m/ops",
      "GET /api/models/m/items/%7BT%7D",
      "GET /api/models/m/session",
      "POST /api/models/m/session",
      "POST /api/models/m/ops",
    ]);
    expect(calls[3].body).toEqual({ refocus: true, focus: ["{P}", "{T}"], policy: "package" });
  });
  it("outside the focus, declined: the refusal surfaces and nothing is widened", async () => {
    const calls = mockFetch([
      [400, { detail: "outside the focus", outside: ["{T}"] }],
      [200, { qualified_name: "Model::T" }],
    ]);
    const err = await runOp("m", "rename", {}, "{P}", async () => false).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.outside).toEqual(["{T}"]);
    expect(calls).toHaveLength(2);
  });
  it("outside the focus again after widening: surfaces, no second prompt", async () => {
    const refusal = { detail: "outside the focus", outside: ["{T}"] };
    mockFetch([
      [400, refusal],
      [200, { qualified_name: "Model::T" }],
      [200, { open: true, focus: ["{P}"], policy: "connected" }],
      [200, { open: true }],
      [400, refusal],
    ]);
    let asked = 0;
    const ask = async () => {
      asked++;
      return true;
    };
    await expect(runOp("m", "rename", {}, "{P}", ask)).rejects.toThrow("outside the focus");
    expect(asked).toBe(1);
  });
  it("retries the op once when the open lost a race with another session", async () => {
    const calls = mockFetch([
      [409, { detail: "no session" }],
      [409, { detail: "a session is already open" }],
      [200, outcome],
    ]);
    await expect(runOp("m", "rename", {}, "{P}")).resolves.toEqual(outcome);
    expect(calls).toHaveLength(3);
  });
});

describe("previewOp", () => {
  const preview = { warnings: [], touched: [], deletes: ["{C}"] };
  it("cancelling a preview that opened the session discards it, checked against 0 changes", async () => {
    const calls = mockFetch([
      [409, { detail: "no session" }],
      [200, { open: true }],
      [200, preview],
      [200, { open: false }],
    ]);
    const p = await previewOp("m", "update_attribute", { attr: "{A}" }, "{P}");
    expect(p.deletes).toEqual(["{C}"]);
    expect(calls[2].url).toBe("/api/models/m/ops/preview");
    await p.cancel();
    expect(`${calls[3].method} ${calls[3].url}`).toBe(
      "DELETE /api/models/m/session?expected_pending=0",
    );
  });
  it("outside the focus: asks, widens the focus and previews again, as runOp does", async () => {
    const calls = mockFetch([
      [400, { detail: "outside the focus", outside: ["{T}"] }],
      [200, { qualified_name: "Model::T" }],
      [200, { open: true, focus: ["{P}"], policy: "package" }],
      [200, { open: true }],
      [200, preview],
    ]);
    const asked: string[] = [];
    const p = await previewOp("m", "update_attribute", { attr: "{A}" }, "{P}", async (q) => {
      asked.push(q);
      return true;
    });
    expect(p.deletes).toEqual(["{C}"]);
    expect(asked).toEqual([
      "Model::T is outside this session's focus — widen to include it and retry?",
    ]);
    expect(calls[3].body).toEqual({ refocus: true, focus: ["{P}", "{T}"], policy: "package" });
    expect(calls[4].url).toBe("/api/models/m/ops/preview");
  });
  it("outside the focus, declined: the preview's refusal surfaces", async () => {
    mockFetch([
      [400, { detail: "outside the focus", outside: ["{T}"] }],
      [200, { qualified_name: "Model::T" }],
    ]);
    const err = await previewOp("m", "x", {}, "{P}", async () => false).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.outside).toEqual(["{T}"]);
  });
  it("a refused preview discards the session it opened, then the refusal surfaces", async () => {
    const calls = mockFetch([
      [409, { detail: "no session" }],
      [200, { open: true }],
      [400, { detail: "eaedit refused" }],
      [200, { open: false }],
    ]);
    const err = await previewOp("m", "x", {}, "{P}").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toContain("eaedit refused");
    expect(`${calls[3].method} ${calls[3].url}`).toBe(
      "DELETE /api/models/m/session?expected_pending=0",
    );
  });
  it("a refused preview in an open session leaves it alone", async () => {
    const calls = mockFetch([[400, { detail: "eaedit refused" }]]);
    await previewOp("m", "x", {}, "{P}").catch(() => {});
    expect(calls).toHaveLength(1);
  });
  it("cancelling a preview in an open session leaves it alone", async () => {
    const calls = mockFetch([[200, preview]]);
    const p = await previewOp("m", "update_attribute", { attr: "{A}" }, "{P}");
    await p.cancel();
    expect(calls).toHaveLength(1);
  });
});
