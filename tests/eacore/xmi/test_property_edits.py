"""Names, aliases, tags, dates and connector notes, patched as EA16 writes them (probe 3).

Each test applies one of the probe's edits to EA's "before" export and compares the output with
EA's own "after" export: every attribute the patch changed must read as in EA's file, and every
attribute EA rewrote for that edit must have been changed. Attributes are matched by the nearest
``xmi:id``/``xmi:idref``/``base_*`` owner, the element path below it and the attribute name, since
offsets differ between the files.
"""

import shutil
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet, Insert, Update
from eacore.records import Record
from eacore.xmi.codec import decode_attr
from eacore.xmi.document import open_xmi
from eacore.xmi.reader import ea_guid

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe-core.xmi"
AFTER = DATA / "nafv4-probe3-after.xmi"

STORE = "EAID_5C0D4783_4C92_4259_913B_A97DD9F3C93C"
ALPHA = "EAID_E56D4E40_2434_4220_9F64_EB3D947560B1"
PROBE = "EAPK_6C2D8279_3CBE_4ff4_9E5E_211D1FE8EF25"
OWNS = "EAID_E3F34CDC_6714_48d4_A59B_6458D41189BC"
LAST = "EAID_031D90C7_5FAB_45c1_8CB7_061234790BB3"  # attribute zz_last_name_first of Alpha
WITH_NOTES = "EAID_CF8DDAB7_EFE1_4610_A438_24A82ADCB528"
APLAIN = "EAID_0627F263_A2A1_4072_9D6C_A347DF902C37"
EMPTY_VALUE = "EAID_4CE8A0E5_B9EE_4cc2_8B32_211FADB266B5"
MULTI_LINE = "EAID_4109E854_F0F3_4b04_90F7_A02D14E2CF8C"
UNIT = "EAID_0A651C6E_6257_491e_B421_094D7BDF89D3"  # attribute tag
MINIMUM = "EAID_F8910226_9E4D_45cb_94B7_98B4BB8E0670"  # tag of TemperatureMeasurement
STAMP = "2026-11-14 13:47:21"


def _attributes(path):
    """{(owner id, element path, n, attribute): decoded value} for every attribute of the file."""
    doc = open_xmi(path)
    parents = {id(child): parent for parent in doc.elements for child in parent}
    index = {id(element): i for i, element in enumerate(doc.elements)}
    out = {}
    seen: dict[tuple, int] = {}
    for element, tag in zip(doc.elements, doc.tags, strict=True):
        values = {name: decode_attr(doc.text[span.start : span.end]) for name, span in tag.attrs.items()}
        names, node = [], element
        while True:
            node_tag = doc.tags[index[id(node)]]
            ids = {n: v for n, v in node_tag.attrs.items() if n in ("xmi:id", "xmi:idref") or n.startswith("base_")}
            if ids or id(node) not in parents:
                span = next(iter(ids.values()), None)
                owner = None if span is None else doc.text[span.start : span.end]
                break
            names.append(node_tag.name)
            node = parents[id(node)]
        where = (owner, node_tag.name, tuple(reversed(names)))
        n = seen[where] = seen.get(where, -1) + 1
        for name, value in values.items():
            out[(*where, n, name)] = value
    return out


@pytest.fixture(scope="module")
def ea():
    before, after = _attributes(BEFORE), _attributes(AFTER)
    return before, {
        k: (before.get(k), after.get(k)) for k in before.keys() | after.keys() if before.get(k) != after.get(k)
    }


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "before.xmi"
    shutil.copyfile(BEFORE, path)
    return path


def _apply(src, tmp_path, *updates):
    """Apply ``updates`` ((table, xmi id, column, new)) with old values from the file; the changes made."""
    backend = XmiBackend.for_file(src)
    records = backend.load()
    changes = ChangeSet(
        updates=[
            Update(table, ea_guid(xmi_id), {column: (records.get(table, ea_guid(xmi_id)).values.get(column), new)})
            for table, xmi_id, column, new in updates
        ]
    )
    out = backend.apply(changes, tmp_path / "out.xmi")
    before = _attributes(src)
    patched = _attributes(out)
    assert patched.keys() >= before.keys()  # an attribute EA left out may be inserted
    return {k: (before.get(k), patched[k]) for k in patched if before.get(k) != patched[k]}


def _check(ours, ea, edits):
    """Every attribute we changed reads as in EA's after file, and every attribute EA rewrote from
    ``old`` to ``new`` (for each pair in ``edits``) was changed."""
    _, ea_changes = ea
    assert ours, "nothing written"
    for key, (old, new) in ours.items():
        assert ea_changes.get(key) == (old, new), key
    expected = {key for key, pair in ea_changes.items() if pair in edits}
    assert expected <= ours.keys(), sorted(expected - ours.keys())


def test_rename_element(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_object", ALPHA, "attr_name", "Alpha2"))
    _check(ours, ea, {("Alpha", "Alpha2")})
    # UML packagedElement, EXT element and the owns connector's source end
    assert len(ours) == 3


def test_rename_updates_every_copy_ea_rewrites(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_object", STORE, "attr_name", "Store2"))
    _check(ours, ea, {("Store", "Store2")})
    assert len([k for k in ours if k[2] == ("model",)]) == 10
    assert len(ours) == 12


def test_rename_package(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_package", PROBE, "attr_name", "probe2"))
    _check(ours, ea, {("probe", "probe2")})
    assert sorted(k[-1] for k in ours) == [
        "name",
        "name",
        "package_name",
        "package_name",
        "package_name",
        "package_name",
    ]


def test_rename_package_through_its_object_row(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_object", PROBE, "attr_name", "probe2"))
    _check(ours, ea, {("probe", "probe2")})


def test_alias_element_and_attribute(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_object", ALPHA, "attr_alias", "A2"), ("t_attribute", LAST, "attr_style", "RA"))
    _check(ours, ea, {("AlphaAlias", "A2"), (None, "RA")})
    assert len(ours) == 2


def test_rename_attribute(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_attribute", LAST, "attr_name", "renamed"))
    _check(ours, ea, {("zz_last_name_first", "renamed")})
    assert len(ours) == 2


def test_tag_edits(src, tmp_path, ea):
    ours = _apply(
        src,
        tmp_path,
        ("t_objectproperties", WITH_NOTES, "attr_value", "v2"),
        ("t_objectproperties", APLAIN, "attr_notes", "n"),
        ("t_attributetag", UNIT, "attr_value", "mm"),
    )
    _check(ours, ea, {("v1", "v2"), ("v1#NOTES#tag notes\nsecond line", "v2#NOTES#tag notes\nsecond line")})
    _check(ours, ea, {("lower", "lower#NOTES#n"), ("m", "mm")})
    # withNotes: EXT and PROFILE; aplain: EXT only (a notes edit); unit: EXT only (no PROFILE copy)
    assert len(ours) == 4


def test_tag_set_from_empty_is_stage_4(src, tmp_path):
    """EA inserts a PROFILE application and a profile stereotype for it (ruling R1)."""
    with pytest.raises(XmiPatchError, match="stage 4"):
        _apply(src, tmp_path, ("t_objectproperties", EMPTY_VALUE, "attr_value", "now set"))
    assert not (tmp_path / "out.xmi").exists()


def test_tag_cleared_is_stage_4(src, tmp_path):
    with pytest.raises(XmiPatchError, match="stage 4"):
        _apply(src, tmp_path, ("t_objectproperties", WITH_NOTES, "attr_value", None))


def test_tag_value_to_memo_is_stage_4(src, tmp_path):
    with pytest.raises(XmiPatchError, match="stage 4"):
        _apply(src, tmp_path, ("t_objectproperties", WITH_NOTES, "attr_value", "<memo>"))


def test_memo_tag_notes_follow_into_profile_copy(src, tmp_path):
    ours = _apply(src, tmp_path, ("t_objectproperties", MULTI_LINE, "attr_notes", "one\r\ntwo"))
    assert sorted(ours.values()) == [
        ("<memo>#NOTES#first line\nsecond line", "<memo>#NOTES#one\ntwo"),
        ("first line\nsecond line", "one\ntwo"),
    ]


def test_tag_without_profile_copy_refused(tmp_path):
    path = tmp_path / "before.xmi"
    path.write_bytes(BEFORE.read_bytes().replace(b' withNotes="v1"/>', b"/>", 1))
    with pytest.raises(XmiPatchError, match="profile"):
        _apply(path, tmp_path, ("t_objectproperties", WITH_NOTES, "attr_value", "v2"))


def test_profile_application_copy_follows_tag(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_objectproperties", MINIMUM, "attr_value", "-41"))
    _check(ours, ea, {("-40", "-41")})
    assert len(ours) == 2


def test_connector_name_and_notes(src, tmp_path, ea):
    ours = _apply(
        src,
        tmp_path,
        ("t_connector", OWNS, "attr_name", "owns2"),
        ("t_connector", OWNS, "attr_notes", "connector note 2"),
    )
    _check(ours, ea, {("owns", "owns2"), ("connector note", "connector note 2")})
    # UML Association, EXT connector, labels/@mt; EXT documentation
    assert len(ours) == 4


def test_modified_date(src, tmp_path, ea):
    ours = _apply(
        src,
        tmp_path,
        ("t_object", STORE, "attr_modifieddate", STAMP),
        ("t_object", ALPHA, "attr_modifieddate", STAMP),
        ("t_package", PROBE, "attr_modifieddate", STAMP),
        ("t_object", PROBE, "attr_modifieddate", STAMP),
    )
    _, ea_changes = ea
    _check(ours, ea, {pair for pair in ea_changes.values() if pair[1] == STAMP})
    # Store and Alpha project/@modified; the package's project/@modified and times/@modified
    assert len(ours) == 4


def test_package_dates_are_two_columns(src, tmp_path):
    """A package's t_package date is ``times/@modified``, its t_object date ``project/@modified``: they
    differ in the fixtures, so they are not mirrors. EA stamps both; a change set sets both."""
    ours = _apply(src, tmp_path, ("t_package", PROBE, "attr_modifieddate", STAMP))
    assert [k[2] for k in ours] == [("times",)]


def test_clearing_a_name_refused(src, tmp_path):
    with pytest.raises(XmiPatchError, match="removed"):
        _apply(src, tmp_path, ("t_object", ALPHA, "attr_name", None))


def test_new_tag_refused_names_stage_4(src, tmp_path):
    backend = XmiBackend.for_file(src)
    record = backend.load().get("t_objectproperties", ea_guid(WITH_NOTES))
    values = dict(record.values, attr_ea_guid="{NEW}", attr_property="fresh")
    insert = Insert(Record("t_objectproperties", "{NEW}", values))
    with pytest.raises(XmiPatchError, match="stage 4"):
        backend.apply(ChangeSet(inserts=[insert]), tmp_path / "out.xmi")
