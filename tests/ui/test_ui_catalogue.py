"""The catalogue route (stereotypes, primitives, type options) and the edit-support members of Details."""

import pytest

from eaedit import Session
from eaedit.resolve import guid_of
from eaedit.ui.read import details

API = "/api/models/nafv4"
STORE = "Model::core::data::Store"
IDENTIFIER = "Model::core::common::types::Identifier"


def _guid(model_copy, name, kinds=("element",)):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find(name, kinds=kinds)))
    finally:
        s.backend.close()


def test_catalogue(client, model_copy):
    r = client.get(f"{API}/catalogue")
    assert r.status_code == 200, r.text
    cat = r.json()
    by_fq = {s["fqname"]: s for s in cat["stereotypes"]}
    struct = by_fq["IDL::idlStruct"]
    assert struct["name"] == "idlStruct"
    assert "Class" in struct["applies_to"]
    assert struct["tags"], "the model's catalogue defines tags for idlStruct"
    assert set(struct["tags"][0]) == {"name", "type", "enum", "default"}
    # a stereotype the model uses without a profile is listed once, under its named profile
    assert "(unknown)::idlStruct" not in by_fq
    assert "long" in cat["primitives"]
    types = {(t["name"], t["guid"]) for t in cat["types"]}
    assert ("Identifier", _guid(model_copy, IDENTIFIER)) in types
    assert ("long", None) in types
    ident = next(t for t in cat["types"] if t["name"] == "Identifier")
    assert ident["qualified_name"] == IDENTIFIER


def test_catalogue_unknown_model(client):
    assert client.get("/api/models/nope/catalogue").status_code == 404


@pytest.fixture
def s(model_copy):
    return Session.open(model_copy, focus=[], policy="off")


def _g(s, name, kinds=("package", "element")):
    return guid_of(s.working.resolve(s.find(name, kinds=kinds)))


def test_details_refs_for_an_attribute_and_its_connector(s):
    store = details(s, _g(s, STORE))
    assert store.refs["package"] == _g(s, "Model::core::data")
    attr = details(s, store.attributes[0].guid)
    assert attr.link == "linked"
    assert attr.refs["owner"] == store.guid
    assert attr.refs["package"] == store.refs["package"]
    conn = details(s, attr.refs["association"])
    assert conn.kind == "connector"
    assert conn.refs["source"] == store.guid
    assert conn.refs["target"] == attr.refs["type"]
    assert conn.refs["attribute"] == attr.guid


def test_details_feature_ends_of_a_connector(s):
    """An Association end linked to an attribute (EA's "Link to Element Feature") names it per end."""
    message = details(s, _g(s, "Model::core::message::Message"))
    header = next(a for a in message.attributes if details(s, a.guid).refs.get("association"))
    conn = details(s, details(s, header.guid).refs["association"])
    target = details(s, conn.refs["target"])
    assert target.qualified_name == "Model::core::message::MessageHeader" and target.attributes
    assert "source_feature" not in conn.refs and "target_feature" not in conn.refs
    feature = target.attributes[0]
    s.link_feature_end(connector=conn.guid, end="source", attribute=header.guid)
    s.link_feature_end(connector=conn.guid, end="target", attribute=feature.guid)
    conn = details(s, conn.guid)
    assert conn.refs["source_feature"] == header.guid
    assert conn.fields["source_feature"] == header.name
    assert conn.refs["target_feature"] == feature.guid
    assert conn.fields["target_feature"] == feature.name
    s.link_feature_end(connector=conn.guid, end="source", attribute=None)
    conn = details(s, conn.guid)
    assert "source_feature" not in conn.refs and conn.refs["target_feature"] == feature.guid


def test_details_used_by_and_related(s):
    ident = details(s, _g(s, IDENTIFIER))
    assert ident.used_by, "Identifier is the type of some attribute"
    assert all(u.guid and u.name for u in ident.used_by)
    store = details(s, _g(s, STORE))
    assert store.related and all(r.connectors >= 1 for r in store.related)
    assert store.guid not in {r.guid for r in store.related}


def test_package_refs_parent(s):
    data = details(s, _g(s, "Model::core::data", kinds=("package",)))
    assert data.refs["package"] == _g(s, "Model::core", kinds=("package",))


def test_type_link_ref(s):
    store = details(s, _g(s, STORE))
    attr = details(s, store.attributes[0].guid)
    # nafv4 types attributes by name only (Classifier 0): resolved, but not linked by classifier
    assert attr.refs["type"] and "classifier" not in attr.refs
    s.run("update_attribute", attr=attr.guid, type=attr.refs["type"])
    after = details(s, attr.guid)
    assert after.refs["classifier"] == attr.refs["type"]
    assert after.type == attr.type


def test_kind_options_follow_the_idl_layer(s):
    store = details(s, _g(s, STORE))
    assert store.idl_kind == "IDL::idlStruct"
    assert [o.label for o in store.kind_options] == [
        "struct  «idlStruct»",
        "union  «idlUnion»",
        "enum  «idlEnum»",
        "typedef  «idlTypedef»",
        "map  «idlMap»",
    ]
    by_label = {o.label.split()[0]: o.stereotype for o in store.kind_options}
    assert by_label["struct"] == store.idl_kind  # the current kind is offered under the name to replace
    assert by_label["union"] == "IDL::idlUnion"
    assert by_label["map"] == "idlMap"  # the model knows idlMap only without a profile
    plain = s.run("create_element", package="Model::core::data", name="Plain", type="Class").guid
    assert details(s, plain).kind_options == [] and details(s, plain).idl_kind is None
    with_layer = details(s, plain, idl_layer=True)
    assert with_layer.idl_kind is None and len(with_layer.kind_options) == 5


def test_kind_options_through_the_api(client, model_copy):
    d = client.get(f"{API}/items/{_guid(model_copy, STORE)}").json()
    assert d["kind"] == "element" and d["idl_kind"] == "IDL::idlStruct" and len(d["kind_options"]) == 5


def test_types_name_their_element(client, model_copy):
    """The type list feeds the datalist only: the server links a typed name (no package needed by the client)."""
    cat = client.get(f"{API}/catalogue").json()
    ident = next(t for t in cat["types"] if t["name"] == "Identifier")
    assert set(ident) == {"name", "guid", "qualified_name"}
    assert ident["qualified_name"] == "Model::core::common::types::Identifier"
    assert next(t for t in cat["types"] if t["name"] == "long")["guid"] is None


def test_catalogue_is_cached_per_version(s):
    from eaedit.ui.catalogue import catalogue

    first = catalogue(s)
    assert catalogue(s) is first
    s.run("create_element", package="Model::core::data", name="Fresh", type="Class")
    again = catalogue(s)
    assert again is not first
    assert "Fresh" in {t.name for t in again.types}
