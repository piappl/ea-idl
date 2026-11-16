"""The MCP server's injection points for a shared process: the lock, the change hook, the session-end guard, and
the ``mcp:<client>`` actor every op it runs records."""

import asyncio
import re
import shutil
import threading

import pytest

pytest.importorskip("mcp")

from mcp.client import Client  # noqa: E402
from mcp_types import Implementation  # noqa: E402

from eaedit.mcp.models import Models  # noqa: E402
from eaedit.mcp.server import ChangeNote, build_server  # noqa: E402
from eaedit.mcp.workspace import Config, Workspace  # noqa: E402

CORE = "Model::core"
MSG = "Model::core::message"
CREATE = ("edit", {"op": "create_element", "args": {"package": MSG, "name": "Thing"}})


def _workspace(qea_copy, nafv4_path, tmp_path):
    return Workspace(Config(qea_copy(nafv4_path), out_dir=tmp_path / "out"))


def _run(server, calls, client: str | None = None):
    """Call the tools in order through the in-memory client; return (is_error, text) per call."""

    async def go():
        info = Implementation(name=client, version="1.0") if client else None
        out = []
        async with Client(server, client_info=info) as session:
            for name, args in calls:
                result = await session.call_tool(name, args)
                out.append((result.is_error, "\n".join(c.text for c in result.content)))
        return out

    return asyncio.run(go())


def test_actor_is_mcp_client(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    results = _run(build_server(ws), [("open_session", {"focus": [CORE]}), CREATE], client="claude-code")
    assert not any(err for err, _ in results), results
    assert ws.session.log[-1].actor == "mcp:claude-code"


def test_actor_without_client_is_mcp(qea_copy, nafv4_path, tmp_path):
    """A call with no request behind it (no client to name) records plain ``mcp``."""
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    server = build_server(ws)

    async def go():
        for name, args in [("open_session", {"focus": [CORE]}), CREATE]:
            result = await server.call_tool(name, args)
            assert not result.is_error, result

    asyncio.run(go())
    assert ws.session.log[-1].actor == "mcp"


def test_on_change_called_for_op_and_commit(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    models = Models.of(ws)
    [name] = models.names()
    notes: list[tuple[str, ChangeNote]] = []
    server = build_server(models, on_change=lambda model, note: notes.append((model, note)))
    results = _run(
        server,
        [("open_session", {"focus": [CORE]}), CREATE, ("session_status", {}), ("commit", {})],
        client="claude-code",
    )
    assert not any(err for err, _ in results), results
    guid = re.match(r"ok (\{[0-9A-F-]+\})", results[1][1]).group(1)
    assert [n.type for _, n in notes] == ["session", "op", "commit"]
    assert {model for model, _ in notes} == {name}
    assert guid in notes[1][1].touched
    assert all(n.actor == "mcp:claude-code" for _, n in notes)


def test_on_change_undo(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    notes: list[ChangeNote] = []
    server = build_server(ws, on_change=lambda model, note: notes.append(note))
    results = _run(server, [("open_session", {"focus": [CORE]}), CREATE, ("undo", {}), ("discard", {})])
    assert not any(err for err, _ in results), results
    guid = re.match(r"ok (\{[0-9A-F-]+\})", results[1][1]).group(1)
    assert [n.type for n in notes] == ["session", "op", "undo", "discard"]
    assert guid in notes[2].touched


def test_may_end_session_refuses_commit_and_discard(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    before = ws.config.model.read_bytes()
    asked: list[str] = []

    def guard(model: str) -> str | None:
        asked.append(model)
        return "awaiting review in the UI"

    results = _run(
        build_server(ws, may_end_session=guard),
        [("open_session", {"focus": [CORE]}), CREATE, ("commit", {}), ("discard", {})],
    )
    (_, _), (_, _), (c_err, commit), (d_err, discard) = results
    assert c_err and commit.startswith("error:") and "awaiting review in the UI" in commit
    assert d_err and discard.startswith("error:") and "awaiting review in the UI" in discard
    assert ws.session is not None and len(ws.session.log) == 1
    assert ws.config.model.read_bytes() == before
    assert len(asked) == 2


def test_may_end_session_allows(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    results = _run(
        build_server(ws, may_end_session=lambda model: None),
        [("open_session", {"focus": [CORE]}), CREATE, ("commit", {})],
    )
    assert not any(err for err, _ in results), results
    assert ws.session is None


def test_may_end_session_refuses_close_model(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    models = Models.of(ws)
    [name] = models.names()
    results = _run(
        build_server(models, may_end_session=lambda model: "awaiting review in the UI"),
        [("open_session", {"focus": [CORE]}), ("close_model", {"name": name})],
    )
    err, text = results[1]
    assert err and "awaiting review in the UI" in text
    assert models.names() == [name] and ws.session is not None


def test_shared_lock_used(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    lock = threading.Lock()
    server = build_server(ws, lock=lock)
    done = threading.Event()
    out: list = []

    def call():
        out.extend(_run(server, [("session_status", {})]))
        done.set()

    lock.acquire()
    try:
        worker = threading.Thread(target=call, daemon=True)
        worker.start()
        assert not done.wait(1.0), "the tool ran while the shared lock was held"
    finally:
        lock.release()
    assert done.wait(30), "the tool did not run after the lock was released"
    worker.join(5)
    assert out and not out[0][0] and "no session open" in out[0][1]


def test_defaults_unchanged(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    results = _run(build_server(ws), [("open_session", {"focus": [CORE]}), CREATE, ("commit", {})])
    assert not any(err for err, _ in results), results
    assert "Thing" in results[2][1]
    assert ws.session is None


def test_apply_changes_keeps_recorded_actor(qea_copy, nafv4_path, tmp_path):
    """A change package's operations keep the actor they were recorded with; the applying client is not them."""
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    made = _run(
        build_server(ws),
        [("open_session", {"focus": [CORE]}), CREATE, ("export_changes", {"name": "pkg"}), ("discard", {})],
        client="author-agent",
    )
    assert not any(err for err, _ in made), made
    notes: list[ChangeNote] = []
    server = build_server(ws, on_change=lambda model, note: notes.append(note))
    [(err, text)] = _run(server, [("apply_changes", {"path": "pkg"})], client="other-agent")
    assert not err, text
    assert [op.actor for op in ws.session.log] == ["mcp:author-agent"]
    assert [(n.type, n.actor) for n in notes] == [("session", "mcp:other-agent")]
    guid = re.match(r"ok (\{[0-9A-F-]+\})", made[1][1]).group(1)
    assert guid in notes[0].touched


def test_may_end_session_refuses_rebase(qea_copy, nafv4_path, tmp_path):
    """open_session(resume=true) under a stale session replaces it: refused like commit, the session stays."""
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    other = qea_copy(nafv4_path, "other.qea")
    server = build_server(ws, may_end_session=lambda model: "awaiting review in the UI")
    first = _run(server, [("open_session", {"focus": [CORE]}), CREATE])
    assert not any(err for err, _ in first), first
    session = ws.session
    changed = Workspace(Config(other, focus=[CORE], out_dir=tmp_path / "o2"))
    changed.open_session()
    changed.run("create_element", {"package": MSG, "name": "Theirs"})
    changed.commit()
    shutil.copyfile(other, ws.config.model)
    [(err, text)] = _run(server, [("open_session", {"resume": True})])
    assert err and "awaiting review in the UI" in text
    assert ws.session is session and len(session.log) == 1


def test_refused_edit_gives_no_note(qea_copy, nafv4_path, tmp_path):
    """An edit that fails is rolled back (the version moves, the log does not): no change to announce."""
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    notes: list[ChangeNote] = []
    server = build_server(ws, on_change=lambda model, note: notes.append(note))
    bad = ("edit", {"op": "create_element", "args": {"package": "Model::nowhere", "name": "Thing"}})
    (_, _), (err, text) = _run(server, [("open_session", {"focus": [CORE]}), bad])
    assert err and text.startswith("error:"), text
    assert [n.type for n in notes] == ["session"]
    assert ws.session.log == []


def test_commit_without_session_is_not_the_guard(qea_copy, nafv4_path, tmp_path):
    """With no session, commit says so; the guard is not asked."""
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    asked: list[str] = []

    def guard(model: str) -> str:
        asked.append(model)
        return "awaiting review in the UI"

    [(err, text)] = _run(build_server(ws, may_end_session=guard), [("commit", {})])
    assert err and "awaiting review" not in text and "session" in text, text
    assert asked == []


def test_undo_refuses_a_persons_edit(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    ws.open_session([CORE])
    ws.run("create_element", {"package": MSG, "name": "Thing"}, actor="ui")
    results = _run(build_server(ws), [("undo", {})])
    err, text = results[0]
    assert err
    assert text == "error: the last change is ui's, not an agent's: ask the person to undo it, or revert it in the UI"
    assert len(ws.session.log) == 1


def test_undo_takes_back_an_agents_edit(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    ws.open_session([CORE])
    ws.run("create_element", {"package": MSG, "name": "Thing"}, actor="mcp:x")
    results = _run(build_server(ws), [("undo", {})])
    assert not results[0][0], results
    assert ws.session.log == []


def test_close_model_without_session_refused_while_author_attached(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    models = Models.of(ws)
    [name] = models.names()
    asked: list[str] = []

    def guard(model: str) -> str | None:
        asked.append(model)
        return "awaiting review in the UI"

    err, text = _run(build_server(models, may_end_session=guard), [("close_model", {"name": name})])[0]
    assert err and "awaiting review in the UI" in text
    assert models.names() == [name] and asked == [name]


def test_close_model_without_session_announces_it(qea_copy, nafv4_path, tmp_path):
    ws = _workspace(qea_copy, nafv4_path, tmp_path)
    models = Models.of(ws)
    [name] = models.names()
    notes: list[tuple[str, ChangeNote]] = []
    server = build_server(
        models, on_change=lambda model, note: notes.append((model, note)), may_end_session=lambda model: None
    )
    err, text = _run(server, [("close_model", {"name": name})])[0]
    assert not err, text
    assert models.names() == []
    assert [(m, n.type, n.touched) for m, n in notes] == [(name, "session", [])]
