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


def _add_attribute(view):
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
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
    r = client.post(_url(data, "/plan"), json=_add_attribute(_view(client, data)))
    assert [i["kind"] for i in r.json()["items"]] == ["create", "update"]
    assert client.get(f"{API}/session").json()["pending"] == 0


def test_plan_reports_syntax_errors(client, data):
    view = _view(client, data)
    r = client.post(_url(data, "/plan"), json={"text": "class (:\n", "base": view["base"], "flips": []})
    assert r.status_code == 200
    assert r.json()["errors"] and r.json()["items"] == []


def test_apply_is_one_undoable_batch(client, data):
    _open(client)
    r = client.post(_url(data, "/apply"), json=_add_attribute(_view(client, data)))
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
    client.post(_url(data, "/apply"), json=_add_attribute(_view(client, data)))
    assert [a[1] for a in seen] == ["op"]


def test_apply_without_session_is_409(client, data):
    r = client.post(_url(data, "/apply"), json=_add_attribute(_view(client, data)))
    assert r.status_code == 409
    assert r.json()["detail"] == "no session"


def test_apply_with_errors_is_400_and_logs_nothing(client, data):
    _open(client)
    view = _view(client, data)
    r = client.post(_url(data, "/apply"), json={"text": "class (:\n", "base": view["base"], "flips": []})
    assert r.status_code == 400
    assert "errors" in r.json()["detail"]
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


def test_apply_outside_focus_is_refused_with_outside(client, data, model_copy):
    _open(client, focus=(OTHER,))
    r = client.post(_url(data, "/apply"), json=_add_attribute(_view(client, data)))
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["detail"].endswith(WIDEN_HINT)
    assert body["outside"]
    assert client.get(f"{API}/session").json()["pending"] == 0
