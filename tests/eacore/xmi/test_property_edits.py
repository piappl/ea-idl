"""Names, aliases, tags, dates, attribute types and multiplicities, connector notes, roles and
multiplicities, patched as EA16 writes them (probe 3).

Each test applies one of the probe's edits to EA's "before" export and compares the output with
EA's own "after" export: every attribute the patch changed must read as in EA's file, and every
attribute EA rewrote for that edit must have been changed. Attributes are matched by the nearest
``xmi:id``/``xmi:idref``/``base_*`` owner (not a ``<type xmi:idref>``, a reference), the element path
below it and the attribute name, since offsets differ between the files.
"""

import dataclasses
import shutil
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet, Insert, Update
from eacore.records import Record, Ref
from eacore.xmi.codec import decode_attr
from eacore.xmi.document import open_xmi
from eacore.xmi.forms import FORMS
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
SECOND = "EAID_0B8380EF_9ABB_4ba6_B657_27D39107F602"  # attribute aa_second of Alpha
ZETA = "EAID_2DD717E3_F3B0_46dd_BED5_79FA3C8F30D2"
# LAST's UML lowerValue and upperValue
LAST_LOWER, LAST_UPPER = "EAID_LI000089_5FAB_45c1_8CB7_061234790BB3", "EAID_LI000090_5FAB_45c1_8CB7_061234790BB3"
# the UML ends of OWNS and their lowerValue/upperValue
OWNS_SRC, OWNS_DST = "EAID_srcF34CDC_6714_48d4_A59B_6458D41189BC", "EAID_dstF34CDC_6714_48d4_A59B_6458D41189BC"
OWNS_BOUNDS = (
    "EAID_LI000083__6714_48d4_A59B_6458D41189BC",
    "EAID_LI000084__6714_48d4_A59B_6458D41189BC",
    "EAID_LI000091__6714_48d4_A59B_6458D41189BC",
    "EAID_LI000092__6714_48d4_A59B_6458D41189BC",
)
# an association whose UML ends have no lowerValue/upperValue (no multiplicities)
VALUES = "EAID_E3ECD278_63A0_4b02_9CD1_501E29B6975A"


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
            # an attribute's <type xmi:idref> refers to its type, which an edit may change: not an owner
            owner_ids = ("xmi:id",) if node_tag.name == "type" else ("xmi:id", "xmi:idref")
            ids = {n: v for n, v in node_tag.attrs.items() if n in owner_ids or n.startswith("base_")}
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


def _check(ours, ea, edits, owners=None):
    """Every attribute we changed reads as in EA's after file, and every attribute EA rewrote from
    ``old`` to ``new`` (for each pair in ``edits``; only under ``owners`` if given) was changed."""
    _, ea_changes = ea
    assert ours, "nothing written"
    for key, (old, new) in ours.items():
        assert ea_changes.get(key) == (old, new), key
    expected = {key for key, pair in ea_changes.items() if pair in edits and (owners is None or key[0] in owners)}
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


def test_package_notes(src, tmp_path):
    """A package's t_package and t_object notes are one documentation copy: written together, they compose."""
    _apply(
        src,
        tmp_path,
        ("t_package", PROBE, "attr_notes", "probe note"),
        ("t_object", PROBE, "attr_note", "probe note"),
    )
    records = _records(tmp_path / "out.xmi")
    assert records.get("t_package", ea_guid(PROBE)).values["attr_notes"] == "probe note"
    assert records.get("t_object", ea_guid(PROBE)).values["attr_note"] == "probe note"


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


@pytest.mark.parametrize(
    "tag, column, value",
    [(EMPTY_VALUE, "attr_value", "now set"), (WITH_NOTES, "attr_value", None), (WITH_NOTES, "attr_value", "<memo>")],
    ids=["set", "cleared", "to-memo"],
)
def test_tag_structural_value_edits_are_planned(src, tmp_path, tag, column, value):
    """Clearing a tag or switching it to ``<memo>`` moves its profile copy: the structural planner writes it
    (``test_structural_tags`` compares it with EA's)."""
    backend = XmiBackend.for_file(src)
    old = backend.load().get("t_objectproperties", ea_guid(tag)).values.get(column)
    update = Update("t_objectproperties", ea_guid(tag), {column: (old, value)})
    backend.apply(ChangeSet(updates=[update]), tmp_path / "out.xmi")
    assert _records(tmp_path / "out.xmi").get("t_objectproperties", ea_guid(tag)).values.get(column) == value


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


def test_new_tag_is_planned(src, tmp_path):
    backend = XmiBackend.for_file(src)
    record = backend.load().get("t_objectproperties", ea_guid(WITH_NOTES))
    values = dict(record.values, attr_ea_guid="{0F0F0F0F-0000-4000-8000-000000000001}", attr_property="fresh")
    insert = Insert(Record("t_objectproperties", values["attr_ea_guid"], values))
    backend.apply(ChangeSet(inserts=[insert]), tmp_path / "out.xmi")
    assert _records(tmp_path / "out.xmi").get("t_objectproperties", values["attr_ea_guid"]).values == values


def _records(path):
    return XmiBackend.for_file(path).load()


def test_multiplicity_edit(src, tmp_path, ea):
    ours = _apply(
        src, tmp_path, ("t_attribute", LAST, "attr_lowerbound", "0"), ("t_attribute", LAST, "attr_upperbound", "*")
    )
    edits = {("1", "0"), ("1", "*"), ("1", "-1"), ("uml:LiteralInteger", "uml:LiteralUnlimitedNatural")}
    _check(ours, ea, edits, owners={LAST, LAST_LOWER, LAST_UPPER})
    # UML lowerValue/@value, upperValue/@value and @xmi:type; EXT bounds/@lower and @upper
    assert len(ours) == 5
    record = _records(tmp_path / "out.xmi").get("t_attribute", ea_guid(LAST))
    assert (record.values["attr_lowerbound"], record.values["attr_upperbound"]) == ("0", "*")


def test_upper_bound_star_round_trip(src, tmp_path):
    _apply(src, tmp_path, ("t_attribute", LAST, "attr_upperbound", "*"))
    starred = tmp_path / "starred.xmi"
    (tmp_path / "out.xmi").rename(starred)
    _apply(starred, tmp_path, ("t_attribute", LAST, "attr_upperbound", "1"))
    assert (tmp_path / "out.xmi").read_bytes() == BEFORE.read_bytes()


@pytest.mark.parametrize("value", ["many", "-1", "", None])
def test_bound_that_is_no_number_refused(src, tmp_path, value):
    with pytest.raises(XmiPatchError, match="whole number"):
        _apply(src, tmp_path, ("t_attribute", LAST, "attr_upperbound", value))
    assert not (tmp_path / "out.xmi").exists()


def test_type_to_existing_primitive(src, tmp_path, ea):
    ours = _apply(src, tmp_path, ("t_attribute", LAST, "attr_type", "double"))
    _check(ours, ea, {("int", "double"), ("EAJava_int", "EAJava_double")}, owners={LAST})
    # EXT properties/@type, UML type/@xmi:idref
    assert len(ours) == 2


def test_type_to_class(src, tmp_path, ea):
    zeta = Ref("t_object", ea_guid(ZETA))
    ours = _apply(
        src, tmp_path, ("t_attribute", SECOND, "attr_type", "Zeta"), ("t_attribute", SECOND, "attr_classifier", zeta)
    )
    # EA also moved <type> before <lowerValue>; we patch it in place (ruling R3)
    _check(ours, ea, {("double", "Zeta"), ("EAJava_double", ZETA)}, owners={SECOND})
    assert len(ours) == 2
    record = _records(tmp_path / "out.xmi").get("t_attribute", ea_guid(SECOND))
    assert (record.values["attr_type"], record.values["attr_classifier"]) == ("Zeta", zeta)


def test_type_class_to_primitive_round_trip(src, tmp_path):
    zeta = Ref("t_object", ea_guid(ZETA))
    _apply(
        src, tmp_path, ("t_attribute", SECOND, "attr_type", "Zeta"), ("t_attribute", SECOND, "attr_classifier", zeta)
    )
    classed = tmp_path / "classed.xmi"
    (tmp_path / "out.xmi").rename(classed)
    _apply(
        classed,
        tmp_path,
        ("t_attribute", SECOND, "attr_type", "double"),
        ("t_attribute", SECOND, "attr_classifier", "0"),
    )
    assert (tmp_path / "out.xmi").read_bytes() == BEFORE.read_bytes()


def test_type_to_missing_primitive_refused(src, tmp_path):
    with pytest.raises(XmiPatchError, match="added only for a new attribute"):
        _apply(src, tmp_path, ("t_attribute", LAST, "attr_type", "wstring"))
    assert not (tmp_path / "out.xmi").exists()


def test_type_and_classifier_must_agree(src, tmp_path):
    zeta = Ref("t_object", ea_guid(ZETA))
    # the idref would still name a primitive
    with pytest.raises(XmiPatchError, match="agree"):
        _apply(src, tmp_path, ("t_attribute", SECOND, "attr_type", "Zeta"))
    # the idref would name Zeta, the type text another
    with pytest.raises(XmiPatchError, match="agree"):
        _apply(src, tmp_path, ("t_attribute", SECOND, "attr_classifier", zeta))
    with pytest.raises(XmiPatchError, match="agree"):
        _apply(
            src,
            tmp_path,
            ("t_attribute", SECOND, "attr_type", "Alpha"),
            ("t_attribute", SECOND, "attr_classifier", zeta),
        )
    assert not (tmp_path / "out.xmi").exists()


def test_connector_roles_and_cards(src, tmp_path, ea):
    ours = _apply(
        src,
        tmp_path,
        ("t_connector", OWNS, "attr_sourcerole", "owner2"),
        ("t_connector", OWNS, "attr_sourcecard", "1"),
        ("t_connector", OWNS, "attr_destcard", "0..*"),
    )
    edits = {("owner", "owner2"), ("+owner", "+owner2"), ("0..1", "1"), ("1..*", "0..*"), ("0", "1"), ("1", "0")}
    _check(ours, ea, edits, owners={OWNS, ALPHA, ZETA, OWNS_SRC, OWNS_DST, *OWNS_BOUNDS})
    # role: UML ownedEnd/@name, EXT role/@name, labels/@lt; each card: EXT type/@multiplicity,
    # labels/@lb or @rb, the UML end's lowerValue/@value (its upperValue is unchanged)
    assert len(ours) == 9
    record = _records(tmp_path / "out.xmi").get("t_connector", ea_guid(OWNS))
    assert [record.values[c] for c in ("attr_sourcerole", "attr_sourcecard", "attr_destcard")] == [
        "owner2",
        "1",
        "0..*",
    ]


def test_dest_role_keeps_its_label_sign(src, tmp_path):
    ours = _apply(src, tmp_path, ("t_connector", OWNS, "attr_destrole", "things"))
    assert sorted(ours.values()) == [("+items", "+things"), ("items", "things"), ("items", "things")]
    # the target role label is read as Top_End_Label too
    record = _records(tmp_path / "out.xmi").get("t_connector", ea_guid(OWNS))
    assert record.values["attr_top_end_label"] == "+things"


def test_card_upper_bound_round_trip(src, tmp_path):
    ours = _apply(src, tmp_path, ("t_connector", OWNS, "attr_sourcecard", "0..*"))
    assert sorted(ours.values()) == [
        ("0..1", "0..*"),
        ("0..1", "0..*"),
        ("1", "-1"),
        ("uml:LiteralInteger", "uml:LiteralUnlimitedNatural"),
    ]
    starred = tmp_path / "starred.xmi"
    (tmp_path / "out.xmi").rename(starred)
    _apply(starred, tmp_path, ("t_connector", OWNS, "attr_sourcecard", "0..1"))
    assert (tmp_path / "out.xmi").read_bytes() == BEFORE.read_bytes()


@pytest.mark.parametrize("card", ["*", "many", "1..", "", None])
def test_card_that_does_not_parse_refused(src, tmp_path, card):
    """``n``, ``n..m`` and ``n..*`` only: the UML bounds are derived from it (ruling R5)."""
    with pytest.raises(XmiPatchError, match=r"n\.\.m|removed"):
        _apply(src, tmp_path, ("t_connector", OWNS, "attr_destcard", card))
    assert not (tmp_path / "out.xmi").exists()


def test_card_of_end_without_uml_bounds_refused(src, tmp_path):
    with pytest.raises(XmiPatchError, match="no lowerValue and upperValue"):
        _apply(src, tmp_path, ("t_connector", VALUES, "attr_destcard", "1"))


def test_first_role_refused(src, tmp_path):
    """The source end has no role: EA's label for a new role (its visibility sign) is not evidenced."""
    with pytest.raises(XmiPatchError, match="label"):
        _apply(src, tmp_path, ("t_connector", VALUES, "attr_sourcerole", "origin"))


def test_collateral_change_to_a_column_sharing_the_attribute_refused(src, tmp_path, monkeypatch):
    """A column that shares a patched attribute but is no declared mirror must read back unchanged:
    a form that damages it (here tag_value clobbering the notes half) is refused, not taken as intended."""
    original = FORMS["tag_value"]
    monkeypatch.setitem(
        FORMS, "tag_value", dataclasses.replace(original, write=lambda new, text: f"{new}#NOTES#CLOBBERED")
    )
    with pytest.raises(XmiPatchError, match="attr_notes"):
        _apply(src, tmp_path, ("t_objectproperties", WITH_NOTES, "attr_value", "v2"))
    assert not (tmp_path / "out.xmi").exists()


@pytest.mark.parametrize("card", ["3..1", "2..0"])
def test_card_with_upper_below_lower_refused(src, tmp_path, card):
    with pytest.raises(XmiPatchError, match="lower"):
        _apply(src, tmp_path, ("t_connector", OWNS, "attr_destcard", card))


def test_attribute_lower_above_upper_refused(src, tmp_path):
    with pytest.raises(XmiPatchError, match="lower"):
        _apply(src, tmp_path, ("t_attribute", LAST, "attr_lowerbound", "5"))
    with pytest.raises(XmiPatchError, match="lower"):
        _apply(src, tmp_path, ("t_attribute", LAST, "attr_upperbound", "0"))
    # both together are fine, as is any lower under *
    _apply(src, tmp_path, ("t_attribute", LAST, "attr_lowerbound", "5"), ("t_attribute", LAST, "attr_upperbound", "*"))


def test_classifier_outside_the_export_refused(src, tmp_path):
    outside = Ref("t_object", "{00000000-0000-0000-0000-000000000000}")
    with pytest.raises(XmiPatchError, match="not in this export"):
        _apply(src, tmp_path, ("t_attribute", SECOND, "attr_classifier", outside))


def test_classifier_that_is_an_association_refused(src, tmp_path):
    owns = Ref("t_object", ea_guid(OWNS))
    with pytest.raises(XmiPatchError, match="not in this export"):
        _apply(
            src,
            tmp_path,
            ("t_attribute", SECOND, "attr_type", "owns"),
            ("t_attribute", SECOND, "attr_classifier", owns),
        )
