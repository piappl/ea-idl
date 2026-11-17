import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LiveFollower } from "./live";
import { announceRole, ROLE_CHANNEL, watchRole } from "./role";

class FakeChannel {
  static all: FakeChannel[] = [];
  onmessage: ((m: MessageEvent) => void) | null = null;
  closed = false;
  posted: unknown[] = [];
  constructor(public name: string) {
    FakeChannel.all.push(this);
  }
  postMessage(data: unknown) {
    this.posted.push(data);
    // delivered to every other channel of that name, as in a browser (never to the sender)
    for (const other of FakeChannel.all)
      if (other !== this && other.name === this.name && !other.closed)
        other.onmessage?.({ data } as MessageEvent);
  }
  close() {
    this.closed = true;
  }
}

class FakeSource {
  static all: FakeSource[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    FakeSource.all.push(this);
  }
  addEventListener() {}
  close() {
    this.closed = true;
  }
}

afterEach(() => {
  FakeChannel.all = [];
  FakeSource.all = [];
  vi.unstubAllGlobals();
});

/** A document whose visibility a test sets. */
class FakeDocument extends EventTarget {
  visibilityState: DocumentVisibilityState = "visible";
  set(state: DocumentVisibilityState) {
    this.visibilityState = state;
    this.dispatchEvent(new Event("visibilitychange"));
  }
}
const fakeDocument = () => new FakeDocument() as FakeDocument & Document;

describe("watchRole", () => {
  it("hears another tab's review link (announceRole) and re-checks the role", () => {
    vi.stubGlobal("BroadcastChannel", FakeChannel);
    const changed = vi.fn();
    const stop = watchRole(changed, fakeDocument());
    announceRole(); // the page another tab loaded with ?token=
    expect(FakeChannel.all.map((c) => c.name)).toEqual([ROLE_CHANNEL, ROLE_CHANNEL]);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(FakeChannel.all[1].closed).toBe(true); // the announcing page keeps no channel open
    stop();
    announceRole();
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("re-checks when the tab becomes visible, the fallback without BroadcastChannel", () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const changed = vi.fn();
    const doc = fakeDocument();
    const stop = watchRole(changed, doc);
    announceRole(); // nothing to post on: no error
    doc.set("hidden");
    expect(changed).not.toHaveBeenCalled();
    doc.set("visible");
    expect(changed).toHaveBeenCalledTimes(1);
    stop();
    doc.set("visible");
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("a channel message refetches the role, and the new role reconnects the stream", async () => {
    vi.stubGlobal("BroadcastChannel", FakeChannel);
    vi.stubGlobal("EventSource", FakeSource);
    const qc = new QueryClient();
    let role = "author";
    const getMe = vi.fn(async () => ({ role }));
    const live = new LiveFollower(qc);
    // as App: an observer of ["me"] (keeps it active), its role followed by the stream
    const observer = new QueryObserver(qc, { queryKey: ["me"], queryFn: getMe });
    const unsubscribe = observer.subscribe((r) => live.follow("m", r.data?.role ?? null));
    await vi.waitFor(() => expect(FakeSource.all.map((s) => s.closed)).toEqual([false]));
    // as main.tsx: a message invalidates ["me"]
    const stop = watchRole(() => qc.invalidateQueries({ queryKey: ["me"] }), fakeDocument());
    role = "reviewer";
    announceRole();
    await vi.waitFor(() => expect(FakeSource.all.map((s) => s.closed)).toEqual([true, false]));
    expect(getMe).toHaveBeenCalledTimes(2);
    stop();
    unsubscribe();
    live.close();
  });
});
