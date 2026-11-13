from pathlib import Path

import pytest

from eacore.backends.sql import load_file
from eacore.records import Ref
from eacore.xmi.codec import decode_attr, note_from_xmi
from eacore.xmi.document import open_xmi
from eacore.xmi.reader import EDITABLE, Location, read_records

DATA = Path(__file__).parents[2] / "data"
FIXTURE = DATA / "nafv4-core.xmi"
CORE = "{753A4DFC-7876-4b00-BB5A-6274AD3817C3}"
NOTE_COLUMNS = {"t_object": "attr_note", "t_attribute": "attr_notes"}


@pytest.fixture(scope="module")
def doc():
    return open_xmi(FIXTURE)


@pytest.fixture(scope="module")
def read(doc):
    return read_records(doc)


@pytest.fixture(scope="module")
def qea():
    return load_file(DATA / "nafv4.qea")


def _under_core(rs, ref):
    """True if ``ref`` is the package core, or is owned by core or one of its sub-packages."""
    if ref == Ref("t_object", CORE):
        return True  # core's own object row; its owner is core's parent, which the export leaves out
    package = rs.owner_package(ref)
    while isinstance(package, Ref):
        if package.key == CORE:
            return True
        record = rs.resolve(package)
        package = record.values.get("attr_parent_id") if record else None
    return False


def _qea_keys(qea, table):
    return {r.key for r in qea.records(table) if _under_core(qea, Ref(table, r.key))}


def _empty_as_none(value):
    # EA exports an empty note and a NULL note the same way: no attribute (F6). Both read back as None.
    return value or None


def test_guids_match_qea(read, qea):
    rs, _ = read
    assert {r.values["attr_ea_guid"] for r in rs.records("t_object")} == _qea_keys(qea, "t_object")
    assert rs.keys("t_object") == _qea_keys(qea, "t_object")


@pytest.mark.parametrize("table", ["t_package", "t_attribute"])
def test_other_keys_match_qea(read, qea, table):
    rs, _ = read
    assert rs.keys(table) == _qea_keys(qea, table)


def test_connectors_match_qea(read, qea):
    rs, _ = read
    expected = {r.key for r in qea.records("t_connector") if _under_core(qea, Ref("t_connector", r.key))}
    assert {"NoteLink", "Association", "Generalization"} <= {
        qea.get("t_connector", key).values["attr_connector_type"] for key in expected
    }
    assert rs.keys("t_connector") == expected


def test_xrefs_match_qea(read, qea):
    rs, _ = read
    assert {r.values["attr_name"] for r in rs.records("t_xref")} == {"Stereotypes", "CustomProperties"}
    for record in rs.records("t_xref"):
        other = qea.get("t_xref", record.key)
        assert other is not None, record.key
        assert record.values == {c: other.values[c] for c in record.values}, record.key


def test_notes_match_qea(read, qea):
    rs, _ = read
    checked = 0
    for table, column in NOTE_COLUMNS.items():
        for record in rs.records(table):
            other = qea.get(table, record.key)
            assert other is not None, (table, record.key)
            assert _empty_as_none(record.values[column]) == _empty_as_none(other.values[column]), (table, record.key)
            checked += record.values[column] is not None
    assert checked >= 12  # 9 element/Note notes and 3 attribute notes in core


COLUMNS = {
    "t_package": ("attr_ea_guid", "attr_name", "attr_parent_id", "attr_notes"),
    "t_object": (
        "attr_ea_guid",
        "attr_name",
        "attr_object_type",
        "attr_package_id",
        "attr_parentid",
        "attr_stereotype",
        "attr_note",
        "attr_genlinks",
        "attr_abstract",
    ),
    "t_attribute": (
        "attr_ea_guid",
        "attr_name",
        "attr_object_id",
        "attr_stereotype",
        "attr_notes",
        "attr_type",
        "attr_pos",
        "attr_lowerbound",
        "attr_upperbound",
        "attr_iscollection",
        "attr_isordered",
        "attr_isstatic",
        "attr_default",
    ),
    "t_connector": (
        "attr_ea_guid",
        "attr_connector_type",
        "attr_start_object_id",
        "attr_end_object_id",
        "attr_stereotype",
        "attr_direction",
        "attr_subtype",
        "attr_sourceaccess",
        "attr_destaccess",
        "attr_sourcerole",
        "attr_destrole",
        "attr_sourcecontainment",
        "attr_destcontainment",
        "attr_sourceisaggregate",
        "attr_destisaggregate",
        "attr_sourceisordered",
        "attr_destisordered",
    ),
}


#: absent for some rows; test_reads_exactly_the_listed_columns says which
_NOT_ALWAYS_EXPORTED = {"attr_abstract"}


@pytest.mark.parametrize("table", sorted(COLUMNS))
def test_reads_exactly_the_listed_columns(read, table):
    rs, _ = read
    for record in rs.records(table):
        expected = set(COLUMNS[table])
        if table == "t_object" and record.values["attr_object_type"] != "Class":
            # EA exports isAbstract for classes only
            expected -= {"attr_abstract"}
        if table == "t_object" and record.values["attr_object_type"] == "Package":
            expected |= {"attr_pdata1"}  # links the package's t_package row
        assert set(record.values) == expected, (table, record.key)


@pytest.mark.parametrize("table", sorted(COLUMNS))
def test_columns_match_qea(read, qea, table):
    rs, _ = read
    for record in rs.records(table):
        other = qea.get(table, record.key)
        for column in COLUMNS[table]:
            if column not in record.values and column in _NOT_ALWAYS_EXPORTED:
                continue
            assert _empty_as_none(record.values[column]) == _empty_as_none(other.values[column]), (
                table,
                record.key,
                column,
            )


def test_package_object_rows(read, qea):
    rs, _ = read
    packages = [r for r in rs.records("t_object") if r.values["attr_object_type"] == "Package"]
    assert len(packages) == 6
    for record in packages:
        assert record.values["attr_pdata1"] == Ref("t_package", record.key)
        assert record.values["attr_pdata1"] == qea.get("t_object", record.key).values["attr_pdata1"]


def test_core_parent_is_dangling_ref(read):
    rs, _ = read
    parent = rs.get("t_package", CORE).values["attr_parent_id"]
    assert parent == Ref("t_package", "{02BAEABD-6A12-4489-BCA3-8D33C05B81DB}")
    assert rs.resolve(parent) is None


def test_every_editable_value_is_located(doc, read):
    rs, source = read
    for table, columns in EDITABLE.items():
        for record in rs.records(table):
            for column in columns:
                locations = source.get((table, record.key, column))
                assert locations, (table, record.key, column)
                for loc in locations:
                    assert isinstance(loc, Location)
                    tag = doc.tags[loc.tag_index]
                    if loc.present:
                        span = tag.attrs[loc.attr]
                        assert note_from_xmi(decode_attr(doc.text[span.start : span.end])) == record.values[column]
                    else:
                        assert loc.attr not in tag.attrs
                        assert record.values[column] is None


def test_note_element_has_both_copies(doc, read):
    rs, source = read
    key = "{24476653-7768-4516-84F2-19A83747D070}"  # formatted Note in package message
    locations = source[("t_object", key, "attr_note")]
    assert [(doc.tags[loc.tag_index].name, loc.attr) for loc in locations] == [
        ("properties", "documentation"),
        ("ownedComment", "body"),
    ]
    assert "\r\n" in rs.get("t_object", key).values["attr_note"]


def test_empty_note_location_is_properties_tag(doc, read):
    _, source = read
    key = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"  # class Identifier, no note
    [loc] = source[("t_object", key, "attr_note")]
    assert (doc.tags[loc.tag_index].name, loc.attr, loc.present) == ("properties", "documentation", False)


def test_package_note_location_mirrors_t_object(read):
    rs, source = read
    packages = [r.key for r in rs.records("t_package")]
    assert packages
    for key in packages:
        assert source[("t_package", key, "attr_notes")] == source[("t_object", key, "attr_note")]


@pytest.mark.parametrize("table", ["t_package", "t_object", "t_attribute", "t_connector"])
def test_rid_is_source_row_id(read, qea, table):
    """``ea_localid`` is the exporting repository's row id; packages' t_object rows have none in the file."""
    rs, _ = read
    with_rid = [r for r in rs.records(table) if r.rid is not None]
    assert with_rid
    for record in with_rid:
        assert record.rid == qea.get(table, record.key).rid, (table, record.key)
    if table == "t_object":
        assert all(r.rid is None for r in rs.records(table) if r.values["attr_object_type"] == "Package")
    else:
        assert len(with_rid) == len(list(rs.records(table)))
