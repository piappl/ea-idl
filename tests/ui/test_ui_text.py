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
    assert view["kind_words"] == ["Struct", "Union", "Enum", "Map"]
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


MESSAGE_PKG = "{3522A830-8853-4c52-9908-40871435BB3B}"
STORE_CONFLICT = "! Store changed in the model since the text was loaded"


def _guid(client, package, name):
    return next(i for i in client.get(f"{API}/tree", params={"parent": package}).json() if i["name"] == name)["guid"]


def _op(client, op, **args):
    r = client.post(f"{API}/ops", json={"op": op, "args": args})
    assert r.status_code == 200, r.text


def _add(text, header, line):
    """``text`` with ``line`` as the first attribute under ``header``."""
    assert header in text
    return text.replace(header, f"{header}    {line}\n", 1)


def _apply(client, url, text, base):
    r = client.post(url, json={"text": text, "base": base, "flips": []})
    assert r.status_code == 200, r.text
    return r.json()


def _replan(client, url, body):
    r = client.post(url, json={"text": body["text"], "base": body["base"], "flips": []})
    assert r.status_code == 200, r.text
    return r.json()


def _classes(text):
    return [line.split("(")[0].split(":")[0][6:] for line in text.splitlines() if line.startswith("class ")]


def test_refused_renames_keep_their_place_and_are_refused_again(client, data):
    _open(client)
    view = _view(client, data)
    text = _add(view["text"], "class FlexibleName(Struct):\n", "flex_note: string")
    text = text.replace("class FlexibleName(Struct):", "class FlexibleNameNew(Struct):", 1)
    text = _add(text, "class IdentifierOrName(Union):\n", "ident_note: string")
    text = text.replace("class IdentifierOrName(Union):", "class IdentifierOrNameNew(Union):", 1)
    text = _add(text, "class Store(Struct):\n", "extra_note: string")
    # meanwhile an agent changes both renamed classes and renames Store
    _op(client, "add_attribute", el=_guid(client, data, "FlexibleName"), name="agent_f", type="long")
    _op(client, "add_attribute", el=_guid(client, data, "IdentifierOrName"), name="agent_i", type="long")
    _op(client, "update_element", el=_guid(client, data, "Store"), name="StoreZ")
    body = _apply(client, _url(data, "/apply"), text, view["base"])
    assert body["applied"] == 0 and len(body["conflicts"]) == 3
    # every refused item where the user had it: the renamed ones in the model items' places, Store (gone from
    # the model) after the item before it in the user's text
    order = _classes(body["text"])
    assert order.index("FlexibleNameNew") < order.index("FlexibleNameValues") < order.index("IdentifierOrNameNew")
    assert order.index("MeasurementTypeEnum") + 1 == order.index("Store")
    assert "FlexibleName" not in order and "IdentifierOrName" not in order and "StoreZ" in order
    # planned again: the same three conflicts, nothing to do; applied again: nothing created
    plan = _replan(client, _url(data, "/plan"), body)
    assert plan["items"] == [] and plan["errors"] == [] and len(plan["conflicts"]) == 3
    again = _apply(client, _url(data, "/apply"), body["text"], body["base"])
    assert (again["applied"], again["created"], len(again["conflicts"])) == (0, 0, 3)
    names = _classes(_view(client, data)["text"])
    assert "FlexibleNameNew" not in names and "IdentifierOrNameNew" not in names
    assert {"FlexibleName", "IdentifierOrName", "StoreZ"} <= set(names)


def test_refused_rename_round(client, data):
    _open(client)
    view = _view(client, data)
    text = view["text"].replace("class Store(Struct):", "class Shop(Struct):", 1)
    _op(client, "add_attribute", el=_guid(client, data, "Store"), name="sneaky", type="long")
    body = _apply(client, _url(data, "/apply"), text, view["base"])
    assert [c["summary"] for c in body["conflicts"]] == [STORE_CONFLICT]
    order = _classes(body["text"])
    assert "Shop" in order and "Store" not in order
    assert order.index("MeasurementTypeEnum") + 1 == order.index("Shop")
    plan = _replan(client, _url(data, "/plan"), body)
    assert plan["items"] == [] and [c["summary"] for c in plan["conflicts"]] == [STORE_CONFLICT]
    again = _apply(client, _url(data, "/apply"), body["text"], body["base"])
    assert (again["applied"], again["created"]) == (0, 0)
    names = _classes(_view(client, data)["text"])
    assert "Store" in names and "Shop" not in names


def test_refused_del_stays_and_is_refused_again(client, data):
    _open(client)
    view = _view(client, data)
    brand = "class Brand(Struct):\n    a: long\n"
    _apply(client, _url(data, "/apply"), view["text"] + "\n" + brand, view["base"])
    view = _view(client, data)
    text = view["text"].replace(brand, "del Brand\n", 1)
    _op(client, "add_attribute", el=_guid(client, data, "Brand"), name="b", type="long")
    body = _apply(client, _url(data, "/apply"), text, view["base"])
    assert [c["summary"] for c in body["conflicts"]] == ["! Brand changed in the model since the text was loaded"]
    assert "del Brand" in body["text"] and "class Brand(" not in body["text"]
    plan = _replan(client, _url(data, "/plan"), body)
    assert plan["items"] == [] and plan["errors"] == [] and len(plan["conflicts"]) == 1
    again = _apply(client, _url(data, "/apply"), body["text"], body["base"])
    assert (again["applied"], len(again["conflicts"])) == (0, 1)
    assert "class Brand(" in _view(client, data)["text"]


def test_refused_items_in_two_diagram_sections(client, model_copy, data):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        diagram = guid_of(s.working.resolve(s.find("Model::core::message::message", kinds=("diagram",))))
    finally:
        s.backend.close()
    _open(client, focus=(DATA, "Model::core::message"))
    view = _dview(client, diagram)
    text = _add(view["text"], "class Options(Map):\n", "opt_note: string")
    text = _add(text, "class FlexibleName(Struct):\n", "flex_note: string")
    text = _add(text, "class Message(Struct):\n", "msg_note: string")  # applied
    _op(client, "add_attribute", el=_guid(client, MESSAGE_PKG, "Options"), name="agent_o", type="long")
    _op(client, "add_attribute", el=_guid(client, data, "FlexibleName"), name="agent_f", type="long")
    url = f"{API}/text/diagram/{diagram}"
    body = _apply(client, f"{url}/apply", text, view["base"])
    assert len(body["conflicts"]) == 2 and body["applied"] >= 1
    message_part, data_part = body["text"].split("# %% core.data", 1)
    assert "opt_note" in message_part and "agent_o" not in message_part and "msg_note" in message_part
    assert "flex_note" in data_part and "agent_f" not in data_part
    assert message_part.count("# %% core.message") == 1
    plan = _replan(client, f"{url}/plan", body)
    assert plan["items"] == [] and plan["errors"] == [] and len(plan["conflicts"]) == 2
    again = _apply(client, f"{url}/apply", body["text"], body["base"])
    assert (again["applied"], again["created"], len(again["conflicts"])) == (0, 0, 2)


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


def test_diagram_apply_counts_created_classes(client, model_copy):
    guid = _diagram(model_copy)
    _open(client, focus=(), policy="connected")
    view = _dview(client, guid)
    text = view["text"] + "\nclass Brand(Struct):\n    a: long\n"
    r = client.post(f"{API}/text/diagram/{guid}/apply", json={"text": text, "base": view["base"], "flips": []})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1
    assert "class Brand" in _dview(client, guid)["text"]


def test_rename_follow_on_outside_the_session_focus_is_warned(client, data):
    view = _view(client, data)
    body = {"text": view["text"].replace("class FlexibleName", "class FlexName"), "base": view["base"], "flips": []}
    # no session: the whole model, no warning
    plan = client.post(_url(data, "/plan"), json=body).json()
    assert plan["warnings"] == []
    assert plan["items"][0]["summary"].endswith("also sets type text of 1 attribute(s) in core.message")
    _open(client)  # focus core.data, policy package
    plan = client.post(_url(data, "/plan"), json=body).json()
    [warning] = plan["warnings"]
    assert warning["message"].endswith("widen the focus to include core.message before applying")


@pytest.mark.parametrize(("policy", "warned"), [("package", 1), ("connected", 1), ("advisory", 0), ("off", 0)])
def test_rename_follow_on_warning_only_where_the_policy_refuses(client, data, policy, warned):
    view = _view(client, data)
    body = {"text": view["text"].replace("class FlexibleName", "class FlexName"), "base": view["base"], "flips": []}
    _open(client, policy=policy)
    assert len(client.post(_url(data, "/plan"), json=body).json()["warnings"]) == warned


def test_plan_conflict_carries_the_model_and_user_text(client, data):
    _open(client)
    view = _view(client, data)
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
    store = next(i for i in client.get(f"{API}/tree", params={"parent": data}).json() if i["name"] == "Store")
    client.post(f"{API}/ops", json={"op": "add_attribute", "args": {"el": store["guid"], "name": "sneaky"}})
    plan = client.post(_url(data, "/plan"), json={"text": text, "base": view["base"], "flips": []}).json()
    [c] = plan["conflicts"]
    assert c["model_text"].startswith("class Store(Struct):")
    assert "sneaky" in c["model_text"] and "extra_note" not in c["model_text"]
    assert "extra_note" in c["user_text"] and "sneaky" not in c["user_text"]
    lines = text.split("\n")
    assert "\n".join(lines[c["user_start_line"] - 1 : c["user_end_line"]]) == c["user_text"]
    assert all(i["model_text"] is None for i in plan["items"])


def _take_text(text, c):
    """``text`` with the conflict's lines replaced as Take model's does: by ``take_text``."""
    lines = text.split("\n")
    lines[c["user_start_line"] - 1 : c["user_end_line"]] = c["take_text"].split("\n")
    return "\n".join(lines)


def test_take_models_keeps_a_comment_between_a_typedef_and_its_docstring(client, model_copy):
    types = _pkg(model_copy, OTHER)
    _open(client, focus=(OTHER,))
    view = _view(client, types)
    text = view["text"].replace('"""ISO timestamp"""\n', '# mine\n"""ISO timestamp, edited"""\n')
    assert text != view["text"]
    time_ = next(i for i in client.get(f"{API}/tree", params={"parent": types}).json() if i["name"] == "Time")
    client.post(f"{API}/ops", json={"op": "update_element", "args": {"el": time_["guid"], "notes": "changed"}})
    body = {"text": text, "base": view["base"], "flips": []}
    [c] = client.post(_url(types, "/plan"), json=body).json()["conflicts"]
    assert c["take_text"] == c["model_text"] + "\n# mine"
    taken = _take_text(text, c)
    assert "# mine" in taken and "edited" not in taken
    plan = client.post(_url(types, "/plan"), json={**body, "text": taken}).json()
    assert plan["conflicts"] == [] and plan["items"] == [] and plan["errors"] == []


def test_take_models_keeps_a_comment_between_a_class_and_its_stub(client, data):
    _open(client)
    store = next(i for i in client.get(f"{API}/tree", params={"parent": data}).json() if i["name"] == "Store")
    r = client.post(
        f"{API}/ops", json={"op": "create_element", "args": {"name": "Inner", "type": "Note", "parent": store["guid"]}}
    )
    assert r.status_code == 200, r.text
    view = _view(client, data)
    stub = next(line for line in view["text"].split("\n") if "Inner" in line)
    assert stub.startswith("    # read-only:")
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
    text = text.replace(f"\n{stub}", f"\n# mine\n{stub}", 1)
    client.post(f"{API}/ops", json={"op": "add_attribute", "args": {"el": store["guid"], "name": "sneaky"}})
    body = {"text": text, "base": view["base"], "flips": []}
    [c] = client.post(_url(data, "/plan"), json=body).json()["conflicts"]
    taken = _take_text(text, c)
    assert "# mine" in taken and "extra_note" not in taken and taken.count("Inner") == 1
    plan = client.post(_url(data, "/plan"), json={**body, "text": taken}).json()
    assert plan["conflicts"] == [] and plan["items"] == [] and plan["errors"] == []


def test_take_text_is_the_model_text_when_nothing_is_kept(client, data):
    _open(client)
    view = _view(client, data)
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
    _, c = _conflict(client, data, "Store", text)
    assert c["take_text"] == c["model_text"]


def test_request_without_base_plans_edits_without_conflicts(client, data):
    view = _view(client, data)
    text = view["text"].replace("class FlexibleName", "class FlexName")
    text = _add(text, "class Store(Struct):\n", "extra_note: string")
    r = client.post(_url(data, "/plan"), json={"text": text})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["conflicts"] == [] and plan["errors"] == []
    summaries = [i["summary"] for i in plan["items"]]
    assert any(s.startswith("~ rename FlexibleName → FlexName") for s in summaries)
    assert any(s.startswith("+ Store.extra_note") for s in summaries)


def test_conflict_item_taken_as_the_models_is_no_conflict(client, data):
    _open(client)
    view = _view(client, data)
    text = view["text"].replace("class Store(Struct):\n", "class Store(Struct):\n    extra_note: string\n", 1)
    store = next(i for i in client.get(f"{API}/tree", params={"parent": data}).json() if i["name"] == "Store")
    client.post(f"{API}/ops", json={"op": "add_attribute", "args": {"el": store["guid"], "name": "sneaky"}})
    body = {"text": text, "base": view["base"], "flips": []}
    [c] = client.post(_url(data, "/plan"), json=body).json()["conflicts"]
    lines = text.split("\n")
    lines[c["user_start_line"] - 1 : c["user_end_line"]] = c["model_text"].split("\n")
    plan = client.post(_url(data, "/plan"), json={**body, "text": "\n".join(lines)}).json()
    assert plan["conflicts"] == [] and plan["items"] == [] and plan["errors"] == []


def _conflict(client, data, name, text):
    """``text`` planned after the model changed class ``name`` under it: the one conflict."""
    view = _view(client, data)
    el = next(i for i in client.get(f"{API}/tree", params={"parent": data}).json() if i["name"] == name)
    client.post(f"{API}/ops", json={"op": "add_attribute", "args": {"el": el["guid"], "name": "sneaky"}})
    body = {"text": text, "base": view["base"], "flips": []}
    [c] = client.post(_url(data, "/plan"), json=body).json()["conflicts"]
    return body, c


def _take(text, c):
    lines = text.split("\n")
    lines[c["user_start_line"] - 1 : c["user_end_line"]] = c["model_text"].split("\n")
    return "\n".join(lines)


def test_take_models_keeps_a_comment_after_the_item(client, data):
    _open(client)
    view = _view(client, data)
    head, rest = view["text"].split("class Store(Struct):\n", 1)
    block, sep, tail = rest.partition("\n\n")
    block = block.rstrip("\n")  # Store may be the text's last item
    text = f"{head}class Store(Struct):\n    extra_note: string\n{block}\n# keep me\n{sep}{tail}"
    body, c = _conflict(client, data, "Store", text)
    assert text.split("\n")[c["user_end_line"] - 1] == block.split("\n")[-1]
    taken = _take(text, c)
    assert "# keep me" in taken and "extra_note" not in taken
    plan = client.post(_url(data, "/plan"), json={**body, "text": taken}).json()
    assert plan["conflicts"] == [] and plan["items"] == [] and plan["errors"] == []


def test_take_models_replaces_a_decorated_class_from_its_first_decorator(client, data):
    _open(client)
    view = _view(client, data)
    text = view["text"].replace("class Measurement(Union):\n", "class Measurement(Union):\n    extra_note: string\n", 1)
    body, c = _conflict(client, data, "Measurement", text)
    assert text.split("\n")[c["user_start_line"] - 1] == '@stereotype("collapse")'
    assert c["user_text"].startswith('@stereotype("collapse")')
    taken = _take(text, c)
    assert taken.count('@stereotype("collapse")') == 1
    plan = client.post(_url(data, "/plan"), json={**body, "text": taken}).json()
    assert plan["conflicts"] == [] and plan["items"] == [] and plan["errors"] == []
