"""The text API: a package as text, the plan of an edited text, and its application as one batch."""

import pytest

from eaedit import Session
from eaedit.resolve import guid_of
from eaedit.text import render_package
from eaedit.ui.edit import WIDEN_HINT

API = "/api/models/nafv4"
DATA = "Model::core::data"
OTHER = "Model::core::common::types"


def _pkg(model_copy, name):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find(name, kinds=("package",))))
    finally:
        s.backend.close()


@pytest.fixture
def data(model_copy):
    return _pkg(model_copy, DATA)


def _url(guid, tail=""):
    return f"{API}/text/package/{guid}{tail}"


def _open(client, focus=(DATA,), policy="package"):
    r = client.post(f"{API}/session", json={"focus": list(focus), "policy": policy})
    assert r.status_code == 200, r.text


def _view(client, guid):
    return client.get(_url(guid)).json()


def _insert_attribute(view):
    """``extra_note`` as Store's FIRST attribute: the others move down, so the order changes too."""
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
    assert text != view["text"]
    return {"text": text, "base": view["base"], "flips": []}


def _append_attribute(view):
    """``extra_note`` as Store's LAST attribute: nothing else moves."""
    head, rest = view["text"].split("class Store(Struct):\n", 1)
    block, sep, tail = rest.partition("\n\n")
    text = f"{head}class Store(Struct):\n{block}\n    extra_note: string{sep}{tail}"
    assert text != view["text"]
    return {"text": text, "base": view["base"], "flips": []}


def test_get_text_is_the_render(client, data, model_copy):
    view = _view(client, data)
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        assert view["text"] == render_package(s, data)
    finally:
        s.backend.close()
    assert view["scope"] == "package"
    assert view["target"] == data
    assert "#notes" in view["base"]


def test_get_unknown_target(client):
    assert client.get(_url("nope")).status_code in (400, 404)


def test_plan_of_unchanged_text_is_empty(client, data):
    view = _view(client, data)
    r = client.post(_url(data, "/plan"), json={"text": view["text"], "base": view["base"], "flips": []})
    assert r.status_code == 200, r.text
    assert r.json() == {"items": [], "errors": [], "conflicts": [], "warnings": []}


def test_plan_runs_nothing(client, data):
    _open(client)
    r = client.post(_url(data, "/plan"), json=_insert_attribute(_view(client, data)))
    assert [i["kind"] for i in r.json()["items"]] == ["create", "update"]
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_plan_emits_no_event_and_needs_no_session(client, app, data):
    seen = []
    real = app.state.events.emit
    app.state.events.emit = lambda *a, **k: (seen.append(a), real(*a, **k))[1]
    r = client.post(_url(data, "/plan"), json=_insert_attribute(_view(client, data)))
    assert r.status_code == 200, r.text
    assert [i["kind"] for i in r.json()["items"]] == ["create", "update"]
    assert seen == []
    assert client.get(f"{API}/session").json()["open"] is False


def test_apply_append_is_one_create_item(client, data):
    _open(client)
    body = _append_attribute(_view(client, data))
    plan = client.post(_url(data, "/plan"), json=body).json()
    assert [i["kind"] for i in plan["items"]] == ["create"]
    r = client.post(_url(data, "/apply"), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 1
    assert [c["op"] for c in client.get(f"{API}/changes").json()] == ["batch"]
    assert "extra_note" in _view(client, data)["text"]


def _diagram(model_copy):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find("Model::core::data::identifier", kinds=("diagram",))))
    finally:
        s.backend.close()


def _dview(client, guid):
    r = client.get(f"{API}/text/diagram/{guid}")
    assert r.status_code == 200, r.text
    return r.json()


def test_diagram_text_plan_and_apply(client, model_copy):
    guid = _diagram(model_copy)
    view = _dview(client, guid)
    assert view["scope"] == "diagram" and view["target"] == guid and view["text"]
    same = {"text": view["text"], "base": view["base"], "flips": []}
    r = client.post(f"{API}/text/diagram/{guid}/plan", json=same)
    assert r.json() == {"items": [], "errors": [], "conflicts": [], "warnings": []}
    # a syntax error is reported for a diagram text too, and refuses the apply
    _open(client)
    bad = {**same, "text": "class (:\n"}
    r = client.post(f"{API}/text/diagram/{guid}/apply", json=bad)
    assert r.status_code == 400 and r.json()["errors"]
    # an edit applies as one batch
    head, rest = view["text"].split("class ", 1)
    edited = {**same, "text": f"{head}class {rest.replace(':', ':' + chr(10) + '    extra_note: string', 1)}"}
    r = client.post(f"{API}/text/diagram/{guid}/apply", json=edited)
    assert r.status_code == 200, r.text
    # the new first attribute, and the attribute order it shifts
    assert r.json()["applied"] == 2, r.json()
    assert [c["op"] for c in client.get(f"{API}/changes").json()] == ["batch"]
    assert client.post(f"{API}/ops/undo").status_code == 200
    # an unchanged text applies nothing
    r = client.post(f"{API}/text/diagram/{guid}/apply", json=same)
    assert r.status_code == 200
    same_body = r.json()
    assert {k: same_body[k] for k in ("applied", "conflicts", "outcome", "created")} == {
        "applied": 0,
        "conflicts": [],
        "outcome": None,
        "created": 0,
    }
    assert (same_body["text"], same_body["base"]) == (view["text"], view["base"])
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_plan_reports_syntax_errors(client, data):
    view = _view(client, data)
    r = client.post(_url(data, "/plan"), json={"text": "class (:\n", "base": view["base"], "flips": []})
    assert r.status_code == 200
    assert r.json()["errors"] and r.json()["items"] == []


def test_apply_is_one_undoable_batch(client, data):
    _open(client)
    r = client.post(_url(data, "/apply"), json=_insert_attribute(_view(client, data)))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["applied"] == 2 and body["conflicts"] == []
    assert body["outcome"]["index"] == 0
    changes = client.get(f"{API}/changes").json()
    assert [c["op"] for c in changes] == ["batch"]
    assert "extra_note" in _view(client, data)["text"]
    assert client.post(f"{API}/ops/undo").status_code == 200
    assert "extra_note" not in _view(client, data)["text"]
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_apply_emits_one_op_event(client, app, data):
    _open(client)
    seen = []
    real = app.state.events.emit
    app.state.events.emit = lambda *a, **k: (seen.append(a), real(*a, **k))[1]
    client.post(_url(data, "/apply"), json=_insert_attribute(_view(client, data)))
    assert [a[1] for a in seen] == ["op"]


def test_apply_without_session_is_409(client, data):
    r = client.post(_url(data, "/apply"), json=_insert_attribute(_view(client, data)))
    assert r.status_code == 409
    assert r.json()["detail"] == "no session"


def test_apply_with_errors_is_400_and_logs_nothing(client, data):
    _open(client)
    view = _view(client, data)
    r = client.post(_url(data, "/apply"), json={"text": "class (:\n", "base": view["base"], "flips": []})
    assert r.status_code == 400
    body = r.json()
    assert body["detail"].startswith("the text has errors: line 1:")
    assert body["errors"] and body["errors"][0]["line"] == 1
    assert set(body["errors"][0]) == {"line", "col", "end_line", "end_col", "message"}
    assert body["errors"][0]["message"] in body["detail"]
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_apply_conflict_is_listed_and_the_rest_applied(client, data):
    _open(client)
    view = _view(client, data)
    # edit two classes in the text, while another edit changes one of them in the model
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
    text = text.replace("class FlexibleName(Struct):\n", "class FlexibleName(Struct):\n    other_note: string\n", 1)
    store = next(i for i in client.get(f"{API}/tree", params={"parent": data}).json() if i["name"] == "Store")
    r = client.post(f"{API}/ops", json={"op": "add_attribute", "args": {"el": store["guid"], "name": "sneaky"}})
    assert r.status_code == 200, r.text
    r = client.post(_url(data, "/apply"), json={"text": text, "base": view["base"], "flips": []})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["applied"] == 2  # FlexibleName only: the new attribute, and the order of its attributes
    assert [c["kind"] for c in body["conflicts"]] == ["conflict"]
    now = _view(client, data)["text"]
    assert "other_note" in now and "extra_note" not in now
    assert [c["op"] for c in client.get(f"{API}/changes").json()] == ["add_attribute", "batch"]
    # the new base: the model's after the apply, except the refused class keeps the base the edits had
    after = _view(client, data)
    assert body["model_text"] == after["text"]
    store_key = next(k for k in view["base"] if k.endswith("/Store"))
    assert body["base"][store_key] == view["base"][store_key] != after["base"][store_key]
    assert {k: v for k, v in body["base"].items() if k != store_key} == {
        k: v for k, v in after["base"].items() if k != store_key
    }
    assert body["created"] == 0
    # the new text: the model's, but the refused class as the user wrote it
    assert "extra_note" in body["text"] and "sneaky" not in body["text"] and "other_note" in body["text"]
    # applied again over the new base, the kept edits are refused again: the model's change is never overwritten
    r = client.post(_url(data, "/apply"), json={"text": body["text"], "base": body["base"], "flips": []})
    assert r.status_code == 200, r.text
    again = r.json()
    assert again["applied"] == 0 and [c["kind"] for c in again["conflicts"]] == ["conflict"]
    assert "sneaky" in _view(client, data)["text"]


def _attribute_op(client, data, cls, name):
    guid = next(i for i in client.get(f"{API}/tree", params={"parent": data}).json() if i["name"] == cls)["guid"]
    r = client.post(f"{API}/ops", json={"op": "add_attribute", "args": {"el": guid, "name": name, "type": "long"}})
    assert r.status_code == 200, r.text


def test_partial_apply_text_shows_the_model_but_the_refused_items(client, data):
    _open(client)
    view = _view(client, data)
    brand = "class Brand(Struct):\n    a: long\n"
    r = client.post(_url(data, "/apply"), json={"text": view["text"] + "\n" + brand, "base": view["base"], "flips": []})
    assert r.status_code == 200, r.text
    view = _view(client, data)
    assert brand in view["text"]
    # the user: edits Store and FlexibleName, deletes Brand; an agent meanwhile changes Store and IdentifierOrName
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
    text = text.replace("class FlexibleName(Struct):\n", "class FlexibleName(Struct):\n    other_note: string\n", 1)
    text = text.replace(brand, "del Brand\n", 1)
    _attribute_op(client, data, "Store", "sneaky")
    _attribute_op(client, data, "IdentifierOrName", "agent_y")
    r = client.post(_url(data, "/apply"), json={"text": text, "base": view["base"], "flips": []})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["summary"] for c in body["conflicts"]] == ["! Store changed in the model since the text was loaded"]
    # the editor's new text: the agent's IdentifierOrName, FlexibleName applied, Brand and its del gone, Store as
    # the user wrote it
    out = body["text"]
    assert "agent_y" in out and "other_note" in out and "extra_note" in out
    assert "sneaky" not in out and "Brand" not in out
    model = _view(client, data)["text"]
    assert out != model and body["model_text"] == model
    # planned again: only the refused Store; nothing for the agent's change, no error for the applied del
    r = client.post(_url(data, "/plan"), json={"text": out, "base": body["base"], "flips": []})
    plan = r.json()
    assert plan["items"] == [] and plan["errors"] == []
    assert [c["summary"] for c in plan["conflicts"]] == ["! Store changed in the model since the text was loaded"]
    # applied again: still refused, the agent's changes stay
    r = client.post(_url(data, "/apply"), json={"text": out, "base": body["base"], "flips": []})
    again = r.json()
    assert again["applied"] == 0 and len(again["conflicts"]) == 1
    model = _view(client, data)["text"]
    assert "agent_y" in model and "sneaky" in model and "extra_note" not in model


def test_apply_counts_created_classes_and_returns_the_new_text(client, data):
    _open(client)
    view = _view(client, data)
    text = view["text"] + "\nclass Brand(Struct):\n    a: long\n"
    r = client.post(_url(data, "/apply"), json={"text": text, "base": view["base"], "flips": []})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 1
    after = _view(client, data)
    assert (body["text"], body["model_text"], body["base"]) == (after["text"], after["text"], after["base"])


def test_apply_outside_focus_is_refused_with_outside(client, data, model_copy):
    _open(client, focus=(OTHER,))
    r = client.post(_url(data, "/apply"), json=_insert_attribute(_view(client, data)))
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["detail"].endswith(WIDEN_HINT)
    assert body["outside"]
    assert "errors" not in body  # only a text with errors carries them
    assert client.get(f"{API}/session").json()["pending"] == 0
