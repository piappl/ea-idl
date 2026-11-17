"""Change events over server-sent events, on a real server (a streaming TestClient can hang on an endless stream)."""

import contextlib
import json
import queue
import socket
import threading
import time
from datetime import datetime, timedelta

import httpx
from ui_server import serve

from eaedit import Session
from eaedit.resolve import guid_of

API = "/api/models/nafv4"
DATA = "Model::core::data"
STORE = "Model::core::data::Store"


def _guid(model_copy, name, kinds=("element",)):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find(name, kinds=kinds)))
    finally:
        s.backend.close()


class Listener:
    """Reads the ``change`` events of one SSE stream into a queue, in a background thread.

    A plain socket rather than an HTTP client: ``close`` shuts it down, which wakes the blocked reader at once (an
    HTTP client's stream cannot be closed from another thread)."""

    def __init__(self, app, base: str, model: str = "nafv4") -> None:
        self.events: queue.Queue = queue.Queue()
        self.status: int | None = None
        host, port = base.removeprefix("http://").split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        request = (
            f"GET /api/models/{model}/events?token=t HTTP/1.1\r\nHost: {host}\r\nAccept: text/event-stream\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        # The server subscribes before it answers, so once the headers are in, every later event will arrive.
        self.stream = self.sock.makefile("rb")
        self.status = int(self.stream.readline().split()[1])
        while self.stream.readline() not in (b"\r\n", b""):
            pass
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        kind = None
        with contextlib.suppress(OSError), self.stream as stream:
            for raw in stream:  # chunk-size lines of the chunked body are neither ``event:`` nor ``data:``
                line = raw.decode().rstrip("\r\n")
                if line.startswith("event:"):
                    kind = line.split(":", 1)[1].strip()
                elif line.startswith("data:") and kind == "change":
                    self.events.put(json.loads(line.split(":", 1)[1]))
                elif not line:
                    kind = None

    def next(self, timeout: float = 10) -> dict:
        return self.events.get(timeout=timeout)

    def close(self) -> None:
        """Hang up: the server notices the disconnect and drops the subscriber."""
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()
        self.thread.join(10)


def _client(base: str) -> httpx.Client:
    return httpx.Client(base_url=base, params={"token": "t"}, headers={"X-Eaedit": "1"}, timeout=30)


def test_events_stream(app, model_copy):
    store = _guid(model_copy, STORE)
    with serve(app) as base, _client(base) as http:
        assert http.post(f"{API}/session", json={"focus": [DATA], "policy": "package"}).status_code == 200
        first, second = Listener(app, base), Listener(app, base)
        try:
            r = http.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "name": "Shop"}})
            assert r.status_code == 200, r.text
            for listener in (first, second):
                event = listener.next()
                assert event["type"] == "op" and event["actor"] == "ui" and event["model"] == "nafv4"
                assert store in event["touched"]
            assert first.status == second.status == 200
            assert http.post(f"{API}/ops/undo").status_code == 200
            undo = first.next()
            assert undo["type"] == "undo" and store in undo["touched"] and undo["seq"] > event["seq"]
            assert http.delete(f"{API}/session").status_code == 200
            assert first.next()["type"] == "discard"
        finally:
            first.close()
            second.close()


def test_failed_op_sends_no_event(app, model_copy):
    store = _guid(model_copy, STORE)
    with serve(app) as base, _client(base) as http:
        http.post(f"{API}/session", json={"focus": [DATA], "policy": "package"})
        listener = Listener(app, base)
        try:
            r = http.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "bogus": 1}})
            assert r.status_code == 400
            assert http.delete(f"{API}/session").status_code == 200
            assert listener.next()["type"] == "discard"  # the first event: the failed op sent none
        finally:
            listener.close()


def test_subscriber_removed_on_disconnect(app):
    with serve(app) as base:
        listener = Listener(app, base)
        assert app.state.events.subscribers("nafv4") == 1
        listener.close()
        deadline = time.monotonic() + 10
        while app.state.events.subscribers("nafv4"):
            assert time.monotonic() < deadline, "subscriber not removed"
            time.sleep(0.05)


def test_unknown_model_events_404(app):
    with serve(app) as base, _client(base) as http:
        assert http.get("/api/models/typo/events").status_code == 404


def test_events_need_token(app):
    with serve(app) as base, httpx.Client(base_url=base) as http:
        assert http.get(f"{API}/events").status_code == 401


def _commit_elsewhere(model_copy, store):
    other = Session.open(model_copy, focus=[], policy="off")
    other.run("update_element", el=store, notes="changed elsewhere")
    other.commit()
    other.backend.close()


def _wait_looks(app, count: int) -> None:
    """Until the stale watcher has completed ``count`` more full looks at the model files."""
    target = app.state.watcher.looks + count
    deadline = time.monotonic() + 10
    while app.state.watcher.looks < target:
        assert time.monotonic() < deadline, "the stale watcher stopped looking"
        time.sleep(0.02)


def test_stale_event_with_session(app, model_copy):
    app.state.stale_interval = 0.1
    store = _guid(model_copy, STORE)
    with serve(app) as base, _client(base) as http:
        http.post(f"{API}/session", json={"focus": [DATA], "policy": "package"})
        listener = Listener(app, base)
        try:
            _commit_elsewhere(model_copy, store)
            event = listener.next()
            assert event["type"] == "stale" and event["actor"] is None
            _wait_looks(app, 3)
            assert listener.events.empty()  # sent once, when it flips
        finally:
            listener.close()


def test_stale_event_without_session(app, model_copy):
    app.state.stale_interval = 0.1
    store = _guid(model_copy, STORE)
    with serve(app) as base, _client(base) as http:
        http.get(f"{API}/tree")
        listener = Listener(app, base)
        try:
            _wait_looks(app, 2)  # one full look began after the listener: it has seen the file as it is
            _commit_elsewhere(model_copy, store)
            assert listener.next()["type"] == "stale"
            assert http.get(f"{API}/items/{store}").json()["notes"] == "changed elsewhere"
        finally:
            listener.close()


def test_dropped_author_counts_for_the_grace_period(monkeypatch):
    """An author stream that closed keeps counting as attached for ``AUTHOR_GRACE_S``: a reconnect gap never lets an
    agent end the session. A reviewer's closed stream does not count."""
    import asyncio

    from eaedit.ui import events

    async def go():
        bus = events.EventBus()
        author = bus.subscribe("m", role="author")
        reviewer = bus.subscribe("m", role="reviewer")
        assert bus.author_subscribers("m") == 1
        author.close()
        reviewer.close()
        author.close()  # idempotent: counted once
        assert bus.subscribers("m") == 0
        assert bus.author_subscribers("m") == 1
        assert bus.author_subscribers("other") == 0
        monkeypatch.setattr(events, "AUTHOR_GRACE_S", 0.2)
        await asyncio.sleep(0.3)
        assert bus.author_subscribers("m") == 0

    asyncio.run(go())


def test_dropped_author_streams_are_pruned_on_each_drop(monkeypatch):
    """The drop times kept for the grace period are pruned as each stream drops, not only when an agent asks
    ``author_subscribers``: reconnects do not grow them."""
    import asyncio

    from eaedit.ui import events

    now = [1000.0]
    monkeypatch.setattr(events.time, "monotonic", lambda: now[0])

    async def go():
        bus = events.EventBus()
        for _ in range(50):
            bus.subscribe("m", role="author").close()
            now[0] += events.AUTHOR_GRACE_S + 1
        assert len(bus._dropped["m"]) == 1

    asyncio.run(go())


def _published(app, monkeypatch) -> list:
    """The events ``app`` publishes from here on."""
    seen: list = []
    bus = app.state.events
    publish = bus.publish

    def record(event):
        seen.append(event)
        return publish(event)

    monkeypatch.setattr(bus, "publish", record)
    return seen


def test_ui_element_rename_and_back_cancels_with_a_ticking_clock(app, client, model_copy, monkeypatch):
    """An element renamed and renamed back through the ops route is no change at all, though each stamped a new
    ModifiedDate: the change list and the review are empty, the event counts no item, the model changes nothing."""
    import eaedit.session

    now = [datetime(2026, 1, 2, 3, 4, 5)]

    def clock():
        now[0] += timedelta(seconds=1)
        return now[0]

    monkeypatch.setattr(eaedit.session, "_local_clock", lambda timezone: clock)
    store = _guid(model_copy, STORE)
    assert client.post(f"{API}/session", json={"focus": ["Model::core"], "policy": "package"}).status_code == 200
    seen = _published(app, monkeypatch)
    for name in ("Store2", "Store"):
        r = client.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "name": name}})
        assert r.status_code == 200, r.text
    assert seen[-1].type == "op" and seen[-1].items == 0
    assert client.get(f"{API}/changes").json() == []
    assert client.get(f"{API}/review").json()["pending"] == 0
    session = app.state.models.get("nafv4").session
    assert session.log == [] and session.changes().is_empty()


def test_ui_events_count_the_items_the_change_touched(app, client, model_copy, monkeypatch):
    """``items``: how many items the change itself touched, before their neighbours are added to ``touched``; 0 for
    an edit that took the last one back (nothing is left of either), None when no item is counted."""
    store = _guid(model_copy, STORE)
    assert client.post(f"{API}/session", json={"focus": ["Model::core"], "policy": "package"}).status_code == 200
    seen = _published(app, monkeypatch)
    attr = client.get(f"{API}/items/{store}").json()["attributes"][0]
    r = client.post(f"{API}/ops", json={"op": "update_attribute", "args": {"attr": attr["guid"], "name": "renamed"}})
    assert r.status_code == 200, r.text
    op = seen[-1]
    assert op.type == "op" and op.items == 1 and len(op.touched) > 1  # the attribute; its element is a neighbour
    r = client.post(f"{API}/ops", json={"op": "update_attribute", "args": {"attr": attr["guid"], "name": attr["name"]}})
    assert r.status_code == 200, r.text
    assert seen[-1].type == "op" and seen[-1].items == 0  # renamed back: the change is gone
    # a tag is no item of its own (its row's GUID is not counted): the element it is on is the one
    r = client.post(f"{API}/ops", json={"op": "set_tag", "args": {"target": store, "name": "extra", "value": "1"}})
    assert r.status_code == 200, r.text
    assert seen[-1].items == 1
    client.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "notes": "n"}})
    assert client.post(f"{API}/ops/undo").status_code == 200
    assert seen[-1].type == "undo" and seen[-1].items == 1
    assert client.delete(f"{API}/session").status_code == 200
    assert seen[-1].type == "discard" and seen[-1].items is None
