"""Authoritative L2 role and conveyed-information metadata, without EA caches."""

import shutil
import sqlite3
from pathlib import Path

import pytest

from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_model import NativeDiagram


FIXTURE = Path(__file__).parent / "data" / "nafv4.qea"
PAYLOAD_A = "{11111111-1111-1111-1111-111111111111}"
PAYLOAD_B = "{22222222-2222-2222-2222-222222222222}"
MISSING = "{33333333-3333-3333-3333-333333333333}"
CACHE = "Produce {«InformationElement» Second payload, «InformationElement» Fi"


@pytest.fixture
def db(tmp_path):
    db_path = tmp_path / "metadata.qea"
    shutil.copyfile(FIXTURE, db_path)
    with sqlite3.connect(db_path) as con:
        con.execute(
            "UPDATE t_connector SET Connector_Type='InformationFlow', Name='Produce', "
            "Top_Mid_Label=?, Btm_Mid_Label='«OperationalExchange»' WHERE Connector_ID=14",
            (CACHE,),
        )
        con.executemany(
            "INSERT INTO t_object (Object_ID, Object_Type, Name, ea_guid, Stereotype) VALUES (?, 'Class', ?, ?, ?)",
            [
                (900001, "First payload", PAYLOAD_A, "InformationElement"),
                (900002, "Second payload", PAYLOAD_B, "InformationElement"),
            ],
        )
        con.execute(
            "INSERT INTO t_xref (XrefID, Name, Type, Client, Description) "
            "VALUES ('payload-stereotypes', 'Stereotypes', 'element property', ?, ?)",
            (PAYLOAD_B, "@STEREO;Name=InformationElement;@ENDSTEREO;@STEREO;Name=Secondary;@ENDSTEREO;"),
        )
    return db_path


def _set_mof(db, description, xref_type="connector property"):
    with sqlite3.connect(db) as con:
        guid = con.execute("SELECT ea_guid FROM t_connector WHERE Connector_ID=14").fetchone()[0]
        con.execute(
            "INSERT INTO t_xref (XrefID, Name, Type, Client, Description) VALUES ('payload-mof', 'MOFProps', ?, ?, ?)",
            (xref_type, guid, description),
        )


def _extract(db):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{db}")
    try:
        return extractor.extract_by_id(3)
    finally:
        extractor.close()


def _flow(diagram):
    return next(conn for conn in diagram.connectors if conn.connector_id == 14)


def test_full_payload_names_follow_mof_order_and_preserve_truncated_cache(db):
    _set_mof(db, f"{PAYLOAD_B},{PAYLOAD_A},{PAYLOAD_B}")
    flow = _flow(_extract(db))
    assert [item.ea_guid for item in flow.conveyed_items] == [PAYLOAD_B, PAYLOAD_A, PAYLOAD_B]
    assert [item.name for item in flow.conveyed_items] == ["Second payload", "First payload", "Second payload"]
    assert flow.conveyed_items[0].stereotype == "InformationElement"
    assert flow.conveyed_items[0].stereotypes == ["InformationElement", "Secondary"]
    assert flow.conveyed_items[1].stereotypes == []
    assert flow.top_mid_label == CACHE
    assert flow.bottom_mid_label == "«OperationalExchange»"


def test_missing_reference_remains_in_order_for_cached_label_fallback(db):
    _set_mof(db, f"{PAYLOAD_B},{MISSING},{PAYLOAD_A}")
    flow = _flow(_extract(db))
    assert [item.ea_guid for item in flow.conveyed_items] == [PAYLOAD_B, MISSING, PAYLOAD_A]
    assert [item.name for item in flow.conveyed_items] == ["Second payload", None, "First payload"]
    assert flow.conveyed_items[1].stereotype is None
    assert flow.top_mid_label == CACHE


@pytest.mark.parametrize("description", [None, "", "not a GUID", f"{PAYLOAD_A},broken"])
def test_absent_or_malformed_mof_preserves_cache_without_partial_recovery(db, description):
    if description is not None:
        _set_mof(db, description)
    flow = _flow(_extract(db))
    assert flow.conveyed_items == []
    assert flow.top_mid_label == CACHE


def test_wrong_xref_type_and_non_information_flow_do_not_supply_payloads(db):
    _set_mof(db, PAYLOAD_A, xref_type="element property")
    assert _flow(_extract(db)).conveyed_items == []
    with sqlite3.connect(db) as con:
        con.execute("UPDATE t_xref SET Type='connector property' WHERE XrefID='payload-mof'")
        con.execute("UPDATE t_connector SET Connector_Type='Association' WHERE Connector_ID=14")
    assert _flow(_extract(db)).conveyed_items == []


def test_guid_resolution_is_independent_of_numeric_payload_ids(db):
    _set_mof(db, f"{PAYLOAD_B},{PAYLOAD_A}")
    before = _flow(_extract(db)).conveyed_items
    with sqlite3.connect(db) as con:
        con.execute("UPDATE t_object SET Object_ID=Object_ID+100 WHERE Object_ID IN (900001,900002)")
    assert _flow(_extract(db)).conveyed_items == before


def test_unnamed_payload_is_unresolved_for_display_and_malformed_stereotypes_are_safe(db):
    _set_mof(db, f"{PAYLOAD_B},{PAYLOAD_A}")
    with sqlite3.connect(db) as con:
        con.execute("UPDATE t_object SET Name='' WHERE Object_ID=900001")
        con.execute("UPDATE t_xref SET Description='@STEREO;' WHERE XrefID='payload-stereotypes'")
    flow = _flow(_extract(db))
    assert flow.conveyed_items[1].name is None
    assert flow.conveyed_items[0].stereotypes == []
    assert flow.top_mid_label == CACHE


@pytest.mark.parametrize("classifier,expected", [(35, "Message"), (0, None)])
def test_role_multiplicity_comes_from_multiplicity_independent_of_classifier(db, classifier, expected):
    with sqlite3.connect(db) as con:
        con.execute(
            "UPDATE t_object SET Object_Type='Part', Classifier=?, PDATA1=NULL, "
            "Multiplicity='0..*', Cardinality='7' WHERE Object_ID=36",
            (classifier,),
        )
    node = next(node for node in _extract(db).nodes if node.object_id == 36)
    assert node.classifier_name == expected
    assert node.multiplicity == "0..*"


@pytest.mark.parametrize("multiplicity,expected", [(None, None), ("", None), (" 1..* ", " 1..* ")])
def test_empty_multiplicity_defaults_and_raw_nonempty_value(db, multiplicity, expected):
    with sqlite3.connect(db) as con:
        con.execute("UPDATE t_object SET Multiplicity=?, Cardinality='7' WHERE Object_ID=36", (multiplicity,))
    assert next(node for node in _extract(db).nodes if node.object_id == 36).multiplicity == expected


def test_json_roundtrip_and_older_snapshots_default_new_fields(db):
    _set_mof(db, f"{PAYLOAD_B},{MISSING},{PAYLOAD_A}")
    diagram = _extract(db)
    restored = NativeDiagram.model_validate_json(diagram.model_dump_json())
    assert restored == diagram
    legacy = diagram.model_dump()
    for node in legacy["nodes"]:
        node.pop("multiplicity")
    for connector in legacy["connectors"]:
        connector.pop("conveyed_items")
    restored = NativeDiagram.model_validate(legacy)
    assert all(node.multiplicity is None for node in restored.nodes)
    assert all(connector.conveyed_items == [] for connector in restored.connectors)
