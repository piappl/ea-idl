import { afterEach, describe, expect, it, vi } from "vitest";
import { resume } from "./StaleAlert";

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

const info = { open: true, focus: [], policy: "connected", pending: 1, stale: false };
const whole = { kept: 2, total: 2, failing: null, rejected: null };
const partial = {
  kept: 1,
  total: 3,
  failing: "op 2 delete_element(el='X'): not found",
  rejected: "/out/working.rejected-1.yaml",
};

afterEach(() => vi.unstubAllGlobals());

describe("resume", () => {
  it("replays at once when every change would replay", async () => {
    const confirm = vi.fn(() => true);
    vi.stubGlobal("window", { confirm, alert: vi.fn() });
    const calls = mockFetch([
      [200, whole],
      [200, info],
    ]);
    expect(await resume("m")).toEqual(info);
    expect(calls.map((c) => [c.method, c.url])).toEqual([
      ["GET", "/api/models/m/session/resume-preview"],
      ["POST", "/api/models/m/session"],
    ]);
    expect(calls[1].body).toEqual({ resume: true });
    expect(confirm).not.toHaveBeenCalled();
  });

  it("asks before a replay that would drop changes", async () => {
    const confirm = vi.fn(() => true);
    vi.stubGlobal("window", { confirm, alert: vi.fn() });
    const calls = mockFetch([
      [200, partial],
      [200, info],
    ]);
    await resume("m");
    expect(confirm).toHaveBeenCalledWith(
      "Replay will keep 1 of 3 changes; the rest are saved to /out/working.rejected-1.yaml. Continue?",
    );
    expect(calls).toHaveLength(2);
  });

  it("does nothing when the user cancels", async () => {
    vi.stubGlobal("window", { confirm: vi.fn(() => false) });
    const calls = mockFetch([[200, partial]]);
    expect(await resume("m")).toBeNull();
    expect(calls).toHaveLength(1);
  });
});
