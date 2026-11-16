import sqlite3
from datetime import datetime

import pytest

from eacore.backends.sql import load_file
from eacore.catalogue import Catalogue, Constraint, Source, StereotypeDef
from eacore.integrity import check
from eacore.records import Record, Ref
from eaedit import InvalidOperationError, ScopeError, Session
from eaedit.ops.common import stereotype_names

FIXED = datetime(2026, 1, 2, 3, 4, 5)
MESSAGE = "{308FD88F-3514-4a20-942B-5CF2F35B042F}"  # Model::core::message::Message
MESSAGE_HEADER = "{5BE95D32-6D93-4dfb-8010-F68E5891C7D7}"  # Model::core::message, on diagram 'header'
MESSAGE_TYPE = "{D41FAABA-A0FF-4b3b-97B6-A36E88A568FF}"  # Model::core::message, on diagram 'header'
TIME = "{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}"  # Model::core::types, on diagram 'header'
MEASUREMENT = "{360F4F18-9BCE-4efe-A337-2958FE3DCA3C}"  # Model::core::data, not on diagram 'header'
# AbstractMessageHeader -> Time, shown on diagram 'header' only.
HEADER_TIME = "{9D921DEA-2287-4319-9267-EE0C06A9F00C}"
# Message -> MessageHeader, shown on diagram 'header' only.
MESSAGE_HEADER_LINK = "{F6A9885A-C912-4295-A212-4925A0719F24}"
# «Implements» Abstraction with a tag, a stereotype t_xref row and a link on diagram 'L7'.
IMPLEMENTS = "{3E51008F-7711-4058-9F41-407FB91C7EE3}"


def _open(path, **kwargs):
    kwargs.setdefault("policy", "off")
    return Session.open(path, clock=lambda: FIXED, author="tester", **kwargs)


def _issues(rs):
    return {(i.severity, i.rule, i.ref, i.message) for i in check(rs)}


def _errors(rs, baseline):
    return sorted((i for i in _issues(rs) - baseline if i[0] == "error"), key=str)


def _links(rs, connector):
    return [
        link
        for link in rs.records("t_diagramlinks")
        if link.values["attr_connectorid"] == Ref("t_connector", connector)
    ]


def _codes(result, code):
    return [w for w in result.warnings if w.code == code]


def test_connect_association_roundtrip(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    baseline = _issues(load_file(nafv4_path))
    session = _open(path, focus=["Model::core::message"], policy="connected")
    result = session.connect(source=MESSAGE, target=MEASUREMENT, name="measured", target_role="m")
    assert result.warnings == []
    guid = result.guid
    session.commit()

    rs = load_file(path)
    assert _errors(rs, baseline) == []
    values = rs.get("t_connector", guid).values
    assert values["attr_connector_type"] == "Association"
    assert values["attr_start_object_id"] == Ref("t_object", MESSAGE)
    assert values["attr_end_object_id"] == Ref("t_object", MEASUREMENT)
    assert (values["attr_name"], values["attr_destrole"]) == ("measured", "m")
    assert values["attr_direction"] == "Source -> Destination"
    assert values["attr_routestyle"] == 3 and values["attr_pdata5"] == "SX=0;SY=0;EX=0;EY=0;"
    assert values["attr_sourcestyle"].endswith("Navigable=Non-Navigable;")
    assert values["attr_ptstartx"] == 0 and values["attr_start_edge"] == 0


def test_connect_package_policy_cross_scope_raises(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path), focus=["Model::core::message"], policy="package")
    before = len(list(session.working.records("t_connector")))
    with pytest.raises(ScopeError):
        session.connect(source=MESSAGE, target=MEASUREMENT)
    assert len(list(session.working.records("t_connector"))) == before
    # Both ends inside the focus is fine.
    session.connect(source=MESSAGE, target=MESSAGE_TYPE)


def test_connect_with_stereotype_infers_type(nafv4_path, qea_copy, mini_mdg_path):
    session = _open(qea_copy(nafv4_path), catalogues=[mini_mdg_path])
    result = session.connect(source=MESSAGE, target=MEASUREMENT, stereotype="MINI::Link")
    values = session.working.get("t_connector", result.guid).values
    assert (values["attr_connector_type"], values["attr_stereotype"]) == ("Dependency", "Link")
    record = session.working.get("t_connector", result.guid)
    assert stereotype_names(session, record) == [("Link", "MINI::Link")]
    # Dependency is not in nafv4.qea, but EA's connector probe verified its storage.
    assert not {"unverified-kind", "unverified-default"} & {w.code for w in result.warnings}


def test_connect_type_and_direction(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.connect(source=MESSAGE, target=MEASUREMENT, type="Composition", direction="Unspecified").guid
    values = session.working.get("t_connector", guid).values
    assert (values["attr_connector_type"], values["attr_subtype"]) == ("Aggregation", "Strong")
    assert values["attr_direction"] == "Unspecified"
    with pytest.raises(InvalidOperationError, match="not a relationship"):
        session.connect(source=MESSAGE, target=MEASUREMENT, type="Class")
    with pytest.raises(InvalidOperationError, match="unknown field"):
        session.connect(source=MESSAGE, target=MEASUREMENT, colour="red")


def test_connector_end_warning(nafv4_path, qea_copy, mini_mdg_path):
    session = _open(qea_copy(nafv4_path), catalogues=[mini_mdg_path])
    result = session.connect(source=MESSAGE, target=MEASUREMENT, stereotype="MINI::Link")
    warnings = _codes(result, "connector-end")
    # client and source constrain the start, supplier the end; realizingMeassage is ignored.
    assert len(warnings) == 3
    assert {w.rule_source for w in warnings} == {"MINI 1.0 metaconstraint"}
    assert all(w.target == result.guid for w in warnings)

    t1 = session.create_element(package="Model::core", name="T1", stereotype="MINI::Thing").guid
    t2 = session.create_element(package="Model::core", name="T2", stereotype="MINI::Thing").guid
    assert _codes(session.connect(source=t1, target=t2, stereotype="MINI::Link"), "connector-end") == []

    # A Base element satisfies "source" (Thing or Base, any-of) but not "client" (Thing only).
    base = session.create_element(package="Model::core", name="B", stereotype="MINI::Base").guid
    warnings = _codes(session.connect(source=base, target=t2, stereotype="MINI::Link"), "connector-end")
    assert len(warnings) == 1 and "client" in warnings[0].message


def test_connector_end_follows_generalization(nafv4_path, qea_copy, tmp_path, mini_mdg_path):
    # A stereotype specialising the required one satisfies the constraint.
    yaml_path = tmp_path / "x.yaml"
    special = StereotypeDef(name="Special", applies_to=["Class"], generalizes=["MINI::Thing"])
    Catalogue(profile="X", source=Source(kind="yaml"), stereotypes=[special]).save_yaml(yaml_path)
    session = _open(qea_copy(nafv4_path), catalogues=[mini_mdg_path, yaml_path])
    s = session.create_element(package="Model::core", name="S", stereotype="X::Special").guid
    t = session.create_element(package="Model::core", name="T", stereotype="MINI::Thing").guid
    assert _codes(session.connect(source=s, target=t, stereotype="MINI::Link"), "connector-end") == []


def test_reconnect_drops_stale_links(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    baseline = _issues(load_file(nafv4_path))
    session = _open(path)
    assert len(_links(session.working, HEADER_TIME)) == 1
    session.reconnect(conn=HEADER_TIME, target=MEASUREMENT)
    values = session.working.get("t_connector", HEADER_TIME).values
    assert values["attr_end_object_id"] == Ref("t_object", MEASUREMENT)
    assert _links(session.working, HEADER_TIME) == []

    # The new end is on the diagram: the link stays and points at that object's DUID.
    (link,) = _links(session.working, MESSAGE_HEADER_LINK)
    assert "EOID=F76E5818;" in link.values["attr_style"]
    session.reconnect(conn=MESSAGE_HEADER_LINK, target=MESSAGE_TYPE)
    (link,) = _links(session.working, MESSAGE_HEADER_LINK)
    assert "EOID=CCBEFE7C;" in link.values["attr_style"] and "SOID=10AF495B;" in link.values["attr_style"]

    assert [i for i in _errors(session.working, baseline) if i[1] == "link-duid"] == []
    session.commit()
    assert _errors(load_file(path), baseline) == []


def test_reconnect_rechecks_ends(nafv4_path, qea_copy, mini_mdg_path):
    session = _open(qea_copy(nafv4_path), catalogues=[mini_mdg_path])
    t1 = session.create_element(package="Model::core", name="T1", stereotype="MINI::Thing").guid
    t2 = session.create_element(package="Model::core", name="T2", stereotype="MINI::Thing").guid
    conn = session.connect(source=t1, target=t2, stereotype="MINI::Link").guid
    warnings = _codes(session.reconnect(conn=conn, target=MEASUREMENT), "connector-end")
    assert len(warnings) == 1 and "supplier" in warnings[0].message
    with pytest.raises(InvalidOperationError):
        session.reconnect(conn=conn)


def test_update_connector(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    session.update_connector(conn=HEADER_TIME, name="when", source_card="1")
    values = session.working.get("t_connector", HEADER_TIME).values
    assert (values["attr_name"], values["attr_sourcecard"]) == ("when", "1")
    with pytest.raises(InvalidOperationError, match="unknown field"):
        session.update_connector(conn=HEADER_TIME, colour="red")


def test_delete_connector_cascade(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    baseline = _issues(load_file(nafv4_path))
    session = _open(path)
    connector = Ref("t_connector", IMPLEMENTS)
    assert [t for t in session.working.records("t_connectortag") if t.values["attr_elementid"] == connector]
    assert [x for x in session.working.records("t_xref") if x.values["attr_client"] == IMPLEMENTS]
    assert _links(session.working, IMPLEMENTS)

    session.delete_connector(conn=IMPLEMENTS)
    assert session.working.get("t_connector", IMPLEMENTS) is None
    assert not [t for t in session.working.records("t_connectortag") if t.values["attr_elementid"] == connector]
    assert not [x for x in session.working.records("t_xref") if x.values["attr_client"] == IMPLEMENTS]
    assert _links(session.working, IMPLEMENTS) == []
    session.commit()
    assert _errors(load_file(path), baseline) == []


def _yaml(tmp_path, profile, *stereotypes):
    path = tmp_path / f"{profile}.yaml"
    Catalogue(profile=profile, source=Source(kind="yaml"), stereotypes=list(stereotypes)).save_yaml(path)
    return path


def test_connect_package_end(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.connect(source="Model::core::message", target=MESSAGE, type="Dependency").guid
    start = session.working.resolve(session.working.get("t_connector", guid).values["attr_start_object_id"])
    assert start.values["attr_object_type"] == "Package" and start.values["attr_name"] == "message"


def test_connect_stereotype_with_several_relationships_needs_type(nafv4_path, qea_copy, tmp_path):
    both = StereotypeDef(name="Both", applies_to=["Dependency", "Association"])
    session = _open(qea_copy(nafv4_path), catalogues=[_yaml(tmp_path, "P", both)], infer=False)
    with pytest.raises(InvalidOperationError, match="pass type="):
        session.connect(source=MESSAGE, target=MEASUREMENT, stereotype="P::Both")
    guid = session.connect(source=MESSAGE, target=MEASUREMENT, stereotype="P::Both", type="Association").guid
    assert session.working.get("t_connector", guid).values["attr_connector_type"] == "Association"


def test_connect_direction_from_stereotype(nafv4_path, qea_copy, tmp_path):
    flow = StereotypeDef(name="Flow", applies_to=["Dependency"], properties={"direction": "Unspecified"})
    session = _open(qea_copy(nafv4_path), catalogues=[_yaml(tmp_path, "P", flow)], infer=False)
    guid = session.connect(source=MESSAGE, target=MEASUREMENT, stereotype="P::Flow").guid
    assert session.working.get("t_connector", guid).values["attr_direction"] == "Unspecified"
    guid = session.connect(source=MESSAGE, target=MEASUREMENT, stereotype="P::Flow", direction="Bi-Directional").guid
    assert session.working.get("t_connector", guid).values["attr_direction"] == "Bi-Directional"


def test_connect_type_outside_stereotype_warns(nafv4_path, qea_copy, mini_mdg_path):
    session = _open(qea_copy(nafv4_path), catalogues=[mini_mdg_path])
    result = session.connect(source=MESSAGE, target=MEASUREMENT, stereotype="MINI::Link", type="Association")
    assert session.working.get("t_connector", result.guid).values["attr_connector_type"] == "Association"
    assert _codes(result, "wrong-base-type")


def test_connector_end_bare_target_prefers_own_profile(nafv4_path, qea_copy, tmp_path):
    # "Thing" is in profiles P and Q; P::Link's bare target means P::Thing, not an ambiguity.
    p_thing = StereotypeDef(name="Thing", applies_to=["Class"])
    link = StereotypeDef(
        name="Link",
        applies_to=["Dependency"],
        constraints=[Constraint(role="client", target="Thing"), Constraint(role="supplier", target="Thing")],
    )
    paths = [_yaml(tmp_path, "P", p_thing, link), _yaml(tmp_path, "Q", StereotypeDef(name="Thing"))]
    session = _open(qea_copy(nafv4_path), catalogues=paths, infer=False)
    t1 = session.create_element(package="Model::core", name="T1", stereotype="P::Thing").guid
    t2 = session.create_element(package="Model::core", name="T2", stereotype="P::Thing").guid
    assert _codes(session.connect(source=t1, target=t2, stereotype="P::Link"), "connector-end") == []
    q = session.create_element(package="Model::core", name="Q1", stereotype="Q::Thing").guid
    assert len(_codes(session.connect(source=q, target=t2, stereotype="P::Link"), "connector-end")) == 1


def test_reconnect_to_object_without_duid_drops_link(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    with sqlite3.connect(path) as db:
        # MessageTypeEnum's object on diagram 'header' (id 9) without its DUID.
        db.execute("UPDATE t_diagramobjects SET ObjectStyle='NSL=0;' WHERE Diagram_ID=9 AND Object_ID=39")
    session = _open(path)
    result = session.reconnect(conn=MESSAGE_HEADER_LINK, target=MESSAGE_TYPE)
    assert _links(session.working, MESSAGE_HEADER_LINK) == []
    assert _codes(result, "diagram-link-dropped")


def test_delete_connector_removes_guid_owned_rows(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    baseline = _issues(load_file(nafv4_path))
    tagged = "{0B5C1E2A-1111-4222-8333-944455556666}"
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO t_taggedvalue (PropertyID, ElementID, BaseClass, TagValue) VALUES (?, ?, 'ASSOCIATION_SOURCE', 'x')",
            (tagged, IMPLEMENTS),
        )
    session = _open(path)
    assert session.working.get("t_taggedvalue", tagged) is not None
    result = session.delete_connector(conn=IMPLEMENTS)
    assert session.working.get("t_taggedvalue", tagged) is None
    assert not _codes(result, "reference-cleared")
    session.commit()
    assert _errors(load_file(path), baseline) == []


def test_reconnect_warns_when_a_link_is_dropped(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    result = session.reconnect(conn=HEADER_TIME, target=MEASUREMENT)  # Measurement is not on diagram 'header'
    assert _links(session.working, HEADER_TIME) == []
    assert _codes(result, "diagram-link-dropped")


def test_stereotyped_connector_gets_ea_label(nafv4_path, qea_copy):
    # The label EA keeps for a stereotyped connector: nafv4.qea's «Implements» Abstraction, EA 16.1's API.
    session = _open(qea_copy(nafv4_path), infer=False)
    flow = session.connect(MESSAGE, TIME, type="InformationFlow", stereotype="Flowing").guid
    assert session.working.get("t_connector", flow).values["attr_btm_mid_label"] == "«Flowing»"
    abstraction = session.connect(MESSAGE, TIME, type="Abstraction", stereotype="Shows").guid
    label = session.working.get("t_connector", abstraction).values["attr_btm_mid_label"]
    assert label == "«abstraction» \n«Shows»"
    session.remove_stereotype(abstraction, "Shows")
    assert session.working.get("t_connector", abstraction).values["attr_btm_mid_label"] is None
    message = session.connect(MESSAGE, TIME, type="Message", stereotype="Calls").guid
    assert session.working.get("t_connector", message).values["attr_btm_mid_label"] is None


# --- EA ground truth (EA 16.x connector probe, API-made rows between two classes) ---

MESSAGE_UUID = "{114D8348-AB4E-46d0-9C4E-75F731B80914}"  # Message.uuid (mixed case, as in t_attribute.ea_guid)
MESSAGE_NATIONALITY = "{2D501BC6-55E7-4902-8D24-0F94971CFB1B}"  # Message.nationality
MEASUREMENT_PRIMITIVE = "{EA050850-F03B-4aae-8335-9EB95379C49C}"  # Measurement.primitive
TRACE_ROW = "{37084349-D3EC-4d0d-B864-F6CA34975D39}"  # nafv4.qea t_stereotypes 'trace', AppliesTo 'dependency'
S_TO_D = "Source -> Destination"


def _style(navigable):
    return f"Union=0;Derived=0;AllowDuplicates=0;Owned=0;Navigable={navigable};"


def _assert_gui_constants(values):
    # eaedit keeps the GUI-made constant columns the API leaves NULL.
    assert values["attr_virtualinheritance"] == "0"
    assert (values["attr_sourcecontainment"], values["attr_destcontainment"]) == ("Unspecified", "Unspecified")
    assert (values["attr_sourcechangeable"], values["attr_sourcets"]) == ("none", "instance")
    assert values["attr_pdata5"] == "SX=0;SY=0;EX=0;EY=0;" and values["attr_routestyle"] == 3


@pytest.mark.parametrize(
    ("type_", "stored", "direction", "source_nav", "dest_nav", "dest_is_navigable"),
    [
        ("Dependency", "Dependency", S_TO_D, "Non-Navigable", "Navigable", 1),
        ("Realisation", "Realisation", S_TO_D, "Non-Navigable", "Navigable", 1),
        ("Realization", "Realisation", S_TO_D, "Non-Navigable", "Navigable", 1),
        ("Usage", "Usage", S_TO_D, "Non-Navigable", "Navigable", 1),
        ("InformationFlow", "InformationFlow", S_TO_D, "Non-Navigable", "Navigable", 1),
        ("Instantiation", "Instantiation", S_TO_D, "Non-Navigable", "Navigable", 1),
        ("Nesting", "Nesting", S_TO_D, "Navigable", "Unspecified", 1),
        ("Connector", "Connector", "Unspecified", "Unspecified", "Unspecified", 0),
    ],
)
def test_connect_probe_verified_kinds(
    nafv4_path, qea_copy, type_, stored, direction, source_nav, dest_nav, dest_is_navigable
):
    session = _open(qea_copy(nafv4_path))
    result = session.connect(source=MESSAGE, target=MEASUREMENT, type=type_)
    assert result.warnings == []
    values = session.working.get("t_connector", result.guid).values
    assert (values["attr_connector_type"], values["attr_subtype"]) == (stored, None)
    assert values["attr_direction"] == direction
    assert (values["attr_sourcestyle"], values["attr_deststyle"]) == (_style(source_nav), _style(dest_nav))
    assert values["attr_destisnavigable"] == dest_is_navigable
    assert (values["attr_sourceisaggregate"], values["attr_destisaggregate"]) == (0, 0)
    assert values["attr_stereotype"] is None
    _assert_gui_constants(values)


@pytest.mark.parametrize(
    ("type_", "stored"),
    [
        ("ControlFlow", "ControlFlow"),
        ("ObjectFlow", "ObjectFlow"),
        ("Assembly", "Assembly"),
        ("Delegate", "Delegate"),
        ("StateFlow", "StateFlow"),
        ("Transition", "StateFlow"),
    ],
)
def test_connect_probe_kinds_unusual_between_classes(nafv4_path, qea_copy, type_, stored):
    session = _open(qea_copy(nafv4_path))
    result = session.connect(source=MESSAGE, target=MEASUREMENT, type=type_)
    assert [w.code for w in result.warnings] == ["unusual-ends"]
    values = session.working.get("t_connector", result.guid).values
    assert values["attr_connector_type"] == stored
    assert values["attr_direction"] == S_TO_D
    assert (values["attr_sourcestyle"], values["attr_deststyle"]) == (_style("Non-Navigable"), _style("Navigable"))
    _assert_gui_constants(values)
    # Between elements that are not both classes: no warning about the ends.
    action = session.create_element(package="Model::core", name="Act", type="Action").guid
    assert _codes(session.connect(source=action, target=MEASUREMENT, type=type_), "unusual-ends") == []


def test_connect_trace_is_a_stereotyped_abstraction(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    baseline = _issues(load_file(nafv4_path))
    session = _open(path)
    result = session.connect(source=MESSAGE, target=MEASUREMENT, type="Trace")
    assert result.warnings == []
    guid = result.guid
    session.commit()

    rs = load_file(path)
    assert _errors(rs, baseline) == []
    values = rs.get("t_connector", guid).values
    assert values["attr_connector_type"] == "Abstraction"
    assert (values["attr_stereotype"], values["attr_btm_mid_label"]) == ("Trace", "«trace»")
    assert values["attr_direction"] == S_TO_D
    (xref,) = [x.values for x in rs.records("t_xref") if x.values["attr_client"] == guid]
    assert xref["attr_description"] == "@STEREO;Name=Trace;FQName=StandardProfileL2::Trace;@ENDSTEREO;"
    assert (xref["attr_name"], xref["attr_type"], xref["attr_visibility"]) == (
        "Stereotypes",
        "connector property",
        "Public",
    )
    assert (xref["attr_partition"], xref["attr_supplier"]) == ("0", "<none>")
    assert not [r for r in rs.records("t_connector") if r.values["attr_connector_type"] == "Trace"]


@pytest.mark.parametrize("type_", ["Extend", "Include"])
def test_connect_refuses_extend_and_include(nafv4_path, qea_copy, type_):
    from eaedit.defaults import CONNECTOR_NAMES

    assert type_ not in CONNECTOR_NAMES
    session = _open(qea_copy(nafv4_path))
    before = len(list(session.working.records("t_connector")))
    with pytest.raises(
        InvalidOperationError, match="not verified: Extend/Include connect use cases; not supported yet"
    ):
        session.connect(source=MESSAGE, target=MEASUREMENT, type=type_)
    assert len(list(session.working.records("t_connector"))) == before


@pytest.mark.parametrize(("type_", "subtype", "flag"), [("Aggregation", "Weak", 1), ("Composition", "Strong", 2)])
def test_connect_aggregation_marks_the_whole(nafv4_path, qea_copy, type_, subtype, flag):
    session = _open(qea_copy(nafv4_path))
    result = session.connect(source=MESSAGE, target=MEASUREMENT, type=type_)
    codes = [w.code for w in result.warnings]
    assert "unverified-default" in codes and "unverified-kind" not in codes
    values = session.working.get("t_connector", result.guid).values
    assert (values["attr_connector_type"], values["attr_subtype"]) == ("Aggregation", subtype)
    assert (values["attr_sourceisaggregate"], values["attr_destisaggregate"]) == (0, flag)
    assert values["attr_direction"] == S_TO_D
    assert (values["attr_sourcestyle"], values["attr_deststyle"]) == (_style("Navigable"), _style("Unspecified"))


def test_connector_stereotype_reuses_row_of_another_base(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    rows = len(list(session.working.records("t_stereotypes")))
    result = session.connect(source=MESSAGE, target=MEASUREMENT, type="Abstraction", stereotype="trace")
    assert _codes(result, "wrong-base-type")
    (xref,) = [x.values for x in session.working.records("t_xref") if x.values["attr_client"] == result.guid]
    assert xref["attr_description"] == f"@STEREO;Name=trace;GUID={TRACE_ROW};@ENDSTEREO;"
    assert session.working.get("t_connector", result.guid).values["attr_stereotype"] == "trace"
    assert len(list(session.working.records("t_stereotypes"))) == rows


# --- attribute-level ends (t_connector.StyleEx LFSP / LFEP) ---


def _styleex(session, guid):
    return session.working.get("t_connector", guid).values["attr_styleex"]


def test_link_feature_end_writes_lfsp_and_lfep(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    session = _open(path)
    guid = session.connect(source=MESSAGE, target=MEASUREMENT).guid
    session.commit()

    session = _open(path)
    result = session.link_feature_end(connector=guid, end="source", attribute=MESSAGE_UUID)
    assert [w.code for w in result.warnings] == ["unverified-default"]
    assert "feature end side letter" in result.warnings[0].message
    assert _styleex(session, guid) == f"LFSP={MESSAGE_UUID}R;"
    session.link_feature_end(connector=guid, end="target", attribute=MEASUREMENT_PRIMITIVE)
    assert _styleex(session, guid) == f"LFSP={MESSAGE_UUID}R;LFEP={MEASUREMENT_PRIMITIVE}L;"
    # Only the connector row changed; the ends stay the classes.
    changes = session.changes()
    assert not changes.inserts and not changes.deletes
    assert [(u.table, u.key) for u in changes.updates] == [("t_connector", guid)]
    assert set(changes.updates[0].changes) == {"attr_styleex"}
    values = session.working.get("t_connector", guid).values
    assert values["attr_start_object_id"] == Ref("t_object", MESSAGE)
    assert values["attr_end_object_id"] == Ref("t_object", MEASUREMENT)


def test_link_feature_end_replaces_and_removes_keeping_other_keys(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.connect(source=MESSAGE, target=MEASUREMENT).guid
    # Another StyleEx key, as EA keeps on some connectors.
    record = session.working.get("t_connector", guid)
    session.working.remove("t_connector", record.key)
    session.working.add(Record("t_connector", record.key, {**record.values, "attr_styleex": "Mode=3;"}, record.rid))
    session.link_feature_end(connector=guid, end="source", attribute=MESSAGE_UUID)
    session.link_feature_end(connector=guid, end="target", attribute=MEASUREMENT_PRIMITIVE)
    assert _styleex(session, guid) == f"Mode=3;LFSP={MESSAGE_UUID}R;LFEP={MEASUREMENT_PRIMITIVE}L;"
    session.link_feature_end(connector=guid, end="source", attribute=MESSAGE_NATIONALITY)
    assert _styleex(session, guid) == f"Mode=3;LFEP={MEASUREMENT_PRIMITIVE}L;LFSP={MESSAGE_NATIONALITY}R;"
    session.link_feature_end(connector=guid, end="target", attribute=None)
    assert _styleex(session, guid) == f"Mode=3;LFSP={MESSAGE_NATIONALITY}R;"
    session.link_feature_end(connector=guid, end="source", attribute=None)
    assert _styleex(session, guid) == "Mode=3;"


def test_link_feature_end_none_on_bare_connector_leaves_null(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.connect(source=MESSAGE, target=MEASUREMENT, source_attribute=MESSAGE_UUID).guid
    session.link_feature_end(connector=guid, end="source", attribute=None)
    assert _styleex(session, guid) is None


def test_connect_with_attribute_ends(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    result = session.connect(
        source=MESSAGE, target=MEASUREMENT, source_attribute=MESSAGE_UUID, target_attribute=MEASUREMENT_PRIMITIVE
    )
    assert _styleex(session, result.guid) == f"LFSP={MESSAGE_UUID}R;LFEP={MEASUREMENT_PRIMITIVE}L;"
    assert "unverified-default" in [w.code for w in result.warnings]
    only_target = session.connect(source=MESSAGE, target=MEASUREMENT, target_attribute=MEASUREMENT_PRIMITIVE).guid
    assert _styleex(session, only_target) == f"LFEP={MEASUREMENT_PRIMITIVE}L;"
    assert session.connect(source=MESSAGE, target=MEASUREMENT).warnings == []


def test_link_feature_end_refusals(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.connect(source=MESSAGE, target=MEASUREMENT).guid
    with pytest.raises(InvalidOperationError, match="does not belong"):
        session.link_feature_end(connector=guid, end="source", attribute=MEASUREMENT_PRIMITIVE)
    with pytest.raises(InvalidOperationError, match="does not belong"):
        session.link_feature_end(connector=guid, end="target", attribute=MESSAGE_UUID)
    with pytest.raises(InvalidOperationError, match="end"):
        session.link_feature_end(connector=guid, end="middle", attribute=MESSAGE_UUID)
    dependency = session.connect(source=MESSAGE, target=MEASUREMENT, type="Dependency").guid
    with pytest.raises(InvalidOperationError, match="Association"):
        session.link_feature_end(connector=dependency, end="source", attribute=MESSAGE_UUID)
    before = len(list(session.working.records("t_connector")))
    with pytest.raises(InvalidOperationError, match="Association"):
        session.connect(source=MESSAGE, target=MEASUREMENT, type="Dependency", source_attribute=MESSAGE_UUID)
    assert len(list(session.working.records("t_connector"))) == before
    assert _styleex(session, guid) is None


def test_delete_attribute_clears_a_feature_end(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.connect(
        source=MESSAGE, target=MEASUREMENT, source_attribute=MESSAGE_UUID, target_attribute=MEASUREMENT_PRIMITIVE
    ).guid
    session.delete_attribute(attr=MESSAGE_UUID)
    assert _styleex(session, guid) == f"LFEP={MEASUREMENT_PRIMITIVE}L;"
    session.delete_attribute(attr=MEASUREMENT_PRIMITIVE)
    assert _styleex(session, guid) is None


def test_feature_end_renders_at_the_attribute(nafv4_path, qea_copy):
    import xml.etree.ElementTree as ET

    from eaedit.diagrams.render import render_working

    session = _open(qea_copy(nafv4_path))
    a = session.create_element(package="Model::core", name="FeatA").guid
    for name in ("first", "second", "third", "fourth"):
        session.add_attribute(el=a, name=name, type="string")
    third = next(
        r.key
        for r in session.working.records("t_attribute")
        if r.values["attr_name"] == "third" and r.values["attr_object_id"] == Ref("t_object", a)
    )
    b = session.create_element(package="Model::core", name="FeatB").guid
    diagram = session.create_diagram(owner="Model::core", name="feature-ends").guid
    session.place(diagram, a, rect=(50, 50, 250, 250))
    session.place(diagram, b, rect=(500, 50, 650, 250))

    def start_y(conn):
        session.show_connector(diagram, conn)
        svg = render_working(session, [diagram])[diagram].svg
        root = ET.fromstring(svg.encode("utf-8"))
        ns = "{http://www.w3.org/2000/svg}"
        group = next(g for g in root.iter(f"{ns}g") if g.get("data-ea-guid") == conn)
        path = next(group.iter(f"{ns}path"))
        x, y = path.get("d").split()[1].split(",")
        texts = {t.text: float(t.get("y")) for t in root.iter(f"{ns}text") if t.text and t.get("y")}
        return float(x), float(y), texts

    plain = session.connect(source=a, target=b).guid
    x0, y0, _ = start_y(plain)
    session.hide_connector(diagram, plain)
    linked = session.connect(source=a, target=b, source_attribute=third).guid
    x1, y1, texts = start_y(linked)
    row = next(y for text, y in texts.items() if "third" in text)
    second = next(y for text, y in texts.items() if "second" in text)
    fourth = next(y for text, y in texts.items() if "fourth" in text)
    assert y1 != y0
    assert second < y1 < fourth or abs(y1 - row) < abs(row - second)


def test_reconnect_drops_the_moved_ends_feature_link(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.connect(
        source=MESSAGE, target=MEASUREMENT, source_attribute=MESSAGE_UUID, target_attribute=MEASUREMENT_PRIMITIVE
    ).guid
    session.reconnect(conn=guid, target=MEASUREMENT)  # not moved: the link stays
    assert _styleex(session, guid) == f"LFSP={MESSAGE_UUID}R;LFEP={MEASUREMENT_PRIMITIVE}L;"
    session.reconnect(conn=guid, target=TIME)
    assert _styleex(session, guid) == f"LFSP={MESSAGE_UUID}R;"
    session.reconnect(conn=guid, source=MESSAGE_TYPE)
    assert _styleex(session, guid) is None


def test_connector_stereotype_does_not_reuse_an_element_row(nafv4_path, qea_copy):
    path = qea_copy(nafv4_path)
    element_row = "{0C0C0C0C-1111-4222-8333-944455556666}"
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO t_stereotypes (Stereotype, AppliesTo, Description, MFEnabled, ea_guid) "
            "VALUES ('gizmo', 'class', 'gizmo', 0, ?)",
            (element_row,),
        )
    session = _open(path)
    result = session.connect(source=MESSAGE, target=MEASUREMENT, type="Abstraction", stereotype="gizmo")
    (xref,) = [x.values for x in session.working.records("t_xref") if x.values["attr_client"] == result.guid]
    assert element_row not in xref["attr_description"]
    (row,) = [
        r.values
        for r in session.working.records("t_stereotypes")
        if r.values["attr_stereotype"] == "gizmo" and r.values["attr_appliesto"] == "Abstraction"
    ]
    assert xref["attr_description"] == f"@STEREO;Name=gizmo;GUID={row['attr_ea_guid']};@ENDSTEREO;"


def test_trace_is_drawn_as_ea_labels_it(nafv4_path, qea_copy):
    from eaedit.diagrams.render import render_working
    from eaedit.ui import read

    session = _open(qea_copy(nafv4_path))
    diagram = session.create_diagram(owner="Model::core", name="traces").guid
    session.place(diagram, MESSAGE, rect=(50, 50, 250, 150))
    session.place(diagram, MEASUREMENT, rect=(500, 50, 700, 150))
    trace = session.connect(source=MESSAGE, target=MEASUREMENT, type="Trace").guid
    session.show_connector(diagram, trace)
    svg = render_working(session, [diagram])[diagram].svg
    assert "«trace»" in svg and "«Trace»" not in svg
    (line,) = [line for line in read.diagram(session, diagram).lines if line.connector == trace]
    assert line.mid_bottom == "«trace»"
