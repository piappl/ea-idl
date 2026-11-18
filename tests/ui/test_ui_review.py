"""The review API: changes grouped by item with the diagrams each affects, before/after diagrams with change marks,
integrity issues and warnings."""

import time

import pytest

from eaedit import Session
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
D_P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"  # a sequence diagram with three messages
MSG_1 = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"
MSG_2 = "{CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39}"
MSG_3 = "{D0DF914E-4850-404c-98F5-D518EDDF0EFF}"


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
        "package": None,
        "failing": None,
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
    """Creates, connects, updates and deletes, run on the session directly (no HTTP round trip per op, nothing
    saved: the review reads the session in memory); only the review request is timed."""
    _open(client)
    session = app.state.models.get("nafv4").session
    for n in range(75):
        made = session.run("create_element", actor="ui", package=DATA, name=f"Made{n}", type="Class").guid
        session.run("connect", actor="ui", source=made, target=STORE, type="Association")
        session.run("update_element", actor="ui", el=STORE if n % 2 else NAME, notes=f"note {n}")
        if n % 3 == 0:
            session.run("delete_element", actor="ui", el=made)  # created and deleted: its group is dropped
        else:
            session.run("update_element", actor="ui", el=made, notes=f"made {n}")
    start = time.perf_counter()
    review = _review(client)
    elapsed = time.perf_counter() - start
    assert review["pending"] == 300
    assert {STORE, NAME} <= {g["guid"] for g in review["groups"]}
    assert not any(g["name"] == "Made0" for g in review["groups"])
    assert elapsed < 1.0, elapsed


def test_before_is_the_session_start_not_the_file_on_disk(client, model_copy):
    _open(client)
    view = _side(client, D_IDENTIFIER, "before")["view"]
    left, top, right, bottom = _rect(view, IDENTIFIER)
    _op(client, "set_bounds", diagram=D_IDENTIFIER, element=IDENTIFIER, rect=[left, top + 20, right, bottom + 20])
    other = Session.open(model_copy, policy="off")
    try:  # someone else commits a change to another element on the same diagram
        other.run("update_element", el=NAME, notes="committed elsewhere")
        other.commit()
    finally:
        other.backend.close()
    before, after = _side(client, D_IDENTIFIER, "before"), _side(client, D_IDENTIFIER, "after")
    assert after["marks"] == {"added": [], "changed": [IDENTIFIER], "removed": []}
    assert next(o for o in before["view"]["objects"] if o["element"] == NAME)["notes"] != "committed elsewhere"


def test_stacking_is_a_change(client):
    _open(client)
    z = next(o["z"] for o in _side(client, D_IDENTIFIER, "before")["view"]["objects"] if o["element"] == IDENTIFIER)
    _op(client, "set_stacking", diagram=D_IDENTIFIER, element=IDENTIFIER, sequence=z + 7)
    assert _side(client, D_IDENTIFIER, "after")["marks"] == {"added": [], "changed": [IDENTIFIER], "removed": []}


def test_message_order_marks_the_messages(client):
    _open(client, focus=(), policy="off")
    _op(client, "set_message_order", diagram=D_P6, connectors=[MSG_3, MSG_2, MSG_1])
    marks = _side(client, D_P6, "after")["marks"]
    assert marks["added"] == [] and marks["removed"] == []
    assert sorted(marks["changed"]) == sorted([MSG_1, MSG_3])
    (change,) = _review(client)["groups"][0]["changes"]
    assert change["diagrams"] == [D_P6]


def test_created_message_is_added_on_its_diagram(client):
    """A message made on p6 is an added item whose change names p6, marked added there; reverting it removes it."""
    asset1, asset2 = "{787820BD-43DC-424c-81C3-BA7A076C417C}", "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}"
    _open(client, focus=(), policy="off")
    made = _op(client, "create_message", diagram=D_P6, source=asset1, target=asset2, kind="reply")["guid"]
    (group,) = _review(client)["groups"]
    (change,) = group["changes"]
    assert change["op"] == "create_message" and change["kind"] == "add" and change["diagrams"] == [D_P6]
    assert group["guid"] == made and group["change"] == "new"
    assert _side(client, D_P6, "after")["marks"] == {"added": [made], "changed": [], "removed": []}
    review = _review(client)
    r = client.post(f"{API}/ops/0/revert", json={"serial": change["serial"], "session_id": review["session_id"]})
    assert r.status_code == 200, r.text
    assert _review(client)["groups"] == []
    assert made not in [m["guid"] for m in client.get(f"{API}/diagrams/{D_P6}").json()["messages"]]


def test_created_then_deleted_message_leaves_nothing_to_review(client):
    """Deleting the message just made takes it back with its renumbering: no change, nothing hidden on p6."""
    asset1, asset2 = "{787820BD-43DC-424c-81C3-BA7A076C417C}", "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}"
    _open(client, focus=(), policy="off")
    made = _op(client, "create_message", diagram=D_P6, source=asset1, target=asset2, order=1)["guid"]
    _op(client, "delete_connector", conn=made)
    review = _review(client)
    assert review["pending"] == 0 and review["groups"] == []
    assert _side(client, D_P6, "after")["marks"] == {"added": [], "changed": [], "removed": []}
    view = client.get(f"{API}/diagrams/{D_P6}").json()
    assert [(m["guid"], m["order"]) for m in view["messages"]] == [(MSG_1, 1), (MSG_2, 2), (MSG_3, 3)]


def test_created_and_deleted_item_has_no_group(client):
    _open(client)
    made = _op(client, "create_element", package=DATA, name="Ephemeral", type="Class")["guid"]
    _op(client, "update_element", el=STORE, notes="kept")
    _op(client, "delete_element", el=made)
    review = _review(client)
    assert review["pending"] == 3
    assert [g["guid"] for g in review["groups"]] == [STORE]


def test_review_after_undo(client):
    _open(client)
    _op(client, "update_element", el=STORE, notes="a")
    _op(client, "update_element", el=FLEX_NAME, notes="b")
    assert len(_review(client)["groups"]) == 2
    assert client.post(f"{API}/ops/undo").status_code == 200
    review = _review(client)
    assert review["pending"] == 1 and [g["guid"] for g in review["groups"]] == [STORE]


def test_review_after_revert(client):
    _open(client)
    _op(client, "update_element", el=STORE, notes="a")
    _op(client, "update_element", el=FLEX_NAME, notes="b")
    first, second = _review(client)["groups"]
    serial = first["changes"][0]["serial"]
    session_id = _review(client)["session_id"]
    r = client.post(f"{API}/ops/0/revert", json={"serial": serial, "session_id": session_id})
    assert r.status_code == 200, r.text
    (group,) = _review(client)["groups"]
    assert group["guid"] == FLEX_NAME and group["changes"][0]["index"] == 0
    assert group["changes"][0]["serial"] == second["changes"][0]["serial"]
    assert _side(client, D_SEQUENCES, "after")["marks"] == {"added": [], "changed": [], "removed": []}


D_P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"  # a Sequence diagram


def test_layout_changes_fold_into_one_group_per_diagram(client):
    """Changes that only move, resize, place, hide or stack shapes go in one "layout" group per diagram (the diagram
    names it), not under each element; a model change stays under its element."""
    _open(client)
    view = client.get(f"{API}/diagrams/{D_IDENTIFIER}").json()
    ident, name = _rect(view, IDENTIFIER), _rect(view, NAME)
    _op(client, "set_bounds", diagram=D_IDENTIFIER, element=IDENTIFIER, rect=[ident[0] + 8, *ident[1:3], ident[3]])
    _op(client, "set_bounds", diagram=D_IDENTIFIER, element=NAME, rect=[name[0] + 8, *name[1:3], name[3]])
    _op(client, "update_element", el=IDENTIFIER, notes="changed")
    _op(client, "set_bounds", diagram=D_FLEXIBLE, element=FLEX_NAME, rect=[8, 8, 98, 78])
    groups = _review(client)["groups"]
    layout = [g for g in groups if g["layout"]]
    assert [(g["guid"], g["kind"], g["icon"], len(g["changes"])) for g in layout] == [
        (D_IDENTIFIER, "diagram", "diagram", 2),
        (D_FLEXIBLE, "diagram", "diagram", 1),
    ]
    model = [g for g in groups if not g["layout"]]
    assert [(g["guid"], [c["op"] for c in g["changes"]]) for g in model] == [(IDENTIFIER, ["update_element"])]
    # each change still names the item it is about, for the diagrams to ring
    assert [c["item"] for c in layout[0]["changes"]] == [IDENTIFIER, NAME]
    assert [c["item"] for c in model[0]["changes"]] == [IDENTIFIER]


def _change(groups, op):
    return next(c for g in groups for c in g["changes"] if c["op"] == op)


def test_each_change_lists_what_it_wrote(client):
    """``effects``: the rows a change wrote, as the review shows them: what (element, tag, placement, ...), how
    (add, delete, change), on which item, and for a change the fields before and after."""
    _open(client)
    _op(
        client,
        "create_and_place",
        diagram=D_IDENTIFIER,
        package=DATA,
        type="Class",
        stereotypes=["NAFv4-Core::DataElement", "IDL::idlStruct"],
        at=[600, 40],
    )
    _op(client, "update_element", el=STORE, name="Shop")
    groups = _review(client)["groups"]
    create = _change(groups, "create_and_place")
    made = {(e["what"], e["action"], e["name"]) for e in create["effects"]}
    element = next(e for e in create["effects"] if e["what"] == "element")
    assert element["action"] == "add" and element["own"] is True
    assert ("tag", "add", "URI") in made and ("tag", "add", "isEncapsulated") in made
    assert not any(what == "tag" and name == "minimum" for what, _, name in made)
    assert ("placement", "add", element["name"]) in made
    assert any(what == "stereotypes" for what, _, _ in made)
    rename = _change(groups, "update_element")
    named = next(e for e in rename["effects"] if e["what"] == "element" and e["item"] == STORE)
    assert named["action"] == "change" and named["own"] is True
    assert {"field": "name", "before": "Store", "after": "Shop"} in named["fields"]
    # a change's effects end where the next change of the same rows starts
    _op(client, "update_element", el=STORE, name="Shop2")
    groups = _review(client)["groups"]
    first, second = [c for g in groups for c in g["changes"] if c["op"] == "update_element"]
    field = lambda c: next(f for e in c["effects"] if e["item"] == STORE for f in e["fields"] if f["field"] == "name")  # noqa: E731
    assert (field(first)["before"], field(first)["after"]) == ("Store", "Shop")
    assert (field(second)["before"], field(second)["after"]) == ("Shop", "Shop2")


def _kinds(client):
    return {c["op"]: c["kind"] for g in _review(client)["groups"] for c in g["changes"]}


def test_each_change_has_a_kind_from_what_it_did_to_its_item(client):
    """``kind``: what the change did to its own item (added, deleted, changed), from the rows it wrote; the client
    infers nothing from the op's name."""
    _open(client)
    _op(client, "create_element", package=DATA, name="Fresh", type="Class")
    _op(client, "delete_element", el=FLEX_VALUES)
    _op(client, "update_element", el=STORE, name="Shop")
    _op(client, "add_attribute", el=NAME, name="extra", type="int")  # its element's row is not written
    assert _kinds(client) == {
        "create_element": "add",
        "delete_element": "delete",
        "update_element": "change",
        "add_attribute": "add",
    }


def test_layout_change_kinds(client):
    _open(client)
    view = client.get(f"{API}/diagrams/{D_IDENTIFIER}").json()
    ident = _rect(view, IDENTIFIER)
    _op(client, "set_bounds", diagram=D_IDENTIFIER, element=IDENTIFIER, rect=[ident[0] + 8, *ident[1:]])
    _op(client, "remove_from_diagram", diagram=D_IDENTIFIER, element=NAME)
    _op(client, "place", diagram=D_FLEXIBLE, element=STORE, at=[600, 40])
    assert _kinds(client) == {"set_bounds": "change", "remove_from_diagram": "delete", "place": "add"}


def test_hiding_a_line_takes_it_off_and_showing_it_puts_it_back(app, client):
    """Hiding a connector's line (its link row's Hidden flag) takes it off the diagram; showing it again puts it back."""
    _open(client)
    _op(client, "hide_connector", diagram=D_FLEXIBLE, connector=FLEX_LINK)
    # another actor's show: the UI's own would take the hide back (neither stays)
    app.state.models.get("nafv4").session.run("show_connector", actor="mcp:x", diagram=D_FLEXIBLE, connector=FLEX_LINK)
    assert _kinds(client) == {"hide_connector": "delete", "show_connector": "add"}


def test_a_tag_or_stereotype_added_to_an_item_changes_it(client):
    """Rows added to an item that already was (a tag, a stereotype) change it; deleting a tag changes it too."""
    _open(client)
    _op(client, "set_tag", target=STORE, name="extra", value="1")
    _op(client, "add_stereotype", target=FLEX_NAME, name="IDL::idlStruct")
    _op(client, "delete_tag", target=STORE, name="extra")
    assert _kinds(client) == {"set_tag": "change", "add_stereotype": "change", "delete_tag": "change"}


def test_a_change_with_no_item_goes_in_the_model_group(app, client, monkeypatch):
    """A change that wrote no item's row and names none (here a stereotype definition) goes in one "Model" group."""
    from eacore.records import Record
    from eaedit.ops import OPERATIONS

    def describe_process(session) -> None:
        row = session.working.get("t_stereotypes", ("process", "activity"))
        session.put(Record(row.table, row.key, {**row.values, "attr_description": "changed"}, row.rid))

    monkeypatch.setitem(OPERATIONS, "describe_process", describe_process)
    _open(client, focus=(), policy="off")
    _op(client, "update_element", el=STORE, notes="kept")
    session = app.state.models.get("nafv4").session
    session.run("describe_process", actor="ui")
    session.run("describe_process", actor="ui")
    groups = _review(client)["groups"]
    assert [(g["guid"], g["kind"], g["name"]) for g in groups] == [(STORE, "element", "Store"), ("", "model", "Model")]
    model = groups[1]
    assert [(c["op"], c["kind"], c["item"]) for c in model["changes"]] == [("describe_process", "model", None)] * 2


def test_before_reads_the_session_start_without_copying_it(app, client):
    """The before side is a read-only session over the session's own ``original`` (never mutated: a commit replaces
    it), not a copy; an edit leaves it as it was."""
    from eaedit.ui.review import before_of

    _open(client)
    first = _side(client, D_IDENTIFIER, "before")["view"]
    session = app.state.models.get("nafv4").session
    before = before_of(session)
    assert before.working is session.original
    left, top, right, bottom = _rect(first, IDENTIFIER)
    _op(client, "set_bounds", diagram=D_IDENTIFIER, element=IDENTIFIER, rect=[left, top + 30, right, bottom + 30])
    _op(client, "update_element", el=NAME, notes="edited")
    assert before_of(session) is before
    assert _side(client, D_IDENTIFIER, "before")["view"] == first
