"""The review API: changes grouped by item with the diagrams each affects, before/after diagrams with change marks,
integrity issues and warnings."""

import time

import pytest

from eaedit.ui.index import index_for

API = "/api/models/nafv4"
DATA = "Model::core::data"
STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"
FLEX_NAME = "{94C34A94-F3BE-4b45-93DA-124E424CDD55}"
FLEX_VALUES = "{F77B9D20-EBC5-4180-99DE-35B205240F55}"
FLEX_LINK = "{9BCB5670-6816-41d8-BD2F-734365CB28C6}"  # FlexibleName -> FlexibleNameValues
IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"
NAME = "{C80FCE8A-8284-4170-8861-36ECC06D8915}"
D_FLEXIBLE = "{95DEF889-09FC-4a48-8F89-006A14B4402D}"
D_IDENTIFIER = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}"
D_SEQUENCES = "{DD644452-050E-43c4-8D79-745FE2138790}"


def _open(client, focus=("Model::core",), policy="package"):
    r = client.post(f"{API}/session", json={"focus": list(focus), "policy": policy})
    assert r.status_code == 200, r.text


def _op(client, op, **args):
    r = client.post(f"{API}/ops", json={"op": op, "args": args})
    assert r.status_code == 200, r.text
    return r.json()


def _review(client):
    r = client.get(f"{API}/review")
    assert r.status_code == 200, r.text
    return r.json()


def _side(client, guid, side, change=None):
    params = {"side": side} | ({"change": change} if change is not None else {})
    r = client.get(f"{API}/review/diagrams/{guid}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _rect(view, element):
    return next(o["rect"] for o in view["objects"] if o["element"] == element)


def _serials(client):
    return [c["serial"] for c in client.get(f"{API}/changes").json()]


def test_no_session_is_an_empty_review(client):
    assert _review(client) == {
        "groups": [],
        "issues": [],
        "warnings": [],
        "outside_focus": [],
        "pending": 0,
        "session_id": None,
    }
    before, after = _side(client, D_SEQUENCES, "before"), _side(client, D_SEQUENCES, "after")
    assert before == after
    assert before["marks"] == {"added": [], "changed": [], "removed": []}


def test_groups_by_item_in_order_of_first_change(client):
    _open(client)
    _op(client, "update_element", el=STORE, name="Shop")
    _op(client, "update_element", el=FLEX_NAME, notes="flexible")
    _op(client, "add_attribute", el=STORE, name="opened", type="int")
    review = _review(client)
    assert review["pending"] == 3 and review["session_id"]
    groups = review["groups"]
    assert [(g["guid"], g["name"], g["kind"], g["change"]) for g in groups] == [
        (STORE, "Shop", "element", "modified"),
        (FLEX_NAME, "FlexibleName", "element", "modified"),
    ]
    assert groups[0]["icon"] != "package"
    store = groups[0]["changes"]
    assert [(c["index"], c["op"], c["actor"]) for c in store] == [
        (0, "update_element", "ui"),
        (2, "add_attribute", "ui"),
    ]
    assert [c["serial"] for c in store] == [_serials(client)[0], _serials(client)[2]]
    assert store[0]["summary"].startswith("update_element Shop") and store[1]["at"]


def test_new_element_group(client):
    _open(client)
    guid = _op(client, "create_and_place", diagram=D_IDENTIFIER, package=DATA, name="Fresh", rect=[10, 10, 110, 80])[
        "guid"
    ]
    (group,) = _review(client)["groups"]
    assert (group["guid"], group["name"], group["change"]) == (guid, "Fresh", "new")
    assert group["changes"][0]["diagrams"] == [D_IDENTIFIER]


def test_element_deleted_later_keeps_its_group_named_from_the_original(client):
    _open(client)
    _op(client, "update_element", el=FLEX_VALUES, name="Renamed")
    _op(client, "delete_element", el=FLEX_VALUES)
    (group,) = _review(client)["groups"]
    assert (group["guid"], group["name"], group["kind"], group["change"]) == (
        FLEX_VALUES,
        "FlexibleNameValues",
        "element",
        "deleted",
    )
    assert [c["op"] for c in group["changes"]] == ["update_element", "delete_element"]
    assert all(D_FLEXIBLE in c["diagrams"] for c in group["changes"])
    before, after = _side(client, D_FLEXIBLE, "before"), _side(client, D_FLEXIBLE, "after")
    assert FLEX_VALUES in [o["element"] for o in before["view"]["objects"]]
    assert FLEX_VALUES not in [o["element"] for o in after["view"]["objects"]]
    assert FLEX_LINK in [line["connector"] for line in before["view"]["lines"]]
    assert after["marks"]["removed"] == [FLEX_VALUES, FLEX_LINK]
    assert before["marks"] == after["marks"]


def test_affected_diagrams(client):
    _open(client)
    _op(client, "update_element", el=FLEX_NAME, notes="n")  # an element shown
    _op(client, "update_connector", conn=FLEX_LINK, name="values")  # a connector between shown elements
    _op(client, "set_bounds", diagram=D_SEQUENCES, element=STORE, rect=[30, 197, 255, 364])  # diagram rows
    _op(client, "update_diagram", diagram=D_IDENTIFIER, notes="d")  # the diagram row itself
    changes = {c["index"]: c for g in _review(client)["groups"] for c in g["changes"]}
    assert D_FLEXIBLE in changes[0]["diagrams"] and D_SEQUENCES not in changes[0]["diagrams"]
    assert changes[1]["diagrams"] == [D_FLEXIBLE]
    assert changes[2]["diagrams"] == [D_SEQUENCES]
    assert changes[3]["diagrams"] == [D_IDENTIFIER]


def test_before_and_after_differ_for_a_moved_shape(client):
    _open(client)
    before = _side(client, D_SEQUENCES, "before")
    left, top, right, bottom = _rect(before["view"], STORE)
    _op(client, "set_bounds", diagram=D_SEQUENCES, element=STORE, rect=[left + 40, top, right + 40, bottom])
    before, after = _side(client, D_SEQUENCES, "before"), _side(client, D_SEQUENCES, "after")
    assert _rect(before["view"], STORE) == [left, top, right, bottom]
    assert _rect(after["view"], STORE) == [left + 40, top, right + 40, bottom]
    assert after["marks"] == {"added": [], "changed": [STORE], "removed": []}


def test_marks_per_change(client):
    _open(client)
    view = _side(client, D_IDENTIFIER, "before")["view"]
    left, top, right, bottom = _rect(view, IDENTIFIER)
    _op(client, "set_bounds", diagram=D_IDENTIFIER, element=IDENTIFIER, rect=[left, top + 20, right, bottom + 20])
    _op(client, "update_element", el=NAME, notes="renamed notes")
    fresh = _op(client, "create_and_place", diagram=D_IDENTIFIER, package=DATA, name="Fresh", rect=[10, 10, 110, 80])
    moved, noted, created = _serials(client)
    marks = _side(client, D_IDENTIFIER, "after")["marks"]
    assert sorted(marks["changed"]) == sorted([IDENTIFIER, NAME])
    assert marks["added"] == [fresh["guid"]] and marks["removed"] == []
    assert _side(client, D_IDENTIFIER, "after", moved)["marks"] == {"added": [], "changed": [IDENTIFIER], "removed": []}
    assert _side(client, D_IDENTIFIER, "before", noted)["marks"] == {"added": [], "changed": [NAME], "removed": []}
    assert _side(client, D_IDENTIFIER, "after", created)["marks"] == {
        "added": [fresh["guid"]],
        "changed": [],
        "removed": [],
    }
    r = client.get(f"{API}/review/diagrams/{D_IDENTIFIER}", params={"side": "after", "change": 999})
    assert r.status_code == 404


def test_new_diagram_has_no_before(client):
    _open(client)
    guid = _op(client, "create_diagram", owner=DATA, name="fresh")["guid"]
    assert _side(client, guid, "before")["view"] is None
    assert _side(client, guid, "after")["view"]["guid"] == guid
    (group,) = _review(client)["groups"]
    assert group["kind"] == "diagram" and group["icon"] == "diagram" and group["changes"][0]["diagrams"] == [guid]
    assert client.get(f"{API}/review/diagrams/{{00000000-0000-0000-0000-000000000000}}?side=after").status_code == 404


def test_bad_side_is_rejected(client):
    assert client.get(f"{API}/review/diagrams/{D_SEQUENCES}", params={"side": "middle"}).status_code == 422


def test_issues_and_warnings_from_preview(app, client):
    _open(client, focus=(DATA,), policy="advisory")
    _op(client, "update_element", el="Model::core::common::types::Name", notes="outside")
    review = _review(client)
    preview = app.state.models.get("nafv4").session.preview(render=False)
    assert review["warnings"] == [str(w) for w in preview.warnings] and review["warnings"]
    assert review["outside_focus"] == preview.outside_focus and review["outside_focus"]
    assert [i["message"] for i in review["issues"]] == [i.message for i in preview.new_issues]


def test_built_once_per_version(app, client, monkeypatch):
    _open(client)
    _op(client, "update_element", el=STORE, notes="x")
    first = _review(client)
    session = app.state.models.get("nafv4").session
    monkeypatch.setattr(session, "preview", lambda *a, **k: pytest.fail("rebuilt for the same version"))
    assert _review(client) == first
    monkeypatch.undo()
    assert "review" in index_for(session).derived
    _op(client, "update_element", el=FLEX_NAME, notes="y")
    assert _review(client)["pending"] == 2


def test_300_changes_load_fast(app, client):
    _open(client)
    workspace = app.state.models.get("nafv4")
    session = workspace.session
    targets = [STORE, FLEX_NAME, FLEX_VALUES, IDENTIFIER, NAME]
    for n in range(300):
        session.run("update_element", actor="ui", el=targets[n % len(targets)], notes=f"note {n}")
    workspace.save()
    start = time.perf_counter()
    review = _review(client)
    elapsed = time.perf_counter() - start
    assert review["pending"] == 300 and len(review["groups"]) == len(targets)
    assert sum(len(g["changes"]) for g in review["groups"]) == 300
    assert elapsed < 1.0, elapsed
