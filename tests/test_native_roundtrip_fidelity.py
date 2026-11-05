"""Extraction must resolve package members and type identity without numeric ID guesses."""

import shutil
import sqlite3
from contextlib import closing

import pytest

from eaidl.native_diagram_extractor import NativeDiagramExtractor, _nearest_type_guid


@pytest.mark.parametrize("contents_visible", [True, False])
def test_package_members_come_from_represented_package(test_db_path, tmp_path, contents_visible):
    model = tmp_path / "package.qea"
    shutil.copyfile(test_db_path, model)
    with closing(sqlite3.connect(model)) as db:
        object_id = db.execute(
            "SELECT o.Object_ID FROM t_object o JOIN t_diagramobjects d ON d.Object_ID=o.Object_ID "
            "WHERE d.Diagram_ID=3 AND o.Object_Type='Class' LIMIT 1"
        ).fetchone()[0]
        db.execute("UPDATE t_object SET Object_Type='Package', PDATA1='999999' WHERE Object_ID=?", (object_id,))
        db.execute(
            "UPDATE t_diagramobjects SET ObjectStyle=? WHERE Object_ID=? AND Diagram_ID=3",
            ("DUID=ABCD1234;" + ("PkgContents=0;" if not contents_visible else ""), object_id),
        )
        for offset, (name, kind) in enumerate((("Zulu", "Class"), ("alpha", "Class"), ("Hidden note", "Note"))):
            db.execute(
                "INSERT INTO t_object (Object_ID, Name, Object_Type, Package_ID, ea_guid) VALUES (?,?,?,?,?)",
                (999900 + offset, name, kind, 999999, f"{{00000000-0000-0000-0000-00000000000{offset}}}"),
            )
        db.commit()
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{model}")
    try:
        node = next(node for node in extractor.extract_by_id(3).nodes if node.object_id == object_id)
        assert node.package_contents == ([("alpha", "Class"), ("Zulu", "Class")] if contents_visible else [])
    finally:
        extractor.close()


def test_nearest_type_resolution_uses_namespace_and_preserves_ambiguity():
    # The owner is in AEP-105::catl; one candidate is in AEP-105::base,
    # another in AEP-109. Numeric ordering of those classes is irrelevant.
    parents = {1: 0, 105: 1, 109: 1, 10: 105, 20: 105, 30: 109}
    candidates = [(30, "{OTHER-AEP}"), (20, "{BASE}")]
    assert _nearest_type_guid(candidates, 10, parents) == "{BASE}"
    assert _nearest_type_guid(list(reversed(candidates)), 10, parents) == "{BASE}"
    assert _nearest_type_guid(candidates + [(20, "{SECOND-BASE}")], 10, parents) is None


@pytest.mark.parametrize("mode", ["namespace", "association", "reverse-association", "classifier", "ambiguous"])
def test_attribute_type_fallback_prefers_model_relationships(test_db_path, tmp_path, mode):
    model = tmp_path / "types.qea"
    shutil.copyfile(test_db_path, model)
    local_guid = "{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}"
    remote_guid = "{BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}"
    with closing(sqlite3.connect(model)) as db:
        object_id, package = db.execute(
            "SELECT o.Object_ID,o.Package_ID FROM t_object o JOIN t_diagramobjects d ON d.Object_ID=o.Object_ID "
            "WHERE d.Diagram_ID=3 AND o.Object_Type='Class' LIMIT 1"
        ).fetchone()
        for member_id, guid, member_package in (
            (999900, local_guid, package),
            (999901, remote_guid, package if mode == "ambiguous" else 999999),
        ):
            db.execute(
                "INSERT INTO t_object (Object_ID,Name,Object_Type,Package_ID,ea_guid) VALUES (?,?,'Class',?,?)",
                (member_id, "RoundtripType", member_package, guid),
            )
        db.execute(
            "INSERT INTO t_attribute (ID,Object_ID,Name,Type,Classifier,ea_guid) VALUES (999900,?,'field','RoundtripType',?,?)",
            (object_id, 999900 if mode == "classifier" else 0, "{CCCCCCCC-CCCC-CCCC-CCCC-CCCCCCCCCCCC}"),
        )
        if mode in ("association", "reverse-association", "classifier"):
            source, target, source_role, dest_role = (
                (999901, object_id, "field", "") if mode == "reverse-association" else (object_id, 999901, "", "field")
            )
            db.execute(
                "INSERT INTO t_connector (Connector_ID,Connector_Type,Start_Object_ID,End_Object_ID,SourceRole,DestRole,ea_guid) "
                "VALUES (999900,'Association',?,?,?,?,?)",
                (source, target, source_role, dest_role, "{DDDDDDDD-DDDD-DDDD-DDDD-DDDDDDDDDDDD}"),
            )
        db.commit()
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{model}")
    try:
        node = next(node for node in extractor.extract_by_id(3).nodes if node.object_id == object_id)
        field = next(attribute for attribute in node.attributes if attribute.name == "field")
        expected = remote_guid if mode in ("association", "reverse-association") else local_guid
        assert field.type_guid == (None if mode == "ambiguous" else expected)
    finally:
        extractor.close()
