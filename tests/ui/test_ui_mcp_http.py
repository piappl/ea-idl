"""MCP over streamable HTTP at ``/mcp`` on the UI's server: one registry, one lock, one event bus, bearer-only access.

Real uvicorn server in a background thread, the SDK's streamable-HTTP client."""

import asyncio
import contextlib
import json
import queue
import shutil
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest

pytest.importorskip("mcp")

import httpx2  # noqa: E402
from click.testing import CliRunner  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402
from mcp.client import Client  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402
from mcp_types import Implementation  # noqa: E402
from ui_server import serve  # noqa: E402

from eaedit import Session  # noqa: E402
from eaedit.cli import cli  # noqa: E402
from eaedit.mcp.models import Models  # noqa: E402
from eaedit.mcp.server import STALE  # noqa: E402
from eaedit.mcp.workspace import Config  # noqa: E402
from eaedit.resolve import guid_of  # noqa: E402
from eaedit.ui.app import create_app  # noqa: E402

API = "/api/models/nafv4"
CORE = "Model::core"
STORE = "Model::core::data::Store"
AUTHOR, REVIEWER = "t", "r"
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}},
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
CONFIG = Path(__file__).parent.parent / "data" / "config.yaml"


@pytest.fixture
def mcp_app(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    return create_app(models, AUTHOR, review_token=REVIEWER)


def _guid(model_copy, name):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find(name, kinds=("element",))))
    finally:
        s.backend.close()


class Listener:
    """The ``change`` events of one SSE stream (opened with ``token``), read into a queue in a background thread."""

    def __init__(self, base: str, token: str = AUTHOR, model: str = "nafv4") -> None:
        self.events: queue.Queue = queue.Queue()
        host, port = base.removeprefix("http://").split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        request = f"GET /api/models/{model}/events?token={token} HTTP/1.1\r\nHost: {host}\r\nAccept: text/event-stream\r\n\r\n"
        self.sock.sendall(request.encode())
        self.stream = self.sock.makefile("rb")
        self.status = int(self.stream.readline().split()[1])
        while self.stream.readline() not in (b"\r\n", b""):
            pass
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        kind = None
        with contextlib.suppress(OSError), self.stream as stream:
            for raw in stream:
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
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()
        self.thread.join(10)


def _ui(base: str, token: str = AUTHOR) -> httpx.Client:
    return httpx.Client(base_url=base, params={"token": token}, headers={"X-Eaedit": "1"}, timeout=30)


def _agent(base: str, calls, token: str = AUTHOR, name: str = "test-agent"):
    """Call the MCP tools in order over streamable HTTP; (is_error, text) per call."""

    async def go():
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30)
        transport = streamable_http_client(f"{base}/mcp", http_client=http)
        out = []
        async with http, Client(transport, client_info=Implementation(name=name, version="1")) as session:
            for tool, args in calls:
                result = await session.call_tool(tool, args)
                out.append((result.is_error, "\n".join(c.text for c in result.content)))
        return out

    return asyncio.run(go())


def _wait_subscribers(app, count: int, role: str | None = None) -> None:
    deadline = time.monotonic() + 10
    events = app.state.events
    while (events.author_subscribers("nafv4") if role == "author" else events.subscribers("nafv4")) != count:
        assert time.monotonic() < deadline, "subscriber count never settled"
        time.sleep(0.02)


def _rename(guid: str, name: str) -> tuple[str, dict]:
    return ("edit", {"op": "update_element", "args": {"el": guid, "name": name}})


def test_agent_edit_reaches_ui(mcp_app, model_copy):
    store = _guid(model_copy, STORE)
    with serve(mcp_app) as base:
        listener = Listener(base)
        try:
            results = _agent(base, [("open_session", {"focus": [CORE]}), _rename(store, "Depot")])
            assert not any(err for err, _ in results), results
            assert listener.next()["type"] == "session"
            event = listener.next()
            assert event["type"] == "op"
            assert event["actor"] == "mcp:test-agent"
            assert store in event["touched"]
        finally:
            listener.close()
        with _ui(base) as ui:
            review = ui.get(f"{API}/review").json()
        actors = [c["actor"] for g in review["groups"] for c in g["changes"]]
        assert "mcp:test-agent" in actors


def test_note_neighbours_are_added(mcp_app, model_copy):
    """An attribute's change also names its element, as the UI's own events do."""
    with serve(mcp_app) as base:
        with _ui(base) as ui:
            assert ui.post(f"{API}/session", json={"focus": [CORE]}).status_code == 200
            store = _guid(model_copy, STORE)
            attr = ui.get(f"{API}/items/{store}").json()["attributes"][0]["guid"]
        listener = Listener(base)
        try:
            results = _agent(base, [("edit", {"op": "update_attribute", "args": {"attr": attr, "name": "renamed"}})])
            assert not any(err for err, _ in results), results
            event = listener.next()
            assert event["type"] == "op"
            assert attr in event["touched"] and store in event["touched"]
            assert event["items"] == 1  # the attribute itself; its element is a neighbour
            results = _agent(base, [("edit", {"op": "set_tag", "args": {"target": store, "name": "x", "value": "1"}})])
            assert not any(err for err, _ in results), results
            assert listener.next()["items"] == 1  # the element: its new tag row's GUID is no item
        finally:
            listener.close()


def test_agent_event_items_for_a_cancelled_edit(mcp_app, model_copy):
    """An agent's edit that takes its last one back (renamed, then renamed back) leaves no change: ``items`` 0."""
    with serve(mcp_app) as base:
        with _ui(base) as ui:
            assert ui.post(f"{API}/session", json={"focus": [CORE]}).status_code == 200
            attr = ui.get(f"{API}/items/{_guid(model_copy, STORE)}").json()["attributes"][0]
        listener = Listener(base)
        try:
            rename = lambda name: ("edit", {"op": "update_attribute", "args": {"attr": attr["guid"], "name": name}})  # noqa: E731
            results = _agent(base, [rename("renamed"), rename(attr["name"])])
            assert not any(err for err, _ in results), results
            first, second = listener.next(), listener.next()
            assert (first["type"], first["items"]) == ("op", 1)
            assert (second["type"], second["items"]) == ("op", 0)
            with _ui(base) as ui:
                assert ui.get(f"{API}/review").json()["pending"] == 0
        finally:
            listener.close()


def test_ui_edit_reaches_agent(mcp_app, model_copy):
    store = _guid(model_copy, STORE)
    with serve(mcp_app) as base:
        with _ui(base) as ui:
            assert ui.post(f"{API}/session", json={"focus": [CORE]}).status_code == 200
            r = ui.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "name": "Warehouse"}})
            assert r.status_code == 200, r.text
        [(err, text)] = _agent(base, [("preview", {})])
        assert not err, text
        assert "Warehouse" in text
        assert STALE not in text


def test_commit_refused_while_author_ui_attached(mcp_app, model_copy, monkeypatch):
    from eaedit.ui import events

    monkeypatch.setattr(events, "AUTHOR_GRACE_S", 0)  # the grace period has its own test
    store = _guid(model_copy, STORE)
    with serve(mcp_app) as base:
        before = model_copy.read_bytes()
        assert not any(e for e, _ in _agent(base, [("open_session", {"focus": [CORE]}), _rename(store, "Depot")]))
        listener = Listener(base)
        try:
            _wait_subscribers(mcp_app, 1, "author")
            [(err, text)] = _agent(base, [("commit", {})])
            assert err and "awaiting review in the UI" in text
            assert model_copy.read_bytes() == before
            assert mcp_app.state.models.get("nafv4").session is not None
        finally:
            listener.close()
        _wait_subscribers(mcp_app, 0)
        [(err, text)] = _agent(base, [("commit", {})])
        assert not err, text
        assert mcp_app.state.models.get("nafv4").session is None

        # a reviewer's stream does not hold the agent back
        assert not any(e for e, _ in _agent(base, [("open_session", {"focus": [CORE]}), _rename(store, "Shed")]))
        reviewer = Listener(base, token=REVIEWER)
        try:
            _wait_subscribers(mcp_app, 1)
            assert mcp_app.state.events.author_subscribers("nafv4") == 0
            [(err, text)] = _agent(base, [("commit", {})])
            assert not err, text
        finally:
            reviewer.close()


def test_commit_refused_in_the_author_grace_period(mcp_app, model_copy, monkeypatch):
    """A dropped author stream counts as attached for ``AUTHOR_GRACE_S``: a reconnect gap lets no commit through."""
    from eaedit.ui import events

    store = _guid(model_copy, STORE)
    with serve(mcp_app) as base:
        assert not any(e for e, _ in _agent(base, [("open_session", {"focus": [CORE]}), _rename(store, "Depot")]))
        listener = Listener(base)
        _wait_subscribers(mcp_app, 1, "author")
        listener.close()
        _wait_subscribers(mcp_app, 0)
        [(err, text)] = _agent(base, [("commit", {})])
        assert err and "awaiting review in the UI" in text
        assert mcp_app.state.models.get("nafv4").session is not None
        monkeypatch.setattr(events, "AUTHOR_GRACE_S", 0.2)
        time.sleep(0.3)
        [(err, text)] = _agent(base, [("commit", {})])
        assert not err, text
        assert mcp_app.state.models.get("nafv4").session is None


@pytest.fixture
def idl_app(model_copy):
    models = Models()
    models.add(Config(model=model_copy, idl_configs=[CONFIG]), name="nafv4", default=True)
    return create_app(models, AUTHOR, review_token=REVIEWER)


def _slow_generate(monkeypatch) -> threading.Event:
    """Each eaidl generation takes 2 s longer; the event is set when the first starts."""
    from eaedit.mcp import idl as gen

    real, entered = gen._generate, threading.Event()

    def slow(*args, **kwargs):
        entered.set()
        time.sleep(2)
        return real(*args, **kwargs)

    monkeypatch.setattr(gen, "_generate", slow)
    return entered


@pytest.mark.parametrize("call", [("preview", {"idl": True}), ("idl_diff", {}), ("idl", {})])
def test_agent_idl_does_not_hold_the_lock(idl_app, model_copy, monkeypatch, call):
    """While a tool generates IDL, a UI write goes through; the reply is of the version taken before it."""
    store = _guid(model_copy, STORE)
    with serve(idl_app) as base:
        assert not any(e for e, _ in _agent(base, [("open_session", {"focus": [CORE]}), _rename(store, "Depot")]))
        entered = _slow_generate(monkeypatch)
        got: dict = {}
        agent = threading.Thread(target=lambda: got.setdefault("reply", _agent(base, [call])), daemon=True)
        agent.start()
        try:
            assert entered.wait(15)
            with _ui(base) as ui:
                start = time.monotonic()
                r = ui.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "name": "Shed"}})
                assert r.status_code == 200, r.text
                assert time.monotonic() - start < 1
        finally:
            agent.join(60)
        [(err, text)] = got["reply"]
        assert not err, text
        assert "Depot" in text and "Shed" not in text


def test_agent_commit_report_idl_off_the_lock(idl_app, model_copy, monkeypatch):
    """The commit is atomic under the lock; its report's IDL diff is generated without it, then the report is
    written."""
    store = _guid(model_copy, STORE)
    with serve(idl_app) as base:
        assert not any(e for e, _ in _agent(base, [("open_session", {"focus": [CORE]}), _rename(store, "Depot")]))
        entered = _slow_generate(monkeypatch)
        got: dict = {}
        agent = threading.Thread(target=lambda: got.setdefault("reply", _agent(base, [("commit", {})])), daemon=True)
        agent.start()
        try:
            assert entered.wait(15)
            # committed before generation started
            assert idl_app.state.models.get("nafv4").session is None
            with _ui(base) as ui:
                start = time.monotonic()
                assert ui.get("/api/models").status_code == 200  # takes the lock
                assert time.monotonic() - start < 1
        finally:
            agent.join(60)
        [(err, text)] = got["reply"]
        assert not err, text
        assert "## IDL" in text and "+" in text and "Depot" in text.split("## IDL", 1)[1]
        reports = list((idl_app.state.models.get("nafv4").config.out_dir / "reports").glob("*.md"))
        assert len(reports) == 1
        written = reports[0].read_text(encoding="utf-8")
        assert "## IDL" in written and "Depot" in written.split("## IDL", 1)[1]


def test_agent_export_changes_idl_off_the_lock(idl_app, model_copy, monkeypatch):
    """export_changes takes the session's version under the lock and generates the package's IDL diff without it;
    a UI write meanwhile goes through and is not in the package."""
    store = _guid(model_copy, STORE)
    with serve(idl_app) as base:
        assert not any(e for e, _ in _agent(base, [("open_session", {"focus": [CORE]}), _rename(store, "Depot")]))
        entered = _slow_generate(monkeypatch)
        got: dict = {}
        call = ("export_changes", {"name": "pkg"})
        agent = threading.Thread(target=lambda: got.setdefault("reply", _agent(base, [call])), daemon=True)
        agent.start()
        try:
            assert entered.wait(15)
            with _ui(base) as ui:
                start = time.monotonic()
                r = ui.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "name": "Shed"}})
                assert r.status_code == 200, r.text
                assert time.monotonic() - start < 1
        finally:
            agent.join(60)
        [(err, text)] = got["reply"]
        assert not err, text
        target = idl_app.state.models.get("nafv4").config.out_dir / "pkg"
        assert f"wrote {target}" in text
        diff = (target / "idl.diff").read_text(encoding="utf-8")
        assert "Depot" in diff and "Shed" not in diff
        report = (target / "report.md").read_text(encoding="utf-8")
        assert "## IDL" in report and "Shed" not in report
        assert "Shed" not in (target / "changes.yaml").read_text(encoding="utf-8")
        assert not [p for p in target.parent.iterdir() if p.name.startswith(".pkg-")]  # no staging left behind


def test_mcp_gate_is_pure_asgi(mcp_app):
    """The /mcp gate is a plain ASGI middleware, outermost: /mcp never passes the http (BaseHTTPMiddleware) gate."""
    from eaedit.ui.app import McpGate

    assert mcp_app.user_middleware[0].cls is McpGate


def test_mcp_get_stream_headers_arrive_before_any_event(mcp_app):
    """GET /mcp (the server's own SSE stream) answers its headers at once, with no event to send."""
    with serve(mcp_app) as base, httpx.Client(timeout=5) as http:
        auth = {**MCP_HEADERS, "Authorization": f"Bearer {AUTHOR}"}
        r = http.post(f"{base}/mcp", json=INIT, headers=auth)
        assert r.status_code == 200, r.text
        session = {"mcp-session-id": r.headers["mcp-session-id"], "mcp-protocol-version": "2025-06-18"}
        done = http.post(
            f"{base}/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={**auth, **session}
        )
        assert done.status_code == 202, done.text
        headers = {"Accept": "text/event-stream", "Authorization": f"Bearer {AUTHOR}", **session}
        start = time.monotonic()
        with http.stream("GET", f"{base}/mcp", headers=headers) as stream:
            assert stream.status_code == 200
            assert stream.headers["content-type"].startswith("text/event-stream")
            assert time.monotonic() - start < 2


def test_mcp_auth(mcp_app):
    with serve(mcp_app) as base:
        url = f"{base}/mcp"
        with httpx.Client(timeout=30) as http:
            assert http.post(url, json=INIT, headers=MCP_HEADERS).status_code == 401
            r = http.post(url, json=INIT, headers={**MCP_HEADERS, "Authorization": f"Bearer {REVIEWER}"})
            assert r.status_code == 403
            assert r.json() == {"detail": "read-only review link"}
            wrong = http.post(url, json=INIT, headers={**MCP_HEADERS, "Authorization": "Bearer nope"})
            assert wrong.status_code == 401
            assert wrong.headers["www-authenticate"] == "Bearer"
            basic = http.post(url, json=INIT, headers={**MCP_HEADERS, "Authorization": f"Basic {AUTHOR}"})
            assert basic.status_code == 401
            cookie = {"Cookie": f"{mcp_app.state.cookie}={AUTHOR}"}
            assert http.post(url, json=INIT, headers={**MCP_HEADERS, **cookie}).status_code == 401
            assert http.post(url, params={"token": AUTHOR}, json=INIT, headers=MCP_HEADERS).status_code == 401
            assert http.post(f"{url}/x", json=INIT, headers=MCP_HEADERS).status_code == 401
        # the bearer token alone, without the X-Eaedit header, is enough
        [(err, text)] = _agent(base, [("models", {})])
        assert not err, text


def test_mcp_host_check(model_copy):
    """DNS-rebinding protection: a Host the server is not reached by is refused, the given ones are allowed."""
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    app = create_app(models, AUTHOR, review_token=REVIEWER, hosts=["eaedit.example"])
    with serve(app) as base:
        port = base.rsplit(":", 1)[1]
        auth = {**MCP_HEADERS, "Authorization": f"Bearer {AUTHOR}"}
        with httpx.Client(timeout=30) as http:
            evil = http.post(f"{base}/mcp", json=INIT, headers={**auth, "Host": f"evil.example:{port}"})
            assert evil.status_code == 421
            for host in ("eaedit.example", "localhost", "127.0.0.1"):
                r = http.post(f"{base}/mcp", json=INIT, headers={**auth, "Host": f"{host}:{port}"})
                assert r.status_code == 200, (host, r.status_code, r.text)


def test_mcp_origin_check(mcp_app):
    """A browser page on another site (its Origin) is refused even with the token."""
    with serve(mcp_app) as base, httpx.Client(timeout=30) as http:
        auth = {**MCP_HEADERS, "Authorization": f"Bearer {AUTHOR}"}
        r = http.post(f"{base}/mcp", json=INIT, headers={**auth, "Origin": "http://evil.example"})
        assert r.status_code == 403
        local = http.post(f"{base}/mcp", json=INIT, headers={**auth, "Origin": base})
        assert local.status_code == 200


def test_websocket_never_reaches_the_manager(mcp_app, monkeypatch):
    """A websocket on /mcp is refused before the MCP app (and the app itself refuses one too)."""
    calls = []

    async def handle(self, scope, receive, send):  # pragma: no cover - must not run
        calls.append(scope)

    monkeypatch.setattr(StreamableHTTPSessionManager, "handle_request", handle)
    with TestClient(mcp_app) as client:
        for path in ("/mcp", "/mcp/"):
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(path) as ws:
                ws.receive_text()
    assert calls == []


def test_deleted_item_invalidates_everything(mcp_app, model_copy):
    """An item the call deleted no longer resolves, so its neighbours are unknown: the event names no item (the
    browser then reloads them all)."""
    store = _guid(model_copy, STORE)
    with serve(mcp_app) as base:
        assert not any(e for e, _ in _agent(base, [("open_session", {"focus": [CORE]})]))
        listener = Listener(base)
        try:
            results = _agent(base, [("edit", {"op": "delete_element", "args": {"el": store}})])
            assert not any(err for err, _ in results), results
            event = listener.next()
            assert event["type"] == "op"
            assert event["touched"] == []
        finally:
            listener.close()


def test_note_for_a_closed_model(mcp_app, model_copy, tmp_path):
    """close_model of a model with a session: the hook hears of a model no longer registered, and emits."""
    (tmp_path / "o").mkdir()
    other = tmp_path / "o" / "other.qea"
    shutil.copy(model_copy, other)
    mcp_app.state.models.add(Config(model=other), name="other")
    with serve(mcp_app) as base:
        listener = Listener(base, token=REVIEWER, model="other")  # an author stream would refuse the close
        try:
            results = _agent(
                base,
                [("open_session", {"focus": [CORE], "model": "other"}), ("close_model", {"name": "other"})],
            )
            assert not any(err for err, _ in results), results
            assert listener.next()["type"] == "session"  # opened
            closed = listener.next()
            assert closed["type"] == "session" and closed["touched"] == []
        finally:
            listener.close()
        assert "other" not in mcp_app.state.models.names()
        [(err, text)] = _agent(base, [("models", {})])  # the server goes on
        assert not err, text


def test_long_tool_does_not_block_loop(mcp_app, monkeypatch):
    import eaedit.mcp.server as server_module

    real = server_module._preview_text
    entered = threading.Event()

    def slow(*args, **kwargs):
        entered.set()
        time.sleep(2)
        return real(*args, **kwargs)

    monkeypatch.setattr(server_module, "_preview_text", slow)
    with serve(mcp_app) as base:
        agent = threading.Thread(target=_agent, args=(base, [("preview", {})]), daemon=True)
        agent.start()
        try:
            assert entered.wait(10)
            with _ui(base) as ui:
                start = time.monotonic()
                assert ui.get("/api/me").json() == {"role": "author"}
                assert time.monotonic() - start < 0.5
                # /api/models takes the lock the tool holds: it waits for the tool, then answers
                start = time.monotonic()
                assert ui.get("/api/models").status_code == 200
                assert time.monotonic() - start > 0.5
        finally:
            agent.join(30)


def test_review_only_has_no_mcp(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    app = create_app(models, AUTHOR, review_token=REVIEWER, review_only=True)
    with serve(app) as base, httpx.Client(timeout=30) as http:
        r = http.post(f"{base}/mcp", json=INIT, headers={**MCP_HEADERS, "Authorization": f"Bearer {AUTHOR}"})
        assert r.status_code == 404


def test_no_mcp_has_no_mount(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    app = create_app(models, AUTHOR, review_token=REVIEWER, mcp=False)
    assert not any(getattr(r, "path", None) == "/mcp" for r in app.routes)
    with TestClient(app) as client:
        r = client.post("/mcp", json=INIT, headers={**MCP_HEADERS, "Authorization": f"Bearer {AUTHOR}"})
        assert r.status_code == 404


def test_serve_passes_hosts(monkeypatch, tmp_path):
    """--host and --url-host reach the MCP endpoint's Host check."""
    import eaedit.ui.app as app_module

    seen = {}
    real = app_module.create_app

    def recording(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(app_module, "create_app", recording)
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(app=app))
    model = tmp_path / "m.qea"
    model.write_bytes(b"")
    args = ["serve", str(model), "--host", "0.0.0.0", "--url-host", "box.example"]
    r = CliRunner().invoke(cli, args)
    assert r.exit_code == 0, r.output
    assert seen["mcp"] is True
    assert set(seen["hosts"]) == {"0.0.0.0", "box.example"}
    allowed = seen["app"].state.mcp.settings.allowed_hosts
    assert {"box.example:*", "0.0.0.0:*", "localhost:*", "127.0.0.1:*"} <= set(allowed)


def test_serve_prints_mcp_url(monkeypatch, tmp_path):
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: None)
    monkeypatch.setenv("EAEDIT_UI_TOKEN", "tok")
    model = tmp_path / "m.qea"
    model.write_bytes(b"")
    r = CliRunner().invoke(cli, ["serve", str(model), "--port", "8765"])
    assert r.exit_code == 0, r.output
    assert "MCP (streamable HTTP): http://127.0.0.1:8765/mcp  (Authorization: Bearer tok)" in r.output
    r = CliRunner().invoke(cli, ["serve", str(model), "--port", "8765", "--no-mcp"])
    assert r.exit_code == 0, r.output
    assert "/mcp" not in r.output and "Authorization: Bearer" not in r.output
