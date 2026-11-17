import shutil
from pathlib import Path

import pytest

from eaedit import Session
from eaedit.resolve import guid_of
from eaedit.ui.read import children, details, diagram

STORE = "Model::core::data::Store"


@pytest.fixture
def s(model_copy):
    return Session.open(model_copy, focus=[], policy="off")


def _g(s, name):
    return guid_of(s.working.resolve(s.find(name)))


def _all_elements(s):
    out, stack = [], [None]
    while stack:
        for n in children(s, stack.pop()):
            if n.kind == "package":
                stack.append(n.guid)
            elif n.kind == "element":
                out.append(n)
    return out


def test_root_is_model(s):
    assert [n.name for n in children(s, None)] == ["Model"]


def test_model_children(s):
    nodes = children(s, _g(s, "Model"))
    assert [n.name for n in nodes] == ["L7", "core", "p2", "p6"]
    assert {n.kind for n in nodes} == {"package"}


def test_package_lists_diagrams_then_elements(s):
    nodes = children(s, _g(s, "Model::core::data"))
    kinds = [n.kind for n in nodes]
    assert "diagram" in kinds and "element" in kinds
    last_diagram = max(i for i, k in enumerate(kinds) if k == "diagram")
    assert last_diagram < min(i for i, k in enumerate(kinds) if k == "element")
    names = [n.name for n in nodes if n.kind == "diagram"]
    assert "identifier" in names and "measurement" in names
    assert names == sorted(names)
    store = next(n for n in nodes if n.name == "Store")
    assert store.stereotype and store.has_children


def test_store_attributes_in_order(s):
    d = details(s, _g(s, STORE))
    first = d.attributes[:4]
    assert [a.name for a in first] == ["one", "sequence_regular", "optional_one", "sequence_upper_bound"]
    assert (first[3].lower, first[3].upper) == ("0", "5")
    assert all(a.link == "linked" for a in first)
    kids = children(s, _g(s, STORE))
    assert [k.name for k in kids if k.kind == "attribute"][:4] == [a.name for a in first]


def test_same_name_by_guid(s):
    guids = [n.guid for n in _all_elements(s) if n.name == "Message"]
    assert len(guids) == 2
    found = [details(s, g) for g in guids]
    assert [d.guid for d in found] == guids
    assert len({d.qualified_name for d in found}) == 2
    assert "Model::core::message::Message" in {d.qualified_name for d in found}


def test_notes_unchanged(s):
    notes = "<b>Zażółć</b>\r\n{\\rtf x}"
    s.run("update_element", el=_g(s, STORE), notes=notes)
    assert details(s, _g(s, STORE)).notes == notes


def test_attribute_details_and_connector_details(s):
    store = _g(s, STORE)
    d = details(s, store)
    attr = details(s, d.attributes[0].guid)
    assert attr.kind == "attribute"
    assert attr.fields["lower"] == "1"
    assert attr.link == "linked"
    conn = next(c for c in d.connectors if c.target_role == "one")
    assert conn.source == store
    cd = details(s, conn.guid)
    assert cd.kind == "connector" and cd.fields["target_role"] == "one"


def test_connector_rows_name_both_ends(s):
    """An element's connector list names the element at each end, so the other class is visible from either side."""
    owner = details(s, _g(s, "Model::core::data::IdentifierOrName"))
    ends = {(c.target_role, c.source_name, c.target_name) for c in owner.connectors if c.type == "Association"}
    assert {("name", "IdentifierOrName", "Name"), ("identifier", "IdentifierOrName", "Identifier")} <= ends
    assert ("identifier", "DataMessage", "IdentifierOrName") in ends
    name = next(c for c in owner.connectors if c.target_role == "name").target
    member = details(s, name)
    back = next(c for c in member.connectors if c.source == owner.guid)
    assert (back.source_name, back.target_name, back.target_role) == ("IdentifierOrName", "Name", "name")


def test_details_list_the_diagrams_showing_an_item(s):
    """An element, its attributes and its connectors list the diagrams that show them, to find them from anywhere."""
    owner = details(s, _g(s, "Model::core::data::IdentifierOrName"))
    names = [d.name for d in owner.diagrams]
    assert "identifier" in names and all(d.icon == "diagram" and d.package for d in owner.diagrams)
    order = [((d.package or "").lower(), (d.name or "").lower()) for d in owner.diagrams]
    assert order == sorted(order)
    assert details(s, owner.attributes[0].guid).diagrams == owner.diagrams
    conn = next(c for c in owner.connectors if c.target_role == "name")
    shown = details(s, conn.guid).diagrams
    assert shown and {d.guid for d in shown} <= {d.guid for d in owner.diagrams}
    # hidden on a diagram: not listed for it
    diagram = shown[0].guid
    s.run("hide_connector", diagram=diagram, connector=conn.guid)
    assert diagram not in {d.guid for d in details(s, conn.guid).diagrams}
    # an element on no diagram lists none
    lone = s.run("create_element", package="Model::core::data", name="Lone", type="Class").guid
    assert details(s, lone).diagrams == []


def test_details_tree_path_matches_the_tree(s):
    """``path``: the tree nodes from a root down to the item's parent, so the tree can expand to show it."""

    def walk(path: list[str]) -> list[str]:
        """Each GUID of the path is a child the tree lists under the one before (the first, a root)."""
        parent = None
        for guid in path:
            assert guid in {n.guid for n in children(s, parent)}, guid
            parent = guid
        return [n.guid for n in children(s, parent)]

    data = guid_of(s.working.resolve(s.find("Model::core::data", kinds=("package",))))
    owner = details(s, _g(s, "Model::core::data::IdentifierOrName"))
    assert owner.path[-1] == data and owner.guid in walk(owner.path)
    attr = details(s, owner.attributes[0].guid)
    assert attr.path == [*owner.path, owner.guid] and attr.guid in walk(attr.path)
    package = details(s, data)
    assert package.path == owner.path[:-1] and data in walk(package.path)
    root = package.path[0]
    assert details(s, root).path == []
    shown = owner.diagrams[0].guid
    assert shown in walk(details(s, shown).path)
    conn = details(s, owner.connectors[0].guid)
    assert conn.path == []


def test_enumeration_shows_literals_only(s):
    en = s.run("create_element", package="Model::core::data", name="ColourEnum", type="Enumeration").guid
    for name in ("RED", "GREEN", "BLUE"):
        s.run("add_attribute", el=en, name=name)
    d = details(s, en)
    assert d.literals == ["RED", "GREEN", "BLUE"]
    assert d.attributes == []
    # the grid edits literals by GUID
    assert [(r.name, r.position) for r in d.literal_rows] == [("RED", 0), ("GREEN", 1), ("BLUE", 2)]
    assert all(details(s, r.guid).kind == "attribute" for r in d.literal_rows)
    s.run("update_attribute", attr=d.literal_rows[0].guid, notes="the red one")
    assert details(s, en).literal_rows[0].notes == "the red one"
    nodes = children(s, en)
    assert [n.name for n in nodes] == ["RED", "GREEN", "BLUE"]
    assert all(n.kind == "attribute" and n.link is None for n in nodes)
    assert details(s, nodes[0].guid).link is None


def test_diagram_details(s):
    d = details(s, _g_diagram(s, "Model::core::data::identifier"))
    assert d.kind == "diagram"
    assert d.name == "identifier"
    assert d.package == "Model::core::data"
    assert d.fields["objects"] == len(diagram(s, d.guid).objects) > 0


def _g_diagram(s, name):
    return guid_of(s.working.resolve(s.find(name, kinds=("diagram",))))


def test_root_details(s):
    d = details(s, _g(s, "Model"))
    assert (d.kind, d.name, d.qualified_name, d.package) == ("package", "Model", "Model", None)


def test_package_with_twin_details(s):
    d = details(s, _g(s, "Model::core::data"))
    assert d.kind == "package"
    assert d.qualified_name == "Model::core::data"
    assert d.package == "Model::core"
    assert "notes" in d.model_dump()


def test_tree_icons(s):
    by_name = {n.name: n for n in _all_elements(s)}
    assert by_name["Store"].icon == "struct"
    assert by_name["IdentifierOrNameTypeEnum"].icon == "enum"
    l7 = children(s, _g(s, "Model::L7"))
    assert next(n for n in l7 if n.name == "Message").icon == "class"
    assert {n.icon for n in children(s, _g(s, "Model"))} == {"package"}
    nodes = children(s, _g(s, "Model::core::data"))
    assert next(n for n in nodes if n.kind == "diagram").icon == "diagram"
    assert details(s, _g(s, STORE)).icon == "struct"
    assert details(s, _g(s, "Model::core")).icon == "package"
    view = diagram(s, next(n.guid for n in nodes if n.kind == "diagram"))
    assert all(o.icon != "other" for o in view.objects if o.element)


PROBE5 = Path(__file__).parent.parent / "data" / "nafv4-probe5-before.qea"
CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"  # probe5's Logical diagram "canvas": Alpha, Zeta, Mid, REQ-1


def test_logical_diagram_with_a_requirement_is_on_the_canvas(tmp_path):
    copy = tmp_path / "probe5.qea"
    shutil.copy(PROBE5, copy)
    s = Session.open(copy, focus=[], policy="off")
    v = diagram(s, CANVAS)
    assert v.type == "Logical" and v.editable is True
    shapes = {o.name: (o.kind, o.shape) for o in v.objects}
    assert shapes["REQ-1"] == ("Requirement", "requirement")
    assert {shapes[n] for n in ("Alpha", "Zeta", "Mid")} == {("Class", "class")}


def test_a_requirement_shows_its_notes_as_the_renderer_does(tmp_path):
    copy = tmp_path / "probe5.qea"
    shutil.copy(PROBE5, copy)
    s = Session.open(copy, focus=[], policy="off")
    # its placement does not show notes: a plain box at its stored size, like the server SVG's
    req = next(o for o in diagram(s, CANVAS).objects if o.name == "REQ-1")
    assert req.compartments == [] and req.parent_name is None
    assert req.drawn_height == req.rect[3] - req.rect[1] == 70
    # "notes on shapes": the renderer's notes compartment, cut to the box's width as the renderer cuts it
    req = next(o for o in diagram(s, CANVAS, notes_on_shapes=True).objects if o.name == "REQ-1")
    assert [(c.kind, [r.text for r in c.rows]) for c in req.compartments] == [("notes", ["external requirement\u2026"])]
    assert req.drawn_height == 70


def test_every_diagram_but_a_sequence_one_is_editable(s):
    by_name = {d.values.get("attr_name"): d for d in s.working.records("t_diagram")}
    for name, d in by_name.items():
        v = diagram(s, guid_of(d))
        assert v.editable is (d.values.get("attr_diagram_type") != "Sequence"), name
    assert diagram(s, guid_of(by_name["p6"])).editable is False
    p2 = diagram(s, guid_of(by_name["p2"]))
    assert {o.kind: o.shape for o in p2.objects} == {"Class": "class", "Part": "box"}
    notes = [o for d in by_name.values() for o in diagram(s, guid_of(d)).objects if o.kind == "Note"]
    assert notes and {o.shape for o in notes} == {"note"}
