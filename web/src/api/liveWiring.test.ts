import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { agentText } from "../panels/TopBar";
import { useUi } from "../state";
import { allKeys, attachUndoKey, connectLive, LiveFollower } from "./live";

class FakeSource {
  static all: FakeSource[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  private listeners: Record<string, ((m: MessageEvent) => void)[]> = {};
  constructor(public url: string) {
    FakeSource.all.push(this);
  }
  addEventListener(type: string, fn: (m: MessageEvent) => void) {
    const list = this.listeners[type] ?? [];
    list.push(fn);
    this.listeners[type] = list;
  }
  close() {
    this.closed = true;
  }
  emit(data: unknown) {
    for (const fn of this.listeners.change ?? [])
      fn({ data: JSON.stringify(data) } as MessageEvent);
  }
}

const last = () => FakeSource.all[FakeSource.all.length - 1];
const event = (type: string, touched: string[] = []) => ({
  seq: 1,
  type,
  model: "m",
  touched,
  actor: null,
});

function spyClient() {
  const qc = new QueryClient();
  const spy = vi.spyOn(qc, "invalidateQueries");
  const keys = () => spy.mock.calls.map((c) => (c[0] as { queryKey: unknown[] }).queryKey);
  return { qc, spy, keys };
}

beforeEach(() => {
  FakeSource.all = [];
  vi.stubGlobal("EventSource", FakeSource);
  vi.useFakeTimers();
  useUi.setState({ stale: false, notice: null });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("connectLive", () => {
  it("opens one connection to the model's events and closes it on dispose", () => {
    const { qc } = spyClient();
    const dispose = connectLive("my model", qc);
    expect(FakeSource.all.map((s) => s.url)).toEqual(["/api/models/my%20model/events"]);
    dispose();
    expect(last().closed).toBe(true);
    vi.advanceTimersByTime(60_000);
    expect(FakeSource.all).toHaveLength(1);
  });

  it("a model switch is dispose then connect: one open connection per model", () => {
    const { qc } = spyClient();
    const a = connectLive("a", qc);
    a();
    connectLive("b", qc);
    expect(FakeSource.all.map((s) => [s.url, s.closed])).toEqual([
      ["/api/models/a/events", true],
      ["/api/models/b/events", false],
    ]);
  });

  it("does not invalidate on the first open, but on every reconnect", () => {
    const { qc, spy } = spyClient();
    connectLive("m", qc);
    last().onopen?.();
    expect(spy).not.toHaveBeenCalled();
    last().onerror?.();
    vi.advanceTimersByTime(500);
    expect(FakeSource.all).toHaveLength(2);
    last().onopen?.();
    // every key, and the generated IDL marked stale (refetched later, see idlRefresher)
    expect(spy).toHaveBeenCalledTimes(allKeys("m").length + 1);
  });

  it("an error before the first open still makes the next open a reconnect", () => {
    const { qc, spy } = spyClient();
    connectLive("m", qc);
    last().onerror?.();
    vi.advanceTimersByTime(500);
    last().onopen?.();
    expect(spy).toHaveBeenCalled();
  });

  it("backs off on consecutive errors and resets after an open", () => {
    const { qc } = spyClient();
    connectLive("m", qc);
    for (const wait of [500, 1000, 2000]) {
      last().onerror?.();
      const n = FakeSource.all.length;
      vi.advanceTimersByTime(wait - 1);
      expect(FakeSource.all).toHaveLength(n);
      vi.advanceTimersByTime(1);
      expect(FakeSource.all).toHaveLength(n + 1);
    }
    last().onopen?.();
    last().onerror?.();
    const n = FakeSource.all.length;
    vi.advanceTimersByTime(500);
    expect(FakeSource.all).toHaveLength(n + 1);
  });

  it("an event invalidates its touched items precisely", () => {
    const { qc, keys } = spyClient();
    connectLive("m", qc);
    last().emit(event("op", ["{A}"]));
    expect(keys()).toContainEqual(["item", "m", "{A}"]);
    expect(keys()).not.toContainEqual(["item", "m"]);
  });

  it("stale sets the flag; only session/commit/discard clear it, not an op", () => {
    const { qc } = spyClient();
    connectLive("m", qc);
    last().emit(event("stale"));
    expect(useUi.getState().stale).toBe(true);
    last().emit(event("op", ["{A}"]));
    last().emit(event("undo"));
    expect(useUi.getState().stale).toBe(true);
    for (const type of ["session", "commit", "discard"]) {
      useUi.setState({ stale: true });
      last().emit(event(type));
      expect(useUi.getState().stale).toBe(false);
    }
  });
});

describe("attachUndoKey", () => {
  const key = (init: Record<string, unknown>, target: unknown) => {
    const e = Object.assign(new Event("keydown", { cancelable: true }), {
      key: "z",
      ctrlKey: true,
      ...init,
    });
    Object.defineProperty(e, "target", { value: target });
    return e;
  };
  const undoCalls = () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method} ${url}`);
      return new Response(JSON.stringify({ detail: "the last change is not yours" }), {
        status: 409,
      });
    });
    return calls;
  };
  const flush = () => vi.advanceTimersByTimeAsync(0);

  it("Ctrl+Z on the body calls undo and prevents the default", async () => {
    const calls = undoCalls();
    const target = new EventTarget();
    attachUndoKey("m", new QueryClient(), target);
    const e = key({}, { tagName: "BODY" });
    target.dispatchEvent(e);
    await flush();
    expect(calls).toEqual(["POST /api/models/m/ops/undo"]);
    expect(e.defaultPrevented).toBe(true);
  });

  it("does nothing inside text fields and keeps the default", async () => {
    const calls = undoCalls();
    const target = new EventTarget();
    attachUndoKey("m", new QueryClient(), target);
    for (const el of [
      { tagName: "INPUT" },
      { tagName: "TEXTAREA" },
      { tagName: "SELECT" },
      { tagName: "DIV", isContentEditable: true },
      // the text editor (Monaco) types into its own element: it keeps its own undo
      { tagName: "DIV", closest: (sel: string) => (sel === ".monaco-editor" ? {} : null) },
    ]) {
      const e = key({}, el);
      target.dispatchEvent(e);
      expect(e.defaultPrevented).toBe(false);
    }
    await flush();
    expect(calls).toEqual([]);
  });

  it("ignores key repeat and other combinations", async () => {
    const calls = undoCalls();
    const target = new EventTarget();
    attachUndoKey("m", new QueryClient(), target);
    target.dispatchEvent(key({ repeat: true }, { tagName: "BODY" }));
    target.dispatchEvent(key({ shiftKey: true }, { tagName: "BODY" }));
    target.dispatchEvent(key({ ctrlKey: false }, { tagName: "BODY" }));
    await flush();
    expect(calls).toEqual([]);
  });

  it("a 409 shows the message without the status prefix, then clears it", async () => {
    undoCalls();
    const target = new EventTarget();
    attachUndoKey("m", new QueryClient(), target);
    target.dispatchEvent(key({}, { tagName: "BODY" }));
    await flush();
    expect(useUi.getState().notice).toBe("the last change is not yours");
    await vi.advanceTimersByTimeAsync(4000);
    expect(useUi.getState().notice).toBeNull();
  });

  it("dispose removes the listener and clears the notice", async () => {
    const calls = undoCalls();
    const target = new EventTarget();
    const dispose = attachUndoKey("m", new QueryClient(), target);
    target.dispatchEvent(key({}, { tagName: "BODY" }));
    await flush();
    dispose();
    expect(useUi.getState().notice).toBeNull();
    target.dispatchEvent(key({}, { tagName: "BODY" }));
    await flush();
    expect(calls).toHaveLength(1);
  });
});

describe("agent activity", () => {
  const emitAs = (
    type: string,
    actor: string | null,
    touched: string[] = [],
    items: number | null = null,
  ) => {
    connectLive("m", new QueryClient());
    last().emit({ ...event(type, touched), actor, items });
  };
  beforeEach(() => useUi.setState({ agent: null }));

  it("an op by mcp:<client> sets the chip's state: the items it touched, not their neighbours", () => {
    emitAs("op", "mcp:x", ["a", "b", "c"], 2);
    expect(useUi.getState().agent).toEqual({ client: "x", count: 2 });
  });

  it.each(["undo", "revert"])("a %s by an agent does too", (type) => {
    emitAs(type, "mcp:x", ["a", "b"], 1);
    expect(useUi.getState().agent).toEqual({ client: "x", count: 1 });
  });

  it("an edit that counts no item, or one that took the last back", () => {
    emitAs("op", "mcp:x", ["a"]);
    expect(useUi.getState().agent).toEqual({ client: "x", count: null });
    emitAs("op", "mcp:x", ["a"], 0);
    expect(useUi.getState().agent).toEqual({ client: "x", count: 0 });
  });

  it("the chip's text", () => {
    expect(agentText({ client: "x", count: 1 })).toBe("agent x edited 1 item");
    expect(agentText({ client: "x", count: 3 })).toBe("agent x edited 3 items");
    expect(agentText({ client: "x", count: null })).toBe("agent x edited the model");
    expect(agentText({ client: "x", count: 0 })).toBe("agent x took back its last edit");
  });

  it("the UI's own op, and an agent's commit, show no chip", () => {
    emitAs("op", "ui");
    emitAs("commit", "mcp:x");
    expect(useUi.getState().agent).toBeNull();
  });

  it("the chip clears itself after a few seconds", () => {
    emitAs("op", "mcp:x", ["a"]);
    vi.advanceTimersByTime(8000);
    expect(useUi.getState().agent).toBeNull();
  });

  it("an agent's commit refreshes like the UI's own", () => {
    const { qc, keys } = spyClient();
    connectLive("m", qc);
    last().emit({ ...event("commit"), actor: "mcp:x" });
    expect(keys()).toContainEqual(["session", "m"]);
    expect(keys()).toContainEqual(["tree", "m"]);
  });
});

describe("LiveFollower", () => {
  it("opens the stream once the role is known, and reopens it when /api/me's role changes", () => {
    const { qc } = spyClient();
    const live = new LiveFollower(qc);
    live.follow("m", null);
    expect(FakeSource.all).toHaveLength(0);
    live.follow("m", "author");
    expect(FakeSource.all).toHaveLength(1);
    // the same role asked again: the stream stays
    live.follow("m", "author");
    expect(FakeSource.all).toHaveLength(1);
    // the review link opened in this browser: the server registers the stream anew, with the reviewer's role
    live.follow("m", "reviewer");
    expect(FakeSource.all.map((s) => [s.url, s.closed])).toEqual([
      ["/api/models/m/events", true],
      ["/api/models/m/events", false],
    ]);
    live.close();
    expect(last().closed).toBe(true);
  });

  it("a model switch closes the old model's stream and opens the new one's", () => {
    const { qc } = spyClient();
    const live = new LiveFollower(qc);
    live.follow("a", "author");
    live.follow("b", "author");
    live.follow(null, "author");
    expect(FakeSource.all.map((s) => [s.url, s.closed])).toEqual([
      ["/api/models/a/events", true],
      ["/api/models/b/events", true],
    ]);
  });
});
