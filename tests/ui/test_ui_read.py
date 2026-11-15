import pytest

from eaedit import Session
from eaedit.resolve import guid_of
from eaedit.ui.read import children, details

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
    names = [details(s, n.guid).qualified_name for n in _all_elements(s) if n.name == "Message"]
    assert len(names) == 2 and len(set(names)) == 2
    assert "Model::core::message::Message" in names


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
    conn = next(c for c in d.connectors if c.target_role == "one")
    assert conn.source == store
    cd = details(s, conn.guid)
    assert cd.kind == "connector" and cd.fields["target_role"] == "one"
