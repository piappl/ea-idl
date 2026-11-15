import warnings
from pathlib import Path

import pytest

from eacore.backends.sql import load_file
from eacore.records import Ref, TextRefs, key_str
from eacore.xmi.codec import decode_attr
from eacore.xmi.document import UnsupportedXmiError, open_xmi
from eacore.xmi.forms import FORMS
from eacore.xmi.reader import EDITABLE, PLANNED, READ_COLUMNS, Location, read_records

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
    "t_package": (
        "attr_ea_guid",
        "attr_name",
        "attr_parent_id",
        "attr_notes",
        "attr_version",
        "attr_createddate",
        "attr_modifieddate",
        "attr_iscontrolled",
        "attr_protected",
        "attr_usedtd",
        "attr_logxml",
    ),
    "t_object": (
        "attr_ea_guid",
        "attr_name",
        "attr_object_type",
        "attr_package_id",
        "attr_parentid",
        "attr_stereotype",
        "attr_note",
        "attr_genlinks",
        "attr_author",
        "attr_version",
        "attr_phase",
        "attr_complexity",
        "attr_status",
        "attr_createddate",
        "attr_modifieddate",
        "attr_gentype",
        "attr_scope",
        "attr_isspec",
        "attr_ntype",
        "attr_tagged",
        "attr_tpos",
        "attr_backcolor",
        "attr_bordercolor",
        "attr_borderwidth",
        "attr_borderstyle",
        "attr_fontcolor",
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
        "attr_scope",
        "attr_containment",
        "attr_styleex",
        "attr_allowduplicates",
        "attr_const",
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
        "attr_sourcechangeable",
        "attr_destchangeable",
        "attr_sourceisnavigable",
        "attr_destisnavigable",
        "attr_sourcestyle",
        "attr_deststyle",
        "attr_sourcets",
        "attr_destts",
        "attr_headstyle",
        "attr_linestyle",
        "attr_linecolor",
        "attr_seqno",
        "attr_routestyle",
    ),
    "t_objectproperties": ("attr_ea_guid", "attr_object_id", "attr_property"),
    "t_connectortag": ("attr_ea_guid", "attr_elementid", "attr_property"),
}


#: read only where the XMI has them; test_reads_exactly_the_listed_columns says which rows must
_NOT_ALWAYS_EXPORTED = {
    "t_object": {"attr_abstract", "attr_isroot", "attr_isleaf", "attr_isactive", "attr_pdata1"},
    "t_package": {"attr_lastloaddate", "attr_packageflags"},
    # absent for an attribute with no UML type
    "t_attribute": {"attr_classifier"},
    "t_connector": {
        "attr_isroot",
        "attr_isleaf",
        "attr_virtualinheritance",
        "attr_btm_mid_label",
        "attr_top_end_label",
        # sequence messages only (whole-model fixture)
        "attr_name",
        "attr_pdata1",
        "attr_pdata2",
        "attr_pdata3",
        "attr_pdata4",
        "attr_pdata5",
        "attr_stateflags",
        "attr_styleex",
        "attr_ptstartx",
        "attr_ptstarty",
        "attr_ptendx",
        "attr_ptendy",
    },
    # a tag without a value attribute has neither; "#NOTES#…" carries the Notes
    "t_objectproperties": {"attr_value", "attr_notes"},
    "t_connectortag": {"attr_value", "attr_notes"},
}
#: EA baseline loss, pinned in test_parity: EA writes model/@tpos="0" and changeability="changeable"
#: where the .qea holds NULL; the classifier differs in 4 rows (test_attribute_classifier_is_ref)
#: and the target role's display label (labels/@rt), which the .qea holds in one row only
_NOT_QEA_VALUE = {"attr_tpos", "attr_const", "attr_classifier", "attr_top_end_label"}


@pytest.mark.parametrize("table", sorted(COLUMNS))
def test_reads_exactly_the_listed_columns(read, table):
    rs, _ = read
    optional = _NOT_ALWAYS_EXPORTED.get(table, set())
    for record in rs.records(table):
        columns = set(record.values)
        assert set(COLUMNS[table]) <= columns <= set(COLUMNS[table]) | optional, (table, record.key)
        if table == "t_object" and record.values["attr_object_type"] == "Class":
            # EA exports isAbstract, isRoot, isLeaf and isActive for classes
            assert {"attr_abstract", "attr_isroot", "attr_isleaf", "attr_isactive"} <= columns, record.key
        if table == "t_object" and record.values["attr_object_type"] in ("Package", "Part"):
            # links the package's t_package row; a typed Part's classifier GUID
            assert "attr_pdata1" in columns, record.key


@pytest.mark.parametrize("table", sorted(COLUMNS))
def test_columns_match_qea(read, qea, table):
    rs, _ = read
    for record in rs.records(table):
        other = qea.get(table, record.key)
        for column in (set(COLUMNS[table]) | _NOT_ALWAYS_EXPORTED.get(table, set())) - _NOT_QEA_VALUE:
            if column not in record.values and column in _NOT_ALWAYS_EXPORTED.get(table, set()):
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


@pytest.mark.parametrize("name", ["nafv4-core.xmi", "nafv4-probe-core.xmi", "nafv4-model.xmi"])
def test_every_editable_value_is_located(name):
    doc = open_xmi(DATA / name)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rs, source = read_records(doc)
    for table, columns in EDITABLE.items():
        for record in rs.records(table):
            # the structural planner writes these with their copies: not located
            for column in columns - PLANNED.get(table, frozenset()):
                locations = source.get((table, record.key, column))
                if (table, record.key, column) in source.refused:
                    assert not locations
                    continue
                assert locations, (table, record.key, column)
                for loc in locations:
                    assert isinstance(loc, Location)
                    tag = doc.tags[loc.tag_index]
                    if loc.present:
                        span = tag.attrs[loc.attr]
                        text = decode_attr(doc.text[span.start : span.end])
                        form, value = FORMS[loc.form], record.values.get(column)
                        read = form.read(text)
                        # a derived copy (a bound of a multiplicity, an idref) holds the value, others equal it
                        holds = form.matches(read, value) if form.matches else read == value
                        assert holds, (table, record.key, column, loc.attr, read)
                    else:
                        assert loc.attr not in tag.attrs
                        assert FORMS[loc.form].read(None) in (None, "")
                        assert record.values.get(column) in (None, "")


@pytest.mark.parametrize(
    "name", ["nafv4-core.xmi", "nafv4-probe-core.xmi", "nafv4-model.xmi", "nafv4-probe4-before.xmi"]
)
def test_read_columns_lists_every_column_read(name):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rs, _ = read_records(open_xmi(DATA / name))
    for table in rs.tables():
        for record in rs.records(table):
            assert set(record.values) <= READ_COLUMNS[table], (table, set(record.values) - READ_COLUMNS[table])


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


NATIONALITY = "{D8D46E4E-1FE4-46fe-83E9-5A02A6B395D8}"
MESSAGE = "{3522A830-8853-4c52-9908-40871435BB3B}"
MODEL = "{02BAEABD-6A12-4489-BCA3-8D33C05B81DB}"


def test_object_columns_decoded(read, qea):
    """Values as nafv4.qea holds them: EA's text, integer and boolean encodings, not the XMI's."""
    rs, _ = read
    nationality = {
        "attr_author": "mmacias",
        "attr_version": "1.0",
        "attr_phase": "1.0",
        "attr_complexity": "1",
        "attr_status": "Proposed",
        "attr_createddate": "2025-10-09 10:28:08",
        "attr_modifieddate": "2025-10-09 10:30:13",
        "attr_scope": "Public",
        "attr_gentype": "Java",
        "attr_backcolor": -1,
        "attr_bordercolor": -1,
        "attr_borderwidth": 1,
        "attr_borderstyle": 0,
        "attr_fontcolor": -1,
        "attr_isspec": 0,
        "attr_isroot": 0,
        "attr_isleaf": 0,
        "attr_isactive": 0,
        "attr_ntype": 0,
        "attr_tagged": 0,
        "attr_abstract": "0",
    }
    message_object = {
        "attr_createddate": "2024-12-24 14:05:56",
        "attr_modifieddate": "2024-12-24 14:06:03",
        "attr_borderwidth": -1,
        "attr_scope": "Public",
    }
    message_package = {
        "attr_createddate": "2024-12-24 14:05:55",
        "attr_modifieddate": "2024-12-24 14:06:03",
        "attr_version": "1.0",
        "attr_iscontrolled": 0,
        "attr_protected": 0,
        "attr_usedtd": 0,
        "attr_logxml": 0,
    }
    for table, key, expected in (
        ("t_object", NATIONALITY, nationality),
        ("t_object", MESSAGE, message_object),
        ("t_package", MESSAGE, message_package),
    ):
        got = {c: rs.get(table, key).values.get(c) for c in expected}
        assert got == expected
        assert got == {c: qea.get(table, key).values[c] for c in expected}
        assert all(type(got[c]) is type(v) for c, v in expected.items())


def test_package_flags_and_last_load_date(read, qea):
    rs, _ = read
    core = rs.get("t_package", CORE).values
    assert core["attr_packageflags"] == "isModel=1;VICON=3;"
    assert core["attr_lastloaddate"] == "2024-12-14 10:54:55"
    # message's times element has no lastloaddate and its flags no packageFlags: the .qea holds NULL
    message = rs.get("t_package", MESSAGE).values
    assert message.get("attr_lastloaddate") is None
    assert message.get("attr_packageflags") is None


@pytest.fixture(scope="module")
def model_read():
    return read_records(open_xmi(DATA / "nafv4-model.xmi"))


def test_root_package_is_a_package_row_only(model_read, qea):
    """The whole-model export's root (Model) is a t_package row with no t_object row, as in the .qea."""
    rs, _ = model_read
    assert rs.get("t_object", MODEL) is None
    model = rs.get("t_package", MODEL).values
    expected = {
        "attr_name": "Model",  # from the UML packagedElement; EA's extension element has no name
        "attr_parent_id": 0,  # a packagedElement of uml:Model is a root
        "attr_createddate": "2012-04-17 00:00:00",
        "attr_modifieddate": "2012-04-17 00:00:00",
        "attr_tpos": 0,
        "attr_batchsave": 0,
        "attr_batchload": 0,
        "attr_iscontrolled": 0,
        "attr_notes": None,
        "attr_version": None,
    }
    assert {c: model.get(c) for c in expected} == expected
    assert expected == {c: qea.get("t_package", MODEL).values[c] for c in expected}


def test_part_and_note_pdata(model_read, qea):
    rs, _ = model_read
    part = "{E0978C47-CD85-479b-87B5-55693D91EB09}"  # Part other_children: extendedProperties/@propertyType
    note = "{FE0B8C60-0CE2-449d-A789-1ABA2873AAFE}"  # Note on a message: extendedProperties/@relatedlinks
    assert rs.get("t_object", part).values["attr_pdata1"] == "{FE6E7731-F42B-46db-AFFC-CBDD49D38C53}"
    assert rs.get("t_object", note).values["attr_pdata4"] == TextRefs(
        "idref1={0};", (Ref("t_connector", "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"),)
    )
    for key, column in ((part, "attr_pdata1"), (note, "attr_pdata4")):
        assert rs.get("t_object", key).values[column] == qea.get("t_object", key).values[column]


#: attributes whose .qea Classifier the XMI cannot reproduce (EA baseline loss, see test_parity)
#: typed EAJava_int, .qea NULL
INT_NULL_CLASSIFIER = {"{61158AB9-20F8-4dd8-8D72-29CF00373A1A}", "{3B3BA58C-0898-44e2-92DB-5B67FC1A1D8B}"}
#: no UML type, .qea '0'
UNTYPED = {"{BEC409F1-5290-4b09-89AB-6A949DA8E217}", "{873D5B47-B4A5-44af-8B7C-F81A9FDF92FE}"}


def test_attribute_classifier_is_ref(read, qea):
    """UML ``ownedAttribute/type/@xmi:idref``: an element's id is a Ref to it; a primitive
    (``EAJava_int``) is '0', the .qea's text for "no classifier"; no type is '0' too, as the .qea has it."""
    rs, _ = read
    refs = 0
    for record in rs.records("t_attribute"):
        mine, theirs = (
            record.values.get("attr_classifier"),
            qea.get("t_attribute", record.key).values["attr_classifier"],
        )
        if record.key in UNTYPED:
            assert mine == "0" and theirs == "0", record.key
        elif record.key in INT_NULL_CLASSIFIER:
            assert mine == "0" and theirs is None, record.key
        else:
            assert mine == theirs and type(mine) is type(theirs), record.key
            refs += isinstance(mine, Ref)
    assert refs == 8
    measurement = rs.get("t_attribute", "{8C669F9C-503D-4a59-9DED-F0A557601C60}")
    assert measurement.values["attr_classifier"] == Ref("t_object", "{36EEA3C1-759D-4fa0-8719-20CE3C0B2E7B}")
    assert rs.resolve(measurement.values["attr_classifier"]) is not None


def test_attribute_columns_decoded(read, qea):
    """Scope, containment and styleex as written; duplicates and changeability as .qea integers."""
    rs, _ = read
    one_value = rs.get("t_attribute", "{3A427351-42C1-49ec-A0AD-37D66FABDD73}").values
    assert {c: one_value[c] for c in ("attr_scope", "attr_containment", "attr_styleex")} == {
        "attr_scope": "Public",
        "attr_containment": "Not Specified",
        "attr_styleex": "volatile=0;union=0;",
    }
    for record in rs.records("t_attribute"):
        values, theirs = record.values, qea.get("t_attribute", record.key).values
        assert values["attr_allowduplicates"] == 0 and type(values["attr_allowduplicates"]) is int
        # changeability="changeable" is Const 0; the .qea holds 0 or NULL (EA baseline loss)
        assert values["attr_const"] == 0 and type(values["attr_const"]) is int
        assert theirs["attr_const"] in (0, None)
        for column in ("attr_scope", "attr_containment", "attr_styleex", "attr_allowduplicates"):
            assert values[column] == theirs[column], (record.key, column)


#: the first attribute in the core fixture: the first changeability="changeable" and scope="Public"
FIRST_ATTRIBUTE = "{F42167E5-A433-485e-A90E-9E0992BCECFC}"


@pytest.mark.parametrize(
    "old, new, column",
    [
        (b'changeability="changeable"', b'changeability="addOnly"', "attr_const"),
        (b'scope="Public"', b'scope="Internal"', "attr_scope"),
    ],
    ids=["changeability", "scope"],
)
def test_unknown_attribute_value_is_omitted_with_warning(tmp_path, old, new, column):
    """Only evidenced values are mapped; another value leaves the column out of that row and warns,
    and the rest of the model is still read (ruling S2-R5)."""
    data = FIXTURE.read_bytes()
    assert old in data
    (tmp_path / "odd.xmi").write_bytes(data.replace(old, new, 1))
    value = new.split(b'"')[1].decode()
    with pytest.warns(UserWarning) as caught:
        rs, _ = read_records(open_xmi(tmp_path / "odd.xmi"))
    assert len(caught) == 1
    assert FIRST_ATTRIBUTE in str(caught[0].message) and repr(value) in str(caught[0].message)
    assert column not in rs.get("t_attribute", FIRST_ATTRIBUTE).values
    others = [r for r in rs.records("t_attribute") if r.key != FIRST_ATTRIBUTE]
    assert len(others) == 40 and all(column in r.values for r in others)


@pytest.mark.parametrize("fixture", ["nafv4-core.xmi", "nafv4-model.xmi"])
def test_connector_cardinality(qea, fixture):
    """SourceCard/DestCard: no nafv4 connector in the .qea has one, and EA writes no multiplicity for
    any of their ends, so the reader holds none (the probe's owns has both: test_probe_connector_end_columns)."""
    rs, _ = read_records(open_xmi(DATA / fixture))
    assert rs.records("t_connector")
    for record in rs.records("t_connector"):
        theirs = qea.get("t_connector", record.key).values
        for column in ("attr_sourcecard", "attr_destcard"):
            assert record.values.get(column) is None and theirs[column] is None, (record.key, column)


#: sequence message Message1 of package p2 (whole-model fixture)
MESSAGE1 = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"


def test_sequence_message_columns(model_read, qea):
    """A sequence message's name, PDATA1–4, state flags, style, sequence number and end points."""
    rs, _ = model_read
    mine, theirs = rs.get("t_connector", MESSAGE1).values, qea.get("t_connector", MESSAGE1).values
    expected = {
        "attr_name": "Message1",
        "attr_pdata1": "Asynchronous",
        "attr_pdata2": "retval=void;params=;paramsDlg=Parameter1;",
        "attr_pdata3": "Call",
        "attr_pdata4": "1",
        "attr_stateflags": (
            "Activation=0;ExtendActivationUp=0;EndActivation=1;StopActivation=1;EndCoregionHead=0;StartCoregionHead=0;"
        ),
        "attr_styleex": "paramvalues=Argument1;",
        "attr_seqno": 1,
        "attr_routestyle": 1,
        "attr_ptstartx": 141,
        "attr_ptstarty": -174,
        "attr_ptendx": 393,
        "attr_ptendy": -174,
    }
    assert {c: mine[c] for c in expected} == expected
    assert {c: theirs[c] for c in expected} == expected
    # privatedata5 as EA writes it, without the label geometry the .qea holds (EA baseline loss)
    assert mine["attr_pdata5"] == "SX=0;SY=-39;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;"
    assert theirs["attr_pdata5"].startswith("SX=0;SY=-39;EX=0;EY=0;$LLB=;LLT=;LMT=CX=94")
    # the diagram it is on (extendedProperties/@diagram)
    assert (
        mine["attr_diagramid"] == theirs["attr_diagramid"] == Ref("t_diagram", "{EB2441A2-EE65-42fe-A5FD-350317D3216F}")
    )


def test_connector_columns_decoded(read, qea):
    """End modifiers as .qea integers and text; appearance as integers; Btm_Mid_Label from
    extendedProperties/@conditional, with its newline."""
    rs, _ = read
    for record in rs.records("t_connector"):
        values = record.values
        for column in ("attr_sourceisnavigable", "attr_destisnavigable", "attr_seqno", "attr_linecolor"):
            assert type(values[column]) is int, (record.key, column)
        assert values["attr_linecolor"] == -1
        assert values["attr_sourcechangeable"] == values["attr_destchangeable"] == "none"
        assert values["attr_sourcets"] == values["attr_destts"] == "instance"
    implements = rs.get("t_connector", "{F610F724-B54B-493b-B763-ED4BD6079B71}").values
    assert implements["attr_btm_mid_label"] == "«abstraction» \n«Implements»"
    assert (
        implements["attr_btm_mid_label"]
        == qea.get("t_connector", implements["attr_ea_guid"]).values["attr_btm_mid_label"]
    )
    # labels/@mb="«union»" is EA's display label; with no conditional the .qea has no Btm_Mid_Label
    union = rs.get("t_connector", "{37FA5808-2CA4-4cec-8582-FBB736A9F645}").values
    assert "attr_btm_mid_label" not in union
    assert qea.get("t_connector", union["attr_ea_guid"]).values["attr_btm_mid_label"] is None


#: the first connector in the core fixture, whose source end has the first type/@aggregation
FIRST_CONNECTOR = "{2BC6DCF2-52BA-4190-9F23-CAA8DB0CB9C0}"


def test_unknown_aggregation_is_omitted_with_warning(tmp_path):
    """An unknown connector end aggregation leaves that column out and warns (ruling S2-R5)."""
    data = FIXTURE.read_bytes()
    old = b'<type aggregation="none" containment'
    assert data.index(old) > data.index(b'<connector xmi:idref="EAID_2BC6DCF2_52BA_4190_9F23_CAA8DB0CB9C0"')
    (tmp_path / "odd.xmi").write_bytes(data.replace(old, b'<type aggregation="odd" containment', 1))
    with pytest.warns(UserWarning) as caught:
        rs, _ = read_records(open_xmi(tmp_path / "odd.xmi"))
    assert len(caught) == 1
    assert FIRST_CONNECTOR in str(caught[0].message) and repr("odd") in str(caught[0].message)
    values = rs.get("t_connector", FIRST_CONNECTOR).values
    assert "attr_sourceisaggregate" not in values and values["attr_destisaggregate"] == 0
    others = [r for r in rs.records("t_connector") if r.key != FIRST_CONNECTOR]
    assert len(others) == 37 and all(r.values["attr_sourceisaggregate"] == 0 for r in others)


def test_tag_tables_match_qea(read, qea):
    """Core's tags: every element tag (packages' too) and both connector tags, keyed by the tag's GUID."""
    rs, _ = read
    assert len(rs.keys("t_objectproperties")) == 69
    assert rs.keys("t_connectortag") == {
        "{000200D0-E033-1be0-80A2-E1E95215D0EF}",
        "{000200D0-E033-1be0-BE36-8792C87D58E6}",
    }
    for table in ("t_objectproperties", "t_connectortag"):
        for record in rs.records(table):
            other = qea.get(table, record.key).values
            assert record.values == {c: v for c, v in other.items() if c in record.values}, record.key
            assert all(other[c] is None for c in other.keys() - record.values.keys()), record.key
    # a package's tags belong to its t_object row (the element is EAPK_, the tag's modelElement EAID_)
    types = rs.get("t_objectproperties", "{003C79C6-FF0E-c1ff-9179-09A95CF8403B}").values
    assert types["attr_object_id"] == Ref("t_object", "{3200EE85-BD01-48ad-972E-6D498867766A}")
    assert types["attr_notes"] == "Values: Conceptual,Logical,Physical\r\n" and "attr_value" not in types


#: Nationality's max_items tag in the core fixture
MAX_ITEMS = b'name="max_items" value="3"'


@pytest.mark.parametrize(
    "value, expected",
    [
        # EA's encoding of Notes, as for every "Values: …" tag of the fixtures
        (b"#NOTES#a&#xA;b", {"attr_notes": "a\r\nb"}),
        # a value with notes: the text before the marker is the value (not in the fixtures)
        (
            b"false#NOTES#Values: true,false&#xA;Default: false&#xA;",
            {"attr_value": "false", "attr_notes": "Values: true,false\r\nDefault: false\r\n"},
        ),
        # only the first marker separates; the rest is notes text
        (b"#NOTES#x#NOTES#y", {"attr_notes": "x#NOTES#y"}),
        (b"", {"attr_value": ""}),
        (b"&quot;a&amp;b&quot;", {"attr_value": '"a&b"'}),
    ],
)
def test_tag_value_and_notes_decoded(tmp_path, value, expected):
    data = FIXTURE.read_bytes()
    assert data.count(MAX_ITEMS) == 1
    (tmp_path / "tag.xmi").write_bytes(data.replace(MAX_ITEMS, b'name="max_items" value="' + value + b'"'))
    rs, _ = read_records(open_xmi(tmp_path / "tag.xmi"))
    values = rs.get("t_objectproperties", "{44A4032C-9FFB-4f8f-86DF-6FCD7B026C28}").values
    assert values == {
        "attr_ea_guid": "{44A4032C-9FFB-4f8f-86DF-6FCD7B026C28}",
        "attr_object_id": Ref("t_object", NATIONALITY),
        "attr_property": "max_items",
        **expected,
    }


def test_attribute_tag_is_read(tmp_path):
    """No fixture attribute has a tag; one in an attribute's tags element is a t_attributetag row."""
    data = FIXTURE.read_bytes()
    start = data.index(b'<attribute xmi:idref="EAID_F42167E5_A433_485e_A90E_9E0992BCECFC"')
    at = data.index(b"<tags/>", start)
    assert at < data.index(b"</attribute>", start)
    tag = (
        b'<tags><tag xmi:id="EAID_00000000_0000_0000_0000_0000000000A1" name="unit" value="m" '
        b'modelElement="EAID_F42167E5_A433_485e_A90E_9E0992BCECFC"/></tags>'
    )
    (tmp_path / "attr.xmi").write_bytes(data[:at] + tag + data[at + len(b"<tags/>") :])
    rs, _ = read_records(open_xmi(tmp_path / "attr.xmi"))
    assert [r.values for r in rs.records("t_attributetag")] == [
        {
            "attr_ea_guid": "{00000000-0000-0000-0000-0000000000A1}",
            "attr_elementid": Ref("t_attribute", FIRST_ATTRIBUTE),
            "attr_property": "unit",
            "attr_value": "m",
        }
    ]


def _owner_key(data: bytes, offset: int) -> str:
    """GUID of the EA extension element or connector whose start tag precedes ``offset``."""
    tag = max((b'<element xmi:idref="', b'<connector xmi:idref="'), key=lambda t: data.rfind(t, 0, offset))
    start = data.rindex(tag, 0, offset) + len(tag)
    xmi_id = data[start : data.index(b'"', start)].decode()
    return "{" + xmi_id[5:].replace("_", "-") + "}"


@pytest.mark.parametrize(
    "old, new, table, column",
    [
        (b'created="2025-10-12 12:24:46"', b'created="12/10/2025"', "t_object", "attr_createddate"),
        (
            b'genlinks="Parent=string;" scope="public"',
            b'genlinks="Parent=string;" scope="internal"',
            "t_object",
            "attr_scope",
        ),
        (b'isRoot="false" isLeaf', b'isRoot="maybe" isLeaf', "t_object", "attr_isroot"),
        (b'nType="0" genlinks', b'nType="x" genlinks', "t_object", "attr_ntype"),
        (b'appearance="BackColor=-1;', b'appearance="BackColor=red;', "t_object", "attr_backcolor"),
        (b'linecolor="-1"', b'linecolor="blue"', "t_connector", "attr_linecolor"),
        (b'iscontrolled="0" isprotected', b'iscontrolled="no" isprotected', "t_package", "attr_iscontrolled"),
    ],
    ids=["date", "scope", "boolean", "int", "appearance", "connector-int", "package-flag"],
)
def test_unexpected_stage2_value_is_omitted_with_warning(tmp_path, old, new, table, column):
    """S2-R5 for every column stage 2 reads: an unexpected value leaves that column out of that row
    with a warning naming the GUID, column and value; the read succeeds."""
    data = FIXTURE.read_bytes()
    offset = data.index(old)
    key = _owner_key(data, offset)
    (tmp_path / "odd.xmi").write_bytes(data[:offset] + new + data[offset + len(old) :])
    value = new.split(b'"')[-2].decode().split(";")[0].split("=")[-1]
    with pytest.warns(UserWarning) as caught:
        rs, _ = read_records(open_xmi(tmp_path / "odd.xmi"))
    assert len(caught) == 1
    message = str(caught[0].message)
    assert key in message and column in message and value in message
    record = rs.get(table, key)
    assert column not in record.values
    assert rs.get(table, key).values["attr_ea_guid"] == key


@pytest.mark.parametrize(
    "old, new",
    [
        (b'ea_localid="3"', b'ea_localid="three"'),
        (b'position="0"', b'position="first"'),
        (b'<element xmi:idref="EAID_', b'<element xmi:idref="NOTEA_'),
    ],
    ids=["row-id", "stage1-int", "key"],
)
def test_unexpected_structural_value_raises_naming_the_file(tmp_path, old, new):
    """Values stage 1 depends on (row ids, keys, its columns) still raise, as UnsupportedXmiError naming the file."""
    data = FIXTURE.read_bytes()
    assert old in data
    path = tmp_path / "odd.xmi"
    path.write_bytes(data.replace(old, new, 1))
    with pytest.raises(UnsupportedXmiError) as error:
        read_records(open_xmi(path))
    assert str(path) in str(error.value)


# The EA16 probe pair (nafv4-probe-core.xmi exported from nafv4-probe.qea): columns nafv4 has no
# value for. Each value is checked against the .qea exactly, type included.
PROBE = DATA / "nafv4-probe-core.xmi"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
REQ_1 = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"
LIMIT = "{84F30D97-157E-44a5-A3BB-5996D97693A6}"
UNIT_TAG = "{0A651C6E-6257-491e-B421-094D7BDF89D3}"
#: the probe's new attributes: limit (const, alias), aa_second and zz_last_name_first
PROBE_ATTRIBUTES = (LIMIT, "{0B8380EF-9ABB-4ba6-B657-27D39107F602}", "{031D90C7-5FAB-45c1-8CB7-061234790BB3}")


@pytest.fixture(scope="module")
def probe_read():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = read_records(open_xmi(PROBE))
    # every value the probe has is known: 'frozen' too (S2b-R1)
    assert [str(w.message) for w in caught] == []
    return result


@pytest.fixture(scope="module")
def probe_qea():
    return load_file(DATA / "nafv4-probe.qea")


def _exact(rs, qea, table, key, expected):
    got = {c: rs.get(table, key).values.get(c) for c in expected}
    assert got == expected
    assert got == {c: qea.get(table, key).values[c] for c in expected}
    assert all(type(got[c]) is type(v) for c, v in expected.items())


def test_probe_attribute_columns(probe_read, probe_qea):
    """properties/@derived (text, as the .qea), @precision, @length, coords/@scale; style/@value is
    the alias (t_attribute.Style); changeability="frozen" is Const 1 (S2b-R1)."""
    rs, _ = probe_read
    _exact(
        rs,
        probe_qea,
        "t_attribute",
        LIMIT,
        {
            "attr_derived": "0",
            "attr_length": 0,
            "attr_precision": 0,
            "attr_scale": 0,
            "attr_style": "LimitAlias",
            "attr_const": 1,
        },
    )
    for key in PROBE_ATTRIBUTES[1:]:
        _exact(rs, probe_qea, "t_attribute", key, {"attr_derived": "0", "attr_length": 0, "attr_precision": 0})
        # an empty style element: no alias, NULL in the .qea
        assert "attr_style" not in rs.get("t_attribute", key).values
        assert probe_qea.get("t_attribute", key).values["attr_style"] is None


def test_nafv4_attributes_have_no_derived_or_size(read, qea):
    """EA writes derived/precision/length/scale only where the .qea has them: nafv4's are all NULL."""
    rs, _ = read
    columns = ("attr_derived", "attr_length", "attr_precision", "attr_scale", "attr_style")
    for record in rs.records("t_attribute"):
        assert not set(columns) & set(record.values), record.key
        assert all(qea.get("t_attribute", record.key).values[c] is None for c in columns), record.key


def test_probe_attribute_tag_notes(probe_read, probe_qea):
    """An attribute tag's notes are in tag/@notes, not after #NOTES# as for element tags."""
    rs, _ = probe_read
    _exact(rs, probe_qea, "t_attributetag", UNIT_TAG, {"attr_value": "m", "attr_notes": "attribute tag note"})


def test_probe_element_alias_and_requirement_pdata(probe_read, probe_qea):
    """properties/@alias is Alias; a Requirement's status, priority and difficulty are PDATA1-3."""
    rs, _ = probe_read
    _exact(rs, probe_qea, "t_object", ALPHA, {"attr_alias": "AlphaAlias"})
    _exact(
        rs,
        probe_qea,
        "t_object",
        REQ_1,
        {"attr_status": "Proposed", "attr_pdata1": "Proposed", "attr_pdata2": "Medium", "attr_pdata3": "Medium"},
    )
    # a Class's status is not its PDATA1, and it has no priority or difficulty
    alpha = rs.get("t_object", ALPHA).values
    assert alpha["attr_status"] == "Proposed"
    assert not {"attr_pdata1", "attr_pdata2", "attr_pdata3"} & set(alpha)


def _probe_with(tmp_path, old: bytes, new: bytes):
    data = PROBE.read_bytes()
    assert data.count(old) == 1
    (tmp_path / "probe.xmi").write_bytes(data.replace(old, new))
    return read_records(open_xmi(tmp_path / "probe.xmi"))[0]


REQ_1_PROJECT = b'status="Proposed" difficulty="Medium" priority="Medium"/>'


def test_requirement_priority_is_pdata2_and_difficulty_pdata3(tmp_path):
    """The probe's priority and difficulty are equal; told apart, priority is PDATA2 and difficulty PDATA3."""
    rs = _probe_with(tmp_path, REQ_1_PROJECT, b'status="Approved" difficulty="Low" priority="High"/>')
    values = rs.get("t_object", REQ_1).values
    assert (values["attr_pdata1"], values["attr_pdata2"], values["attr_pdata3"]) == ("Approved", "High", "Low")


def test_attribute_tag_notes_newlines(tmp_path):
    rs = _probe_with(tmp_path, b'notes="attribute tag note"', b'notes="a&#xA;b"')
    assert rs.get("t_attributetag", UNIT_TAG).values["attr_notes"] == "a\r\nb"


@pytest.mark.parametrize(
    "old, new, column",
    [
        (
            b'type="int" derived="0" precision="0" collection="false" length="0" static="0" duplicates="0" '
            b'changeability="frozen"',
            b'type="int" derived="0" precision="0" collection="false" length="ten" '
            b'static="0" duplicates="0" changeability="frozen"',
            "attr_length",
        ),
        (b'changeability="frozen"', b'changeability="addOnly"', "attr_const"),
    ],
    ids=["length", "changeability"],
)
def test_unexpected_probe_attribute_value_is_omitted_with_warning(tmp_path, old, new, column):
    with pytest.warns(UserWarning) as caught:
        rs = _probe_with(tmp_path, old, new)
    assert len(caught) == 1 and LIMIT in str(caught[0].message)
    assert column not in rs.get("t_attribute", LIMIT).values


def test_tag_notes_in_both_places_are_not_read(tmp_path):
    """No file has notes both after #NOTES# and in @notes; such a tag keeps its value, notes are left out."""
    with pytest.warns(UserWarning) as caught:
        rs = _probe_with(tmp_path, b'value="m" notes=', b'value="m#NOTES#x" notes=')
    assert len(caught) == 1 and UNIT_TAG in str(caught[0].message)
    values = rs.get("t_attributetag", UNIT_TAG).values
    assert values["attr_value"] == "m" and "attr_notes" not in values


CORE_TIMES = b'modified="2024-12-14 10:54:05" lastloaddate="2024-12-14 10:54:55"/>'


def test_package_last_save_date(tmp_path):
    """times/@lastsavedate is LastSaveDate, as EA writes it after an import (nafv4-core-reimported.xmi)."""
    rs, _ = read_records(open_xmi(DATA / "nafv4-core-reimported.xmi"))
    assert rs.get("t_package", CORE).values["attr_lastsavedate"] == "2026-11-12 16:27:36"
    # absent in the original export: left out, as the .qea's NULL
    data = FIXTURE.read_bytes()
    assert data.count(CORE_TIMES) == 1
    assert "attr_lastsavedate" not in read_records(open_xmi(FIXTURE))[0].get("t_package", CORE).values
    odd = CORE_TIMES.replace(b"/>", b' lastsavedate="12/11/2026"/>')
    (tmp_path / "odd.xmi").write_bytes(data.replace(CORE_TIMES, odd))
    with pytest.warns(UserWarning) as caught:
        rs, _ = read_records(open_xmi(tmp_path / "odd.xmi"))
    assert len(caught) == 1 and CORE in str(caught[0].message) and "attr_lastsavedate" in str(caught[0].message)
    assert "attr_lastsavedate" not in rs.get("t_package", CORE).values


def test_priority_and_difficulty_only_for_a_requirement(tmp_path):
    """A non-Requirement element's project/@priority and @difficulty are not its PDATA2/PDATA3."""
    rs = _probe_with(tmp_path, b'sType="Requirement"', b'sType="Class"')
    values = rs.get("t_object", REQ_1).values
    assert not {"attr_pdata1", "attr_pdata2", "attr_pdata3"} & set(values)


def test_requirement_without_status_has_no_pdata1(tmp_path):
    rs = _probe_with(tmp_path, REQ_1_PROJECT, b'difficulty="Medium" priority="Medium"/>')
    values = rs.get("t_object", REQ_1).values
    assert "attr_status" not in values and "attr_pdata1" not in values
    assert values["attr_pdata2"] == "Medium"


#: the probe's association owns, Alpha (source) to Zeta (target)
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"


def test_probe_connector_end_columns(probe_read, probe_qea):
    """type/@multiplicity is the end's Card, copied as written; constraints/@qualifier its Qualifier;
    the end's documentation/@value its RoleNote; the connector's documentation/@value its Notes."""
    rs, _ = probe_read
    _exact(
        rs,
        probe_qea,
        "t_connector",
        OWNS,
        {
            "attr_sourcecard": "0..1",
            "attr_destcard": "1..*",
            "attr_destqualifier": "key",
            "attr_destrolenote": "role note on items",
            "attr_notes": "connector note",
            "attr_sourcerole": "owner",
            "attr_destrole": "items",
        },
    )
    # the source end has none: an empty documentation element and no qualifier, as the .qea's NULL
    values = rs.get("t_connector", OWNS).values
    assert not {"attr_sourcequalifier", "attr_sourcerolenote"} & set(values)
    assert probe_qea.get("t_connector", OWNS).values["attr_sourcequalifier"] is None
    assert probe_qea.get("t_connector", OWNS).values["attr_sourcerolenote"] is None


def test_connector_notes_are_editable(probe_read):
    """Connector notes are written at EXT ``connector/documentation/@value`` only (probe 3)."""
    _, source = probe_read
    assert "attr_notes" in EDITABLE["t_connector"]
    [loc] = source[("t_connector", OWNS, "attr_notes")]
    assert (open_xmi(PROBE).tags[loc.tag_index].name, loc.attr, loc.form) == ("documentation", "value", "note")


@pytest.mark.parametrize("multiplicity", [b"*", b"0..*", b"1", b"2..5", b"n"])
def test_connector_multiplicity_copied_as_written(tmp_path, multiplicity):
    rs = _probe_with(tmp_path, b'multiplicity="1..*"', b'multiplicity="' + multiplicity + b'"')
    assert rs.get("t_connector", OWNS).values["attr_destcard"] == multiplicity.decode()


def test_connector_notes_newlines(tmp_path):
    rs = _probe_with(tmp_path, b'value="connector note"', b'value="a&#xA;b"')
    assert rs.get("t_connector", OWNS).values["attr_notes"] == "a\r\nb"
    rs = _probe_with(tmp_path, b'value="role note on items"', b'value="a&#xA;b"')
    assert rs.get("t_connector", OWNS).values["attr_destrolenote"] == "a\r\nb"


#: the probe's operation compute(x: double, label: string): int of Alpha, its constraint and requirement
COMPUTE = "{9CDDE8AC-8F54-4563-920E-DB709038AB1F}"
PARAM_X = "{6639AC97-0E56-48a4-9645-DC41EC104B6C}"
PARAM_LABEL = "{CA168C35-9858-4028-910E-0A1E40F1107B}"
POSITIVE = (Ref("t_object", ALPHA), "Invariant", "positive")
R1 = (Ref("t_object", ALPHA), "R1 internal", "Functional")


def test_probe_operation_columns(probe_read, probe_qea):
    """The extension's operation element: @scope, properties/@position, documentation/@value and its
    type element's flags, in .qea form (text '0' where the .qea has text, integers where it has integers)."""
    rs, _ = probe_read
    _exact(
        rs,
        probe_qea,
        "t_operation",
        COMPUTE,
        {
            "attr_ea_guid": COMPUTE,
            "attr_object_id": Ref("t_object", ALPHA),
            "attr_name": "compute",
            "attr_scope": "Public",
            "attr_type": "int",
            "attr_returnarray": "0",
            "attr_isstatic": "0",
            "attr_concurrency": "Sequential",
            "attr_notes": "operation note",
            "attr_abstract": "0",
            "attr_synchronized": "0",
            "attr_pos": 0,
            "attr_const": 0,
            "attr_pure": 0,
            "attr_isquery": 0,
        },
    )
    assert rs.get("t_operation", COMPUTE).rid == probe_qea.get("t_operation", COMPUTE).rid == 1
    # a primitive return type (EAJava_int): no classifier, as the .qea's NULL
    assert "attr_classifier" not in rs.get("t_operation", COMPUTE).values
    assert probe_qea.get("t_operation", COMPUTE).values["attr_classifier"] is None


def test_probe_operation_parameters(probe_read, probe_qea):
    """Name, direction (Kind) and type (Classifier '0' for a primitive) are in the UML ownedParameter;
    Type, Pos and Const in the extension. The return pseudo-parameter (EAID_RETURNID_…) is no row."""
    rs, _ = probe_read
    for key, name, type_ in ((PARAM_X, "x", "double"), (PARAM_LABEL, "label", "string")):
        _exact(
            rs,
            probe_qea,
            "t_operationparams",
            key,
            {
                "attr_ea_guid": key,
                "attr_operationid": Ref("t_operation", COMPUTE),
                "attr_name": name,
                "attr_type": type_,
                "attr_pos": 0,
                "attr_const": 0,
                "attr_kind": "in",
                "attr_classifier": "0",
            },
        )
    assert rs.keys("t_operationparams") == {PARAM_X, PARAM_LABEL}


def test_probe_constraint(probe_read, probe_qea):
    rs, _ = probe_read
    _exact(
        rs,
        probe_qea,
        "t_objectconstraint",
        POSITIVE,
        {
            "attr_object_id": Ref("t_object", ALPHA),
            "attr_constraint": "positive",
            "attr_constrainttype": "Invariant",
            "attr_weight": 0.0,
            "attr_notes": "limit > 0",
            "attr_status": "Proposed",
        },
    )


def test_probe_requirement(probe_read, probe_qea):
    rs, _ = probe_read
    _exact(
        rs,
        probe_qea,
        "t_objectrequires",
        R1,
        {
            "attr_object_id": Ref("t_object", ALPHA),
            "attr_requirement": "R1 internal",
            "attr_reqtype": "Functional",
            "attr_status": "Proposed",
            "attr_notes": "internal requirement",
            "attr_difficulty": "Medium",
            "attr_priority": "Medium",
            "attr_lastupdate": "2026-11-13 17:32:31",
        },
    )


def test_operation_constraint_requirement_notes_are_not_editable(probe_read):
    """Their notes are read as notes but are not in the SourceMap or EDITABLE (stage 3)."""
    _, source = probe_read
    tables = {"t_operation", "t_operationparams", "t_objectconstraint", "t_objectrequires"}
    assert not tables & set(EDITABLE)
    assert not [key for key in source if key[0] in tables]


@pytest.mark.parametrize(
    "old, new, table, key",
    [
        (b'value="operation note"', b'value="a&#xA;b"', "t_operation", COMPUTE),
        (b'description="limit &gt; 0"', b'description="a&#xA;b"', "t_objectconstraint", POSITIVE),
        (b'description="internal requirement"', b'description="a&#xA;b"', "t_objectrequires", R1),
    ],
    ids=["operation", "constraint", "requirement"],
)
def test_operation_constraint_requirement_notes_newlines(tmp_path, old, new, table, key):
    rs = _probe_with(tmp_path, old, new)
    assert rs.get(table, key).values["attr_notes"] == "a\r\nb"


ZETA = "EAID_2DD717E3_F3B0_46dd_BED5_79FA3C8F30D2"


def test_class_typed_parameter_and_return_are_classifier_refs(tmp_path):
    """A parameter or return type naming an element is a Ref to it, as an attribute's classifier is."""
    data = PROBE.read_bytes()
    edits = {
        b'name="x" direction="in" isStream="false" isException="false" isOrdered="false" isUnique="true" '
        b'type="EAJava_double"': b'name="x" direction="in" isStream="false" isException="false" '
        b'isOrdered="false" isUnique="true" type="' + ZETA.encode() + b'"',
        b'direction="return" type="EAJava_int"': b'direction="return" type="' + ZETA.encode() + b'"',
    }
    for old, new in edits.items():
        assert data.count(old) == 1
        data = data.replace(old, new)
    (tmp_path / "probe.xmi").write_bytes(data)
    rs = read_records(open_xmi(tmp_path / "probe.xmi"))[0]
    zeta = Ref("t_object", "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}")
    assert rs.get("t_operationparams", PARAM_X).values["attr_classifier"] == zeta
    assert rs.get("t_operationparams", PARAM_LABEL).values["attr_classifier"] == "0"
    assert rs.get("t_operation", COMPUTE).values["attr_classifier"] == zeta


@pytest.mark.parametrize(
    "old, new, table, key, column",
    [
        (b'weight="0.00"', b'weight="heavy"', "t_objectconstraint", POSITIVE, "attr_weight"),
        (b'lastupdate="2026-11-13 17:32:31"', b'lastupdate="13/11/2026"', "t_objectrequires", R1, "attr_lastupdate"),
        (b'name="compute" scope="Public"', b'name="compute" scope="Everywhere"', "t_operation", COMPUTE, "attr_scope"),
        (b'<properties position="0"/>', b'<properties position="first"/>', "t_operation", COMPUTE, "attr_pos"),
        (b'isQuery="false"', b'isQuery="maybe"', "t_operation", COMPUTE, "attr_isquery"),
        (
            b'type="double" const="false"',
            b'type="double" const="maybe"',
            "t_operationparams",
            PARAM_X,
            "attr_const",
        ),
        (
            b'name="x" direction="in"',
            b'name="x" direction="sideways"',
            "t_operationparams",
            PARAM_X,
            "attr_kind",
        ),
    ],
    ids=["weight", "lastupdate", "scope", "pos", "isquery", "param-const", "kind"],
)
def test_unexpected_operation_constraint_requirement_value_is_omitted_with_warning(
    tmp_path, old, new, table, key, column
):
    with pytest.warns(UserWarning) as caught:
        rs = _probe_with(tmp_path, old, new)
    assert len(caught) == 1 and column in str(caught[0].message)
    assert column not in rs.get(table, key).values


R1_ELEMENT = (
    b'<requirement name="R1 internal" description="internal requirement" reqtype="Functional" status="Proposed" '
    b'difficulty="Medium" priority="Medium" lastupdate="2026-11-13 17:32:31"/>'
)


def test_duplicate_requirement_is_left_out_with_warning(tmp_path):
    """EA has no unique index on t_objectrequires but its surrogate ReqID, so an element can hold two
    requirements of one name and type. The later one is left out with a warning naming the file, the
    element and the key (ruling S2b-R2); the rest of the file is still read."""
    duplicate = R1_ELEMENT.replace(b"internal requirement", b"the duplicate")
    with pytest.warns(UserWarning) as caught:
        rs = _probe_with(tmp_path, R1_ELEMENT, R1_ELEMENT + duplicate)
    [message] = [str(w.message) for w in caught]
    assert str(tmp_path / "probe.xmi") in message
    assert ALPHA in message and key_str(R1) in message
    assert rs.get("t_objectrequires", R1).values["attr_notes"] == "internal requirement"
    assert rs.keys("t_objectrequires") == {R1}
    assert rs.get("t_operation", COMPUTE) is not None


def test_constraint_and_requirement_warnings_name_the_key(tmp_path):
    """A constraint's or requirement's key is shown as key_str writes it, not as a tuple's repr."""
    for old, new, key in (
        (b'weight="0.00"', b'weight="heavy"', POSITIVE),
        (b'lastupdate="2026-11-13 17:32:31"', b'lastupdate="13/11/2026"', R1),
    ):
        with pytest.warns(UserWarning) as caught:
            _probe_with(tmp_path, old, new)
        [message] = [str(w.message) for w in caught]
        assert key_str(key) in message and "Ref(" not in message


PARAM_X_ELEMENT = b'<parameter xmi:idref="EAID_6639AC97_0E56_48a4_9645_DC41EC104B6C" visibility="public">'


def test_parameter_without_idref_raises_naming_the_file(tmp_path):
    with pytest.raises(UnsupportedXmiError, match=str(tmp_path / "probe.xmi")):
        _probe_with(tmp_path, PARAM_X_ELEMENT, b'<parameter visibility="public">')


def test_parameter_without_uml_counterpart_warns(tmp_path):
    """A parameter whose UML ownedParameter is missing has no name, kind or classifier: a warning names it."""
    old = b'ownedParameter xmi:id="EAID_6639AC97_0E56_48a4_9645_DC41EC104B6C"'
    with pytest.warns(UserWarning) as caught:
        rs = _probe_with(tmp_path, old, b'ownedParameter xmi:id="EAID_00000000_0E56_48a4_9645_DC41EC104B6C"')
    [message] = [str(w.message) for w in caught]
    assert PARAM_X in message and str(tmp_path / "probe.xmi") in message
    values = rs.get("t_operationparams", PARAM_X).values
    assert not {"attr_name", "attr_kind", "attr_classifier"} & set(values)
    assert values["attr_type"] == "double"


# A note written as an empty attribute: EA's exporter omits the attribute for an empty note (the
# probe's source end has <documentation/>, NULL in its .qea), and EA stores an element note written as
# documentation="" as empty (XMI.md, the stage 1 acceptance). The same is assumed here, unverified for
# these notes: an empty attribute reads as '', an absent one as None (the column is left out).
@pytest.mark.parametrize(
    "old, empty, absent, table, key, column",
    [
        (
            b'<documentation value="connector note"/>',
            b'<documentation value=""/>',
            b"<documentation/>",
            "t_connector",
            OWNS,
            "attr_notes",
        ),
        (
            b'<documentation value="role note on items"/>',
            b'<documentation value=""/>',
            b"<documentation/>",
            "t_connector",
            OWNS,
            "attr_destrolenote",
        ),
        (
            b'<documentation value="operation note"/>',
            b'<documentation value=""/>',
            b"<documentation/>",
            "t_operation",
            COMPUTE,
            "attr_notes",
        ),
        (
            b' description="limit &gt; 0"',
            b' description=""',
            b"",
            "t_objectconstraint",
            POSITIVE,
            "attr_notes",
        ),
        (
            b' description="internal requirement"',
            b' description=""',
            b"",
            "t_objectrequires",
            R1,
            "attr_notes",
        ),
    ],
    ids=["connector", "role-note", "operation", "constraint", "requirement"],
)
def test_empty_and_absent_notes(tmp_path, old, empty, absent, table, key, column):
    assert _probe_with(tmp_path, old, empty).get(table, key).values[column] == ""
    assert column not in _probe_with(tmp_path, old, absent).get(table, key).values
