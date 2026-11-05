"""Key identity for GUID-less and duplicate-GUID rows: content-derived, order-free, roundtrip-stable."""

import shutil
import sqlite3
from pathlib import Path

from eacore.backends.sql import load_file
from eacore.verify import roundtrip

DATA = Path(__file__).resolve().parent / "data"
EMPTY = DATA / "empty.qea"

DUP_GUID = "{11111111-2222-3333-4444-555555555555}"


def _copy_source(tmp_path: Path, name: str = "source.qea", drop_guid_unique: bool = False) -> Path:
    source = tmp_path / name
    shutil.copyfile(EMPTY, source)
    if drop_guid_unique:
        with sqlite3.connect(source) as con:
            con.execute("DROP INDEX uq_object_eaguid")
            con.commit()
    return source


def _insert_object(path: Path, object_id: int, guid: str, name: str, note: str = "") -> None:
    with sqlite3.connect(path) as con:
        con.execute(
            "INSERT INTO t_object (Object_ID, EA_Guid, Name, Note) VALUES (?, ?, ?, ?)", (object_id, guid, name, note)
        )
        con.commit()


def _template_without_guid_uniqueness(tmp_path: Path) -> Path:
    """Template copy with t_object's UNIQUE index on ea_guid dropped, so duplicate rows can be written."""
    template = tmp_path / "empty-no-unique.qea"
    shutil.copyfile(EMPTY, template)
    with sqlite3.connect(template) as con:
        con.execute("DROP INDEX IF EXISTS uq_object_eaguid")
        con.commit()
    return template


def _names_by_key(rs) -> dict:
    return {r.key: r.values.get("attr_name") for r in rs.records("t_object")}


def test_roundtrip_identity_guid_less_row(tmp_path):
    source = _copy_source(tmp_path)
    _insert_object(source, 9001, "", "NoGuidElement", note="no guid here")
    _insert_object(source, 9002, "{AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE}", "GuidedElement")

    first = load_file(source)
    missing = [i for i in first.issues if i.kind == "missing_guid" and i.table == "t_object"]
    assert missing, first.issues
    no_guid = [k for k in first.keys("t_object") if isinstance(k, tuple) and k[0] == "#no-guid"]
    assert len(no_guid) == 1

    second = load_file(source)
    assert first.keys("t_object") == second.keys("t_object")
    assert _names_by_key(first) == _names_by_key(second)

    original, rebuilt = roundtrip(source, EMPTY, tmp_path / "rt")
    assert original.same_records(rebuilt)
    assert _names_by_key(original) == _names_by_key(rebuilt)


def test_roundtrip_identity_duplicate_guid_deterministic(tmp_path):
    source = _copy_source(tmp_path, "a.qea", drop_guid_unique=True)
    _insert_object(source, 9101, DUP_GUID, "DupAlpha")
    _insert_object(source, 9102, DUP_GUID, "DupZulu")

    first = load_file(source)
    dups = [i for i in first.issues if i.kind == "duplicate_key" and i.key == DUP_GUID]
    assert dups, first.issues

    second = load_file(source)
    assert first.keys("t_object") == second.keys("t_object")
    assert _names_by_key(first) == _names_by_key(second)

    # The same two rows inserted in the opposite order must pair #dup indices with the same names.
    flipped = _copy_source(tmp_path, "b.qea", drop_guid_unique=True)
    _insert_object(flipped, 9102, DUP_GUID, "DupZulu")
    _insert_object(flipped, 9101, DUP_GUID, "DupAlpha")
    assert _names_by_key(load_file(flipped)) == _names_by_key(first)

    template = _template_without_guid_uniqueness(tmp_path)
    original, rebuilt = roundtrip(source, template, tmp_path / "rt")
    assert original.same_records(rebuilt)
    assert _names_by_key(original) == _names_by_key(rebuilt)


def _insert_diagram(path: Path, diagram_id: int, name: str) -> None:
    with sqlite3.connect(path) as con:
        con.execute("INSERT INTO t_diagram (Diagram_ID, Name) VALUES (?, ?)", (diagram_id, name))
        con.commit()


def test_roundtrip_identity_extraction_failure_recorded_issue(tmp_path, monkeypatch):
    from eaidl.native_diagram_extractor import NativeDiagramExtractor

    clean = _copy_source(tmp_path, "clean.qea")
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{clean}")
    try:
        assert extractor.extract_all() == []
        assert extractor.issues == []
    finally:
        extractor.close()

    source = _copy_source(tmp_path)
    _insert_diagram(source, 9501, "FailingDiagram")

    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{source}")
    try:

        def _boom(row):
            raise RuntimeError("boom")

        monkeypatch.setattr(extractor, "_extract_diagram", _boom)
        assert extractor.extract_all() == []
        assert len(extractor.issues) == 1
        issue = extractor.issues[0]
        assert issue["table"] == "t_diagram"
        assert issue["name"] == "FailingDiagram"
        assert issue["diagram_id"] == 9501
        assert "RuntimeError" in issue["error"] and "boom" in issue["error"]
    finally:
        extractor.close()
