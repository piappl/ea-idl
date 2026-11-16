"""The editing API: session, operations as actor "ui", undo of own edits, commit, discard, change list, markers."""

import threading
import time

import pytest
import yaml
from fastapi.testclient import TestClient

from eaedit import Session
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import READ_ONLY, STALE, Config, Workspace
from eaedit.resolve import guid_of
from eaedit.ui.app import create_app
from eaedit.ui.edit import SAVED_EXISTS, UI_STALE, WIDEN_HINT

API = "/api/models/nafv4"
DATA = "Model::core::data"
STORE = "Model::core::data::Store"
OUTSIDE = "Model::core::common::types::Name"
#: The header every write from the browser carries.
WRITE = {"X-Eaedit": "1"}


def _guid(model_copy, name, kinds=("element",)):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find(name, kinds=kinds)))
    finally:
        s.backend.close()


def _open(client, focus=(DATA,), policy="package", **extra):
    r = client.post(f"{API}/session", json={"focus": list(focus), "policy": policy, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _rename(client, guid, name):
    return client.post(f"{API}/ops", json={"op": "update_element", "args": {"el": guid, "name": name}})


def _workspace(app) -> Workspace:
    return app.state.models.get("nafv4")


def test_session_closed_at_start(client):
    assert client.get(f"{API}/session").json() == {
        "open": False,
        "focus": [],
        "policy": None,
        "pending": 0,
        "stale": False,
        "undoable": False,
        "saved": 0,
        "session_id": None,
        "follow_ons": True,
        "notice": None,
        "rejected": None,
    }


def test_open_session_and_run_op(client, model_copy):
    store = _guid(model_copy, STORE)
    info = _open(client)
    assert info["open"] and info["policy"] == "package" and info["pending"] == 0
    assert info["focus"] == [_guid(model_copy, DATA, ("package",))]
    r = _rename(client, store, "Shop")
    assert r.status_code == 200, r.text
    outcome = r.json()
    assert outcome["index"] == 0 and outcome["guid"] == store and store in outcome["touched"]
    assert client.get(f"{API}/items/{store}").json()["name"] == "Shop"
    info = client.get(f"{API}/session").json()
    assert info["pending"] == 1 and info["undoable"] is True and info["stale"] is False


def test_open_twice_409(client):
    _open(client)
    r = client.post(f"{API}/session", json={"focus": [DATA], "policy": "package"})
    assert r.status_code == 409
    assert "already open" in r.json()["detail"]


def test_open_bad_policy_400(client):
    r = client.post(f"{API}/session", json={"focus": [DATA], "policy": "nope"})
    assert r.status_code == 400
    assert "nope" in r.json()["detail"]


def test_op_without_session_409(client, model_copy):
    r = _rename(client, _guid(model_copy, STORE), "Shop")
    assert r.status_code == 409
    assert r.json() == {"detail": "no session"}


def test_failed_op_logs_nothing(app, client, model_copy):
    # eaedit allows duplicate sibling names, so the failure here is an unknown field (refused by the op itself)
    _open(client)
    store = _guid(model_copy, STORE)
    r = client.post(f"{API}/ops", json={"op": "update_element", "args": {"el": store, "bogus": 1}})
    assert r.status_code == 400
    assert r.json()["detail"].startswith("unknown field 'bogus' for t_object")
    assert client.get(f"{API}/session").json()["pending"] == 0
    assert client.get(f"{API}/changes").json() == []
    assert not _workspace(app).working_file.exists()  # nothing saved: no op was logged


def test_op_bug_is_500_and_rolled_back(app, model_copy, monkeypatch):
    from eaedit.ops import OPERATIONS

    store = _guid(model_copy, STORE)

    def broken(session, el):
        from eaedit.ops.elements import update_element

        update_element(session, el, name="Half")
        raise RuntimeError("bug")

    monkeypatch.setitem(OPERATIONS, "test_broken", broken)
    c = TestClient(app, raise_server_exceptions=False, headers=WRITE)
    c.cookies.set(app.state.cookie, "t")
    _open(c)
    r = c.post(f"{API}/ops", json={"op": "test_broken", "args": {"el": store}})
    assert r.status_code == 500
    assert c.get(f"{API}/items/{store}").json()["name"] == "Store"
    assert c.get(f"{API}/session").json()["pending"] == 0


def test_unknown_op_and_bad_arguments_400(client, model_copy):
    _open(client)
    store = _guid(model_copy, STORE)
    r = client.post(f"{API}/ops", json={"op": "no_such_op", "args": {}})
    assert r.status_code == 400 and "no_such_op" in r.json()["detail"]
    assert r.json().get("outside", []) == []
    r = client.post(f"{API}/ops", json={"op": "update_element", "args": {"element": store}})
    assert r.status_code == 400
    r = client.post(
        f"{API}/ops", json={"op": "update_element", "args": {"el": "{00000000-0000-0000-0000-000000000000}"}}
    )
    assert r.status_code == 400
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_edit_outside_focus_refused(client, model_copy):
    _open(client)
    outside = _guid(model_copy, OUTSIDE)
    r = _rename(client, outside, "Other")
    assert r.status_code == 400
    assert "outside the focus" in r.json()["detail"]
    assert r.json()["detail"].endswith(WIDEN_HINT)
    # the packages to widen to, by GUID: Name's own package (core::common::types)
    types = _guid(model_copy, "Model::core::common::types", kinds=("package",))
    assert r.json()["outside"] == [types]
    assert client.get(f"{API}/items/{outside}").json()["name"] == "Name"
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_undo_own_edit(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    r = client.post(f"{API}/ops/undo")
    assert r.status_code == 200, r.text
    assert r.json()["index"] == 0 and r.json()["guid"] == store and store in r.json()["touched"]
    assert client.get(f"{API}/items/{store}").json()["name"] == "Store"
    info = client.get(f"{API}/session").json()
    assert info["pending"] == 0 and info["undoable"] is False


def test_undo_nothing_409(client):
    _open(client)
    r = client.post(f"{API}/ops/undo")
    assert r.status_code == 409
    assert r.json()["detail"] == "nothing to undo"


def test_undo_only_own(app, client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    _workspace(app).run("update_element", {"el": store, "notes": "by an agent"}, actor="mcp:x")
    assert client.get(f"{API}/session").json()["undoable"] is False
    r = client.post(f"{API}/ops/undo")
    assert r.status_code == 409
    assert r.json() == {"detail": "the last change is not yours"}
    assert client.get(f"{API}/session").json()["pending"] == 2


def test_commit_writes_file(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    r = client.post(f"{API}/session/commit")
    assert r.status_code == 200, r.text
    assert r.json()["changed"] > 0
    assert client.get(f"{API}/session").json()["open"] is False
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        assert s.working.resolve(s.find(store)).values["attr_name"] == "Shop"
    finally:
        s.backend.close()
    assert client.get(f"{API}/items/{store}").json()["name"] == "Shop"


def test_commit_without_session_409(client):
    r = client.post(f"{API}/session/commit")
    assert r.status_code == 409 and r.json() == {"detail": "no session"}


def test_commit_stale_409(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    other = Session.open(model_copy, focus=[], policy="off")
    other.run("update_element", el=store, notes="changed elsewhere")
    other.commit()
    other.backend.close()
    assert client.get(f"{API}/session").json()["stale"] is True
    r = client.post(f"{API}/session/commit")
    assert r.status_code == 409
    assert r.json() == {"detail": UI_STALE}
    assert UI_STALE != STALE  # eaedit's own text (MCP) speaks of open_session(); the UI's of its buttons
    info = client.get(f"{API}/session").json()
    assert info["open"] is True and info["pending"] == 1  # nothing lost


def test_discard(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    r = client.delete(f"{API}/session")
    assert r.status_code == 200
    assert r.json()["open"] is False and r.json()["pending"] == 0
    assert client.get(f"{API}/items/{store}").json()["name"] == "Store"


def test_discard_expected_pending_guard(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    r = client.delete(f"{API}/session", params={"expected_pending": 0})
    assert r.status_code == 409
    assert r.json()["detail"] == "the session has 1 change(s), not 0; reload first"
    info = client.get(f"{API}/session").json()
    assert info["open"] and info["pending"] == 1
    assert client.get(f"{API}/items/{store}").json()["name"] == "Shop"
    r = client.delete(f"{API}/session", params={"expected_pending": 1})
    assert r.status_code == 200 and r.json()["open"] is False


def test_saved_session_needs_resume(model_copy, client):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    models = Models()  # a restarted server over the same file and working.yaml
    models.add(Config(model=model_copy), name="nafv4", default=True)
    again = TestClient(create_app(models, "t"), headers=WRITE)
    again.cookies.set(again.app.state.cookie, "t")
    r = again.post(f"{API}/session", json={"focus": [DATA], "policy": "package"})
    assert r.status_code == 409
    assert r.json()["detail"] == SAVED_EXISTS
    info = _open(again, resume=True)
    assert info["pending"] == 1 and info["undoable"] is True


def test_read_only_model_refuses_writes(model_copy):
    models = Models()
    models.add(Config(model=model_copy, read_only=True), name="nafv4", default=True)
    c = TestClient(create_app(models, "t"), headers=WRITE)
    c.cookies.set(c.app.state.cookie, "t")
    r = c.post(f"{API}/session", json={"focus": [DATA], "policy": "package"})
    assert r.status_code == 403 and r.json() == {"detail": READ_ONLY}
    for method, path in (("post", "ops"), ("post", "ops/undo"), ("post", "session/commit"), ("delete", "session")):
        kwargs = {"json": {"op": "update_element", "args": {}}} if path == "ops" else {}
        assert getattr(c, method)(f"{API}/{path}", **kwargs).status_code == 403, path
    assert c.get(f"{API}/session").json()["open"] is False


def test_unknown_model_404(client):
    assert client.get("/api/models/typo/session").status_code == 404
    assert client.post("/api/models/typo/ops", json={"op": "x", "args": {}}).status_code == 404


def test_changes_list(client, model_copy):
    store = _guid(model_copy, STORE)
    # the attribute is linked: its rename follows into the association, whose other end is in common::types
    _open(client, focus=(DATA, "Model::core::common::types"))
    _rename(client, store, "Shop")
    attr = client.get(f"{API}/items/{store}").json()["attributes"][0]
    r = client.post(f"{API}/ops", json={"op": "update_attribute", "args": {"attr": attr["guid"], "name": "uno"}})
    assert r.status_code == 200, r.text
    changes = client.get(f"{API}/changes").json()
    assert [(c["index"], c["op"], c["actor"]) for c in changes] == [
        (0, "update_element", "ui"),
        (1, "update_attribute", "ui"),
    ]
    assert changes[0]["summary"] == "update_element Shop: name"
    assert changes[1]["summary"] == "update_attribute Shop.uno: name"
    assert changes[0]["touched"] == [store]
    assert attr["guid"] in changes[1]["touched"]
    assert changes[0]["at"]


def _node(client, parent, guid):
    return next(n for n in client.get(f"{API}/tree", params={"parent": parent}).json() if n["guid"] == guid)


def test_markers(client, model_copy):
    store = _guid(model_copy, STORE)
    data = _guid(model_copy, DATA, ("package",))
    measurement = _guid(model_copy, "Model::core::data::Measurement")
    assert _node(client, data, store)["change"] is None  # snapshot: nothing changed
    _open(client)
    _rename(client, store, "Shop")
    assert _node(client, data, store)["change"] == "modified"
    assert _node(client, data, measurement)["change"] is None
    assert client.get(f"{API}/items/{store}").json()["change"] == "modified"
    r = client.post(
        f"{API}/ops", json={"op": "create_element", "args": {"package": data, "name": "Fresh", "type": "Class"}}
    )
    assert r.status_code == 200, r.text
    fresh = r.json()["guid"]
    assert _node(client, data, fresh)["change"] == "new"
    assert client.get(f"{API}/items/{fresh}").json()["change"] == "new"
    # an attribute edit marks the attribute and its element
    attr = client.get(f"{API}/items/{measurement}").json()["attributes"][0]["guid"]
    r = client.post(f"{API}/ops", json={"op": "update_attribute", "args": {"attr": attr, "notes": "n"}})
    assert r.status_code == 200, r.text
    assert _node(client, measurement, attr)["change"] == "modified"
    assert _node(client, data, measurement)["change"] == "modified"
    client.delete(f"{API}/session")
    assert _node(client, data, store)["change"] is None


def _delete_marks(client, op, args, node_parent, node):
    """Run a delete in a fresh session; the mark of ``node`` (under ``node_parent``) afterwards."""
    _open(client, focus=(), policy="off")
    try:
        assert _node(client, node_parent, node)["change"] is None
        r = client.post(f"{API}/ops", json={"op": op, "args": args})
        assert r.status_code == 200, r.text
        return _node(client, node_parent, node)["change"]
    finally:
        client.delete(f"{API}/session")


def test_delete_markers(client, model_copy):
    """A deleted item has no node: the item it was shown under is marked modified."""
    core = _guid(model_copy, "Model::core", ("package",))
    data = _guid(model_copy, DATA, ("package",))
    store = _guid(model_copy, STORE)
    measurement = _guid(model_copy, "Model::core::data::Measurement")
    diagram = _guid(model_copy, "Model::core::data::identifier", ("diagram",))
    assert _delete_marks(client, "delete_element", {"el": store}, core, data) == "modified"
    assert _delete_marks(client, "delete_diagram", {"diagram": diagram}, core, data) == "modified"
    connector = client.get(f"{API}/items/{measurement}").json()["connectors"][0]
    source_parent = client.get(f"{API}/items/{connector['source']}").json()["package"]
    source_parent_guid = _guid(model_copy, source_parent, ("package",))
    marked = _delete_marks(
        client, "delete_connector", {"conn": connector["guid"]}, source_parent_guid, connector["source"]
    )
    assert marked == "modified"


def test_diagram_object_marker(client, model_copy):
    diagram = _guid(model_copy, "Model::core::data::identifier", ("diagram",))
    objects = client.get(f"{API}/diagrams/{diagram}").json()["objects"]
    target = next(o for o in objects if o["element"] and o["kind"] == "Class")
    assert target["change"] is None
    package = client.get(f"{API}/items/{target['element']}").json()["package"]
    _open(client, focus=(package,))
    assert _rename(client, target["element"], "Changed").status_code == 200
    objects = client.get(f"{API}/diagrams/{diagram}").json()["objects"]
    assert {o["element"]: o["change"] for o in objects}[target["element"]] == "modified"


def test_two_clients_converge(app, client, model_copy, monkeypatch):
    store = _guid(model_copy, STORE)
    other = TestClient(app, headers=WRITE)
    other.cookies.set(app.state.cookie, "t")
    _open(client)
    assert _rename(client, store, "Shop").status_code == 200
    assert other.get(f"{API}/items/{store}").json()["name"] == "Shop"
    assert other.get(f"{API}/session").json()["pending"] == 1

    # a read arriving while a write holds the lock waits for it and sees its result
    original = Workspace.run
    started = threading.Event()

    def slow(self, op, args, actor=None):
        started.set()
        time.sleep(0.5)
        return original(self, op, args, actor)

    monkeypatch.setattr(Workspace, "run", slow)
    writer = threading.Thread(target=lambda: _rename(client, store, "Market"))
    writer.start()
    assert started.wait(5)
    reads = [other.get(f"{API}/items/{store}") for _ in range(3)]
    writer.join(10)
    assert [r.status_code for r in reads] == [200, 200, 200]
    assert [r.json()["name"] for r in reads] == ["Market"] * 3


@pytest.mark.parametrize("policy", ["package", "connected", "advisory", "off"])
def test_every_policy_accepted(client, policy):
    assert _open(client, policy=policy)["policy"] == policy


def test_attribute_and_connector_ops_touch_the_elements_that_show_them(client, model_copy):
    """An element's panel lists its attributes and connectors: ops on those must make it refetch (live events)."""
    store = _guid(model_copy, STORE)
    _open(client, policy="connected")

    def op(name, **args):
        r = client.post(f"{API}/ops", json={"op": name, "args": args})
        assert r.status_code == 200, r.text
        return r.json()

    attr = client.get(f"{API}/items/{store}").json()["attributes"][0]
    target = client.get(f"{API}/items/{attr['guid']}").json()["refs"]["type"]
    assert store in op("update_attribute", attr=attr["guid"], notes="n")["touched"]
    unlinked = op("unlink_attribute", attr=attr["guid"])
    assert store in unlinked["touched"] and target in unlinked["touched"]
    linked = op("link_attribute", attr=attr["guid"])
    assert store in linked["touched"] and target in linked["touched"]
    undo = client.post(f"{API}/ops/undo").json()
    assert store in undo["touched"] and target in undo["touched"]
    # the linked attribute goes with its association: the association's target element lists it no more
    op("link_attribute", attr=attr["guid"])
    association = client.get(f"{API}/items/{attr['guid']}").json()["refs"]["association"]
    deleted = op("delete_attribute", attr=attr["guid"])["touched"]
    assert store in deleted and target in deleted and association in deleted


def _resume(client) -> dict:
    """Resume with the saved focus and policy (none given), as the browser does."""
    r = client.post(f"{API}/session", json={"resume": True})
    assert r.status_code == 200, r.text
    return r.json()


def _restart(model_copy) -> TestClient:
    """A restarted server over the same model file and working.yaml."""
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    again = TestClient(create_app(models, "t"), headers=WRITE)
    again.cookies.set(again.app.state.cookie, "t")
    return again


def _saved_session(client, model_copy, n=2) -> TestClient:
    store = _guid(model_copy, STORE)
    _open(client)
    for i in range(n):
        assert _rename(client, store, f"Shop{i}").status_code == 200
    return _restart(model_copy)


def test_saved_session_is_reported(client, model_copy):
    again = _saved_session(client, model_copy)
    info = again.get(f"{API}/session").json()
    assert info["open"] is False and info["pending"] == 0 and info["saved"] == 2
    r = again.post(f"{API}/ops", json={"op": "update_element", "args": {"el": _guid(model_copy, STORE)}})
    assert r.status_code == 409 and r.json() == {"detail": "no session"}
    r = again.post(f"{API}/session", json={"focus": [DATA], "policy": "package"})
    assert r.status_code == 409 and r.json()["detail"] == SAVED_EXISTS


def test_resume_saved_session(client, model_copy):
    again = _saved_session(client, model_copy)
    info = _resume(again)  # no focus given: the saved one
    assert info["open"] and info["pending"] == 2 and info["saved"] == 0 and info["notice"] is None
    assert info["focus"] == [_guid(model_copy, DATA, ("package",))] and info["policy"] == "package"


def test_discard_saved_session_without_opening_it(client, model_copy):
    again = _saved_session(client, model_copy)
    working = _workspace(again.app).working_file
    r = again.delete(f"{API}/session", params={"expected_pending": 1})
    assert r.status_code == 409
    assert r.json()["detail"] == "the session has 2 change(s), not 1; reload first"
    assert working.is_file()
    r = again.delete(f"{API}/session", params={"expected_pending": 2})
    assert r.status_code == 200, r.text
    assert r.json()["saved"] == 0 and not working.exists()
    assert _open(again)["pending"] == 0


def test_resume_partial_reports_a_notice(client, model_copy):
    again = _saved_session(client, model_copy, n=1)
    working = _workspace(again.app).working_file
    data = yaml.safe_load(working.read_text())
    data["ops"].append({"op": "delete_element", "at": "2026-01-02 03:04:05", "args": {"el": "Model::nope"}})
    working.write_text(yaml.safe_dump(data))
    info = _resume(again)
    assert info["pending"] == 1
    assert "resumed 1 of 2" in info["notice"]


def test_old_working_file_resumes_with_follow_ons_off(client, model_copy):
    again = _saved_session(client, model_copy, n=1)
    working = _workspace(again.app).working_file
    data = yaml.safe_load(working.read_text())
    del data["follow_ons"]
    working.write_text(yaml.safe_dump(data))
    assert _resume(again)["follow_ons"] is False


def test_replay_onto_the_changed_file(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    other = Session.open(model_copy, focus=[], policy="off")
    other.run("update_element", el=store, notes="changed elsewhere")
    other.commit()
    other.backend.close()
    assert client.get(f"{API}/session").json()["stale"] is True
    info = _resume(client)
    assert info["stale"] is False and info["pending"] == 1
    item = client.get(f"{API}/items/{store}").json()
    assert item["name"] == "Shop" and item["notes"] == "changed elsewhere"
    assert client.post(f"{API}/session/commit", params={"expected_pending": 1}).status_code == 200


def test_refocus_keeps_pending_changes(client, model_copy):
    store = _guid(model_copy, STORE)
    outside = _guid(model_copy, OUTSIDE)
    _open(client)
    _rename(client, store, "Shop")
    client.app.state.models.get("nafv4").run("update_element", {"el": store, "notes": "agent"}, actor="mcp:x")
    assert _rename(client, outside, "Other").status_code == 400
    info = _open(client, focus=(), policy=None, refocus=True)
    assert info["focus"] == [] and info["policy"] == "package" and info["pending"] == 2
    assert [c["actor"] for c in client.get(f"{API}/changes").json()] == ["ui", "mcp:x"]
    assert _rename(client, outside, "Other").status_code == 200
    assert client.get(f"{API}/session").json()["pending"] == 3


def test_refocus_without_session_409(client):
    r = client.post(f"{API}/session", json={"focus": [], "refocus": True})
    assert r.status_code == 409 and r.json() == {"detail": "no session"}


def test_commit_expected_pending_guard(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    r = client.post(f"{API}/session/commit", params={"expected_pending": 0})
    assert r.status_code == 409
    assert r.json()["detail"] == "the session has 1 change(s), not 0; reload first"
    info = client.get(f"{API}/session").json()
    assert info["open"] and info["pending"] == 1
    assert client.post(f"{API}/session/commit", params={"expected_pending": 1}).status_code == 200


def _change_on_disk(model_copy, store):
    other = Session.open(model_copy, focus=[], policy="off")
    other.run("update_element", el=store, notes="changed elsewhere")
    other.commit()
    other.backend.close()


def test_refocus_while_stale_409(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    working = _workspace(client.app).working_file
    saved = working.read_text()
    _change_on_disk(model_copy, store)
    r = client.post(f"{API}/session", json={"focus": [], "refocus": True})
    assert r.status_code == 409 and r.json() == {"detail": UI_STALE}
    info = client.get(f"{API}/session").json()
    assert info["open"] and info["stale"] and info["pending"] == 1 and len(info["focus"]) == 1
    assert working.read_text() == saved


def _append_failing_op(working, name):
    data = yaml.safe_load(working.read_text())
    data["ops"].append({"op": "delete_element", "at": "2026-01-02 03:04:05", "args": {"el": f"Model::{name}"}})
    working.write_text(yaml.safe_dump(data))


def test_partial_resumes_keep_every_rejected_file(client, model_copy):
    again = _saved_session(client, model_copy, n=1)
    out = _workspace(again.app).working_file.parent
    _append_failing_op(out / "working.yaml", "nope1")
    first = _resume(again)
    assert first["rejected"] == str(out / "working.rejected.yaml") and first["rejected"] in first["notice"]
    again = _restart(model_copy)
    _append_failing_op(out / "working.yaml", "nope2")
    second = _resume(again)
    assert second["rejected"] == str(out / "working.rejected-1.yaml")
    assert "nope1" in (out / "working.rejected.yaml").read_text()
    assert "nope2" in (out / "working.rejected-1.yaml").read_text()
    assert again.get(f"{API}/session").json()["rejected"] is None  # only in the answer to an open


def test_resume_preview(client, model_copy):
    assert client.get(f"{API}/session/resume-preview").json() == {
        "kept": 0,
        "total": 0,
        "failing": None,
        "rejected": None,
    }
    again = _saved_session(client, model_copy, n=2)
    working = _workspace(again.app).working_file
    assert again.get(f"{API}/session/resume-preview").json()["kept"] == 2
    _append_failing_op(working, "nope")
    saved = working.read_text()
    preview = again.get(f"{API}/session/resume-preview").json()
    assert preview["kept"] == 2 and preview["total"] == 3
    assert preview["failing"].startswith("op 3 delete_element(el='Model::nope'): ")
    assert preview["rejected"] == str(working.parent / "working.rejected.yaml")
    assert working.read_text() == saved and not (working.parent / "working.rejected.yaml").exists()
    assert again.get(f"{API}/session").json()["open"] is False


def _linked_attribute(client, store):
    """Store's first attribute, linked to its type's element by an association."""
    attr = client.get(f"{API}/items/{store}").json()["attributes"][0]["guid"]
    if not client.get(f"{API}/items/{attr}").json()["refs"].get("association"):
        assert client.post(f"{API}/ops", json={"op": "link_attribute", "args": {"attr": attr}}).status_code == 200
    return attr


def test_op_preview_reports_the_follow_on_and_changes_nothing(client, model_copy, monkeypatch):
    store = _guid(model_copy, STORE)
    _open(client, policy="connected")
    attr = _linked_attribute(client, store)
    item = client.get(f"{API}/items/{attr}").json()
    association = item["refs"]["association"]
    info = client.get(f"{API}/session").json()
    working = _workspace(client.app).working_file
    saved = working.read_text() if working.exists() else None
    events = []
    monkeypatch.setattr(client.app.state.events, "emit", lambda *a, **k: events.append(a))
    body = {"op": "update_attribute", "args": {"attr": attr, "type": "long"}}
    r = client.post(f"{API}/ops/preview", json=body)
    assert r.status_code == 200, r.text
    preview = r.json()
    assert any(w.startswith("link-deleted: ") for w in preview["warnings"]), preview
    assert preview["deletes"] == [association]
    assert attr in preview["touched"] and association in preview["touched"]
    assert events == []
    assert client.get(f"{API}/session").json() == info
    assert (working.read_text() if working.exists() else None) == saved
    after = client.get(f"{API}/items/{attr}").json()
    assert after["type"] == item["type"] and after["refs"]["association"] == association


def test_batch_is_one_change_and_one_undo(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    steps = [
        {"op": "update_element", "args": {"el": store, "notes": "a"}},
        {"op": "create_element", "args": {"package": DATA, "name": "Fresh"}},
    ]
    r = client.post(f"{API}/ops", json={"op": "batch", "args": {"ops": steps}})
    assert r.status_code == 200, r.text
    outcome = r.json()
    assert outcome["guid"] is None and outcome["guids"][0] == store and len(outcome["guids"]) == 2
    fresh = outcome["guids"][1]
    assert store in outcome["touched"] and fresh in outcome["touched"]
    [entry] = client.get(f"{API}/changes").json()
    assert entry["op"] == "batch" and entry["summary"] == "batch: update_element, create_element"
    assert store in entry["touched"] and fresh in entry["touched"]
    assert client.post(f"{API}/ops/undo").status_code == 200
    assert client.get(f"{API}/session").json()["pending"] == 0
    assert client.get(f"{API}/items/{fresh}").status_code == 404


def test_op_preview_deletes(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client, policy="connected")
    attr = _linked_attribute(client, store)
    association = client.get(f"{API}/items/{attr}").json()["refs"]["association"]

    def preview(op, **args):
        r = client.post(f"{API}/ops/preview", json={"op": op, "args": args})
        assert r.status_code == 200, r.text
        return r.json()

    assert preview("update_attribute", attr=attr, notes="n")["deletes"] == []
    assert set(preview("delete_attribute", attr=attr)["deletes"]) == {attr, association}
    assert preview("delete_attribute", attr=attr, keep_association=True)["deletes"] == [attr]
    assert client.get(f"{API}/items/{attr}").json()["refs"]["association"] == association


def test_op_preview_refusal_400(client, model_copy):
    _open(client)
    r = client.post(f"{API}/ops/preview", json={"op": "update_element", "args": {"el": "Model::nope", "name": "x"}})
    assert r.status_code == 400
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_plain_type_name_resolves_on_the_server(client, model_copy, monkeypatch):
    store = _guid(model_copy, STORE)
    outside = _guid(model_copy, OUTSIDE)
    _open(client, focus=(), policy="off")

    def op(op_name, **args):
        return client.post(f"{API}/ops", json={"op": op_name, "args": args})

    local = op("create_element", package=DATA, name="Dup").json()["guid"]
    op("create_element", package="Model::core::message", name="Dup")
    sent = []
    original = Workspace.run

    def spy(self, op_name, args, actor=None):
        sent.append(args.get("type"))
        return original(self, op_name, args, actor)

    monkeypatch.setattr(Workspace, "run", spy)
    # the owner's package first
    assert op("add_attribute", el=store, name="a", type="Dup").status_code == 200
    assert sent[-1] == local
    attr = client.get(f"{API}/items/{store}").json()["attributes"][-1]["guid"]
    assert op("update_attribute", attr=attr, type=" Dup ").status_code == 200
    assert sent[-1] == local
    # else the one element of that name
    assert op("update_attribute", attr=attr, type="Store").status_code == 200
    assert sent[-1] == store
    # ambiguous from elsewhere, a path, a GUID and a primitive go as typed
    op("add_attribute", el=outside, name="b", type="Dup")
    assert sent[-1] == "Dup"
    for typed in (STORE, store, "long"):
        assert op("update_attribute", attr=attr, type=typed).status_code == 200
        assert sent[-1] == typed


def test_revert_any_change(client, model_copy, monkeypatch):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    _workspace(client.app).run("update_element", {"el": store, "notes": "by an agent"}, actor="mcp:x")
    events = []
    monkeypatch.setattr(client.app.state.events, "emit", lambda *a, **k: events.append(a))
    r = _revert(client, 0)
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["open"] and info["pending"] == 1 and info["undoable"] is False
    item = client.get(f"{API}/items/{store}").json()
    assert item["name"] == "Store" and item["notes"] == "by an agent"
    [(model, type_, touched, actor)] = events
    assert (model, type_, actor) == ("nafv4", "revert", "ui") and store in touched
    saved = yaml.safe_load(_workspace(client.app).working_file.read_text())
    assert [op["actor"] for op in saved["ops"]] == ["mcp:x"]
    # the agent's change too
    assert _revert(client, 0).status_code == 200
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_revert_refused_names_the_dependent_change(client, model_copy, monkeypatch):
    _open(client)
    r = client.post(f"{API}/ops", json={"op": "create_element", "args": {"package": DATA, "name": "Fresh"}})
    assert r.status_code == 200, r.text
    fresh = r.json()["guid"]
    _rename(client, fresh, "Renamed")
    working = _workspace(client.app).working_file.read_text()
    events = []
    monkeypatch.setattr(client.app.state.events, "emit", lambda *a, **k: events.append(a))
    r = _revert(client, 0)
    assert r.status_code == 400
    assert r.json()["detail"].startswith("change 2 (update_element) depends on it: ")
    assert r.json()["depends_on"] == 1
    assert events == []
    assert _workspace(client.app).working_file.read_text() == working
    assert client.get(f"{API}/session").json()["pending"] == 2
    assert client.get(f"{API}/items/{fresh}").json()["name"] == "Renamed"


def test_revert_unknown_index_404(client, model_copy):
    _open(client)
    _rename(client, _guid(model_copy, STORE), "Shop")
    r = client.post(f"{API}/ops/1/revert", json={"serial": 1, "session_id": _sid(client)})
    assert r.status_code == 404
    assert "no change 1" in r.json()["detail"]


def test_revert_without_session_409(client):
    r = client.post(f"{API}/ops/0/revert", json={"serial": 1, "session_id": "x"})
    assert r.status_code == 409


def _sid(client):
    return client.get(f"{API}/session").json()["session_id"]


def _revert(client, index):
    """Revert change ``index`` as the browser does: naming the change it lists there."""
    entry = client.get(f"{API}/changes").json()[index]
    return client.post(f"{API}/ops/{index}/revert", json={"serial": entry["serial"], "session_id": entry["session_id"]})


def test_revert_of_a_stale_twin_is_409(client, model_copy, monkeypatch):
    """Two changes with the same name and (whole-second) time: the serial still tells them apart, across a resume."""
    from datetime import datetime

    store = _guid(model_copy, STORE)
    _open(client)
    workspace = _workspace(client.app)
    monkeypatch.setattr(workspace.session, "clock", lambda: datetime(2026, 1, 2, 3, 4, 5))
    for notes in ("a", "b"):
        assert client.post(
            f"{API}/ops", json={"op": "update_element", "args": {"el": store, "notes": notes}}
        ).is_success
    listed = client.get(f"{API}/changes").json()
    assert (listed[0]["op"], listed[0]["at"]) == (listed[1]["op"], listed[1]["at"])
    assert listed[0]["serial"] != listed[1]["serial"]
    assert _revert(client, 0).status_code == 200  # another tab took back change 0; change 1 is now change 0
    workspace.close()
    _open(client, resume=True)
    working = workspace.working_file.read_text()
    r = client.post(f"{API}/ops/0/revert", json={"serial": listed[0]["serial"], "session_id": listed[0]["session_id"]})
    assert r.status_code == 409
    assert "reload first" in r.json()["detail"]
    assert workspace.working_file.read_text() == working
    assert client.get(f"{API}/session").json()["pending"] == 1


@pytest.mark.parametrize("ending", ["commit", "discard"])
def test_stale_revert_across_a_new_session_is_409(client, model_copy, ending):
    """A tab that listed the old session's change 1 must not revert the new session's first change (serial 1)."""
    store = _guid(model_copy, STORE)
    first = _open(client)["session_id"]
    _rename(client, store, "Shop")
    stale = client.get(f"{API}/changes").json()[0]
    assert stale["serial"] == 1 and stale["session_id"] == first
    end = client.post(f"{API}/session/commit") if ending == "commit" else client.delete(f"{API}/session")
    assert end.status_code == 200
    second = _open(client)["session_id"]
    assert second != first
    _rename(client, store, "Shed")
    mine = client.get(f"{API}/changes").json()[0]
    assert mine["serial"] == 1 and mine["session_id"] == second
    working = _workspace(client.app).working_file.read_text()
    r = client.post(f"{API}/ops/0/revert", json={"serial": 1, "session_id": first})
    assert r.status_code == 409
    assert _workspace(client.app).working_file.read_text() == working
    assert client.get(f"{API}/session").json()["pending"] == 1
    assert _revert(client, 0).status_code == 200


def test_session_id_kept_by_resume_refocus_and_revert(client, model_copy):
    store = _guid(model_copy, STORE)
    sid = _open(client)["session_id"]
    _rename(client, store, "Shop")
    _rename(client, store, "Shed")
    assert _revert(client, 0).json()["session_id"] == sid
    assert _open(client, focus=(), policy=None, refocus=True)["session_id"] == sid
    _workspace(client.app).close()
    assert _open(client, resume=True)["session_id"] == sid
    assert [c["session_id"] for c in client.get(f"{API}/changes").json()] == [sid]


def test_working_file_without_a_session_id_gets_one_and_keeps_it(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    workspace = _workspace(client.app)
    saved = yaml.safe_load(workspace.working_file.read_text())
    assert isinstance(saved.pop("session_id"), str)
    workspace.working_file.write_text(yaml.safe_dump(saved, sort_keys=False))
    workspace.close()
    sid = _open(client, resume=True)["session_id"]
    assert sid and yaml.safe_load(workspace.working_file.read_text())["session_id"] == sid
    workspace.close()
    assert _open(client, resume=True)["session_id"] == sid


def test_batch_op_outcome_lists_every_result(client, model_copy):
    store = _guid(model_copy, STORE)
    _open(client)
    steps = [{"op": "update_element", "args": {"el": store, "name": "A"}}] * 2
    r = client.post(f"{API}/ops", json={"op": "batch", "args": {"ops": steps}})
    assert r.status_code == 200, r.text
    assert r.json()["guid"] is None and r.json()["guids"] == [store, store]


def test_revert_of_a_change_that_moved_is_409(client, model_copy, monkeypatch):
    store = _guid(model_copy, STORE)
    _open(client)
    _rename(client, store, "Shop")
    _rename(client, store, "Shed")
    listed = client.get(f"{API}/changes").json()
    client.post(f"{API}/ops/undo")  # another tab undid change 1 meanwhile; this one still lists it
    _workspace(client.app).run("update_element", {"el": store, "notes": "agent"}, actor="mcp:x")
    working = _workspace(client.app).working_file.read_text()
    events = []
    monkeypatch.setattr(client.app.state.events, "emit", lambda *a, **k: events.append(a))
    r = client.post(f"{API}/ops/1/revert", json={"serial": listed[1]["serial"], "session_id": listed[1]["session_id"]})
    assert r.status_code == 409
    now = client.get(f"{API}/changes").json()[1]
    assert r.json()["detail"] == f"change 1 is now another one (update_element #{now['serial']}); reload first"
    assert events == [] and _workspace(client.app).working_file.read_text() == working
    assert client.get(f"{API}/session").json()["pending"] == 2
    # a body is required
    assert client.post(f"{API}/ops/0/revert").status_code == 422
