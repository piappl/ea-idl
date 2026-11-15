"""Adding, deleting and reordering attributes with every copy EA16 writes for them (probe 4, F1, F16-F19).

A new attribute is a UML ``ownedAttribute`` in its class and an EXT ``attribute`` in the class's ``attributes``
(opened where the class has none); a new primitive type name adds an ``EAJava_<name>`` PrimitiveType. A deleted
attribute loses both fragments and the profile applications (APPs) on it. Each probe edit is applied to EA's
"before" export and the touched elements are compared with EA's own "after" export, by element text with
indentation ignored. EA renumbers every ``EAID_LI`` literal id and ``ea_localid`` on export (F1), so those numbers
are compared normalised, and ours are checked to continue the file's counters (ruling R2). The change sets are
built the way an eaedit ``Session`` builds them (eacore tests do not import eaedit); the GUIDs are EA's.
"""

import re
import shutil
from collections import Counter
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet, Delete, Insert, Update
from eacore.records import Record, Ref
from eacore.xmi.document import open_xmi
from eacore.xmi.index import index_document
from eacore.xmi.reader import read_records

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe4-before.xmi"
AFTER = DATA / "nafv4-probe4-after.xmi"

ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"  # class with no attributes
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"  # class with aa_second, limit, zz_last_name_first
ADDED_INT = "{3995BBE2-4EF3-42a9-93A2-F92DDFD1A1BF}"
ADDED_CLASS = "{D4530F76-F8F4-460f-8451-42C1101BEAE9}"
ADDED_NEW_PRIM = "{99AA4EB8-1E27-4b32-B32A-9D3D2FDED1AF}"
ADDED_INT_XREF = "{0568A081-B01E-4636-B1C8-13580EB9126B}"
ADDED_CLASS_XREF = "{103A8E18-1530-4adf-A426-466F809A56C7}"
ADDED_NEW_PRIM_XREF = "{08B2D9C9-0DB8-4ee5-B906-6D173E205635}"

SECOND = "{0B8380EF-9ABB-4ba6-B657-27D39107F602}"  # aa_second, Pos 1
LIMIT = "{84F30D97-157E-44a5-A3BB-5996D97693A6}"  # limit, Pos 2, tag unit (SysML:ValueType APP)
LAST = "{031D90C7-5FAB-45c1-8CB7-061234790BB3}"  # zz_last_name_first, Pos 0
UNIT = "{0A651C6E-6257-491e-B421-094D7BDF89D3}"
XREFS = {
    SECOND: "{E3CD7777-0C4F-47a3-BE0E-E03A76F4C082}",
    LIMIT: "{1E3F13F4-BDB8-4cdd-8477-8608EC2DC8F0}",
    LAST: "{7DFCC379-01A3-4e34-9F42-536B2C1EF838}",
}

IS_ID = "@PROP=@NAME=isID@ENDNAME;@TYPE=Boolean@ENDTYPE;@VALU=0@ENDVALU;@PRMT=@ENDPRMT;@ENDPROP;"
_LITERAL = re.compile(r"EAID_LI(\d{6})")
_LOCALID = re.compile(r'ea_localid="(\d+)"')


def _eaid(guid):
    return "EAID_" + guid.strip("{}").replace("-", "_")


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "before.xmi"
    shutil.copyfile(BEFORE, path)
    return path


def _attribute(guid, owner, name, type_, classifier, pos, **values):
    """A new attribute row as EA stores it (probe 4's ``.qea``)."""
    row = {
        "attr_ea_guid": guid,
        "attr_name": name,
        "attr_object_id": Ref("t_object", owner),
        "attr_stereotype": None,
        "attr_notes": None,
        "attr_type": type_,
        "attr_pos": pos,
        "attr_lowerbound": "1",
        "attr_upperbound": "1",
        "attr_iscollection": 0,
        "attr_isordered": 0,
        "attr_isstatic": 0,
        "attr_default": None,
        "attr_scope": "Public",
        "attr_containment": "Not Specified",
        "attr_allowduplicates": 0,
        "attr_const": 0,
        "attr_derived": "0",
        "attr_length": 0,
        "attr_precision": 0,
        "attr_scale": 0,
        "attr_classifier": classifier,
        **values,
    }
    return Insert(Record("t_attribute", guid, row))


def _is_id(xid, client):
    """The CustomProperties ``isID`` row EA adds to every new attribute (F16)."""
    values = {
        "attr_xrefid": xid,
        "attr_name": "CustomProperties",
        "attr_type": "attribute property",
        "attr_visibility": "Public",
        "attr_partition": "0",
        "attr_description": IS_ID,
        "attr_client": client,
        "attr_supplier": "<none>",
    }
    return Insert(Record("t_xref", xid, values))


def _ea_inserts():
    return [
        _attribute(ADDED_INT, ZETA, "added_int", "int", "0", 0, attr_lowerbound="0", attr_notes="attr note",
                   attr_style="AI"),
        _is_id(ADDED_INT_XREF, ADDED_INT),
        _attribute(ADDED_CLASS, ZETA, "added_class", "Alpha", Ref("t_object", ALPHA), 1),
        _is_id(ADDED_CLASS_XREF, ADDED_CLASS),
        _attribute(ADDED_NEW_PRIM, ZETA, "added_new_prim", "float", "0", 2),
        _is_id(ADDED_NEW_PRIM_XREF, ADDED_NEW_PRIM),
    ]  # fmt: skip


def _apply(src, tmp_path, build):
    backend = XmiBackend.for_file(src)
    changes = build(backend.load())
    assert backend.check(changes) == []
    out = backend.apply(changes, tmp_path / "out.xmi")
    return out, XmiBackend.for_file(out).load()


def _refused(src, changes):
    backend = XmiBackend.for_file(src)
    reasons = backend.check(changes)
    before = src.read_bytes()
    with pytest.raises(XmiPatchError):
        backend.apply(changes, src)
    assert src.read_bytes() == before
    return reasons


def _element(path, xmi_id, *, attr="xmi:id", tag=None):
    """The stripped lines of the one element with ``attr`` = ``xmi_id`` (and name ``tag``), or None."""
    doc = open_xmi(path)
    found = []
    for t in doc.tags:
        span = t.attrs.get(attr)
        if span is not None and doc.text[span.start : span.end] == xmi_id and (tag is None or t.name == tag):
            found.append("\n".join(line.strip() for line in doc.text[t.start : t.close_end].splitlines()))
    assert len(found) <= 1, xmi_id
    return found[0] if found else None


def _normalised(text):
    return _LOCALID.sub('ea_localid="#"', _LITERAL.sub("EAID_LI######", text))


def _lines(path):
    return Counter(line.strip() for line in path.read_text(encoding="cp1252").splitlines())


def _only_changed(out, added=(), removed=()):
    """The output differs from the before file only in ``added`` and ``removed`` element texts (and the given
    container lines among them)."""
    got_added = _lines(out) - _lines(BEFORE)
    got_removed = _lines(BEFORE) - _lines(out)
    assert got_added == Counter(line for text in added for line in text.split("\n")), got_added
    assert got_removed == Counter(line for text in removed for line in text.split("\n")), got_removed


def test_add_attributes_like_ea(src, tmp_path):
    """added_int (notes, alias, 0..1), added_class (typed by Alpha) and added_new_prim (float, a new primitive) on
    Zeta, which has no attributes: Zeta's UML class opens, its EXT ``attributes`` is inserted after
    ``extendedProperties``, and ``EAJava_float`` is added among the primitives."""
    out, reread = _apply(src, tmp_path, lambda r: ChangeSet(inserts=_ea_inserts()))
    for guid in (ADDED_INT, ADDED_CLASS, ADDED_NEW_PRIM):
        ours_uml, ea_uml = _element(out, _eaid(guid), tag="ownedAttribute"), _element(AFTER, _eaid(guid))
        assert _normalised(ours_uml) == _normalised(ea_uml), guid
        ours_ext = _element(out, _eaid(guid), attr="xmi:idref", tag="attribute")
        assert _normalised(ours_ext) == _normalised(_element(AFTER, _eaid(guid), attr="xmi:idref", tag="attribute"))
    float_ = _element(out, "EAJava_float")
    assert float_ == _element(AFTER, "EAJava_float")
    # R2: literal ids and localids continue the file's counters, in change set order
    index = index_document(open_xmi(BEFORE))
    literals = [
        int(n) for g in (ADDED_INT, ADDED_CLASS, ADDED_NEW_PRIM) for n in _LITERAL.findall(_element(out, _eaid(g)))
    ]
    assert literals == list(range(index.max_literal + 1, index.max_literal + 7))
    localids = [
        int(_LOCALID.search(_element(out, _eaid(g), attr="xmi:idref", tag="attribute")).group(1))
        for g in (ADDED_INT, ADDED_CLASS, ADDED_NEW_PRIM)
    ]
    assert localids == [index.max_localid["attribute"] + 1 + i for i in range(3)]
    # the EXT attributes sit in a new <attributes> right after Zeta's extendedProperties
    text = out.read_text(encoding="cp1252")
    zeta = text.index(f'<element xmi:idref="{_eaid(ZETA)}"')
    extended = text.index("<extendedProperties", zeta)
    assert text[text.index("\n", extended) + 1 :].lstrip("\t").startswith("<attributes>\n")
    zeta_uml = _element(AFTER, _eaid(ZETA), tag="packagedElement").split("\n")
    added = [zeta_uml[0], zeta_uml[-1], "<attributes>", "</attributes>", float_]
    added += [_element(out, _eaid(g), tag="ownedAttribute") for g in (ADDED_INT, ADDED_CLASS, ADDED_NEW_PRIM)]
    added += [
        _element(out, _eaid(g), attr="xmi:idref", tag="attribute") for g in (ADDED_INT, ADDED_CLASS, ADDED_NEW_PRIM)
    ]
    _only_changed(out, added, [_element(BEFORE, _eaid(ZETA), tag="packagedElement")])
    for insert in _ea_inserts():
        assert reread.get(insert.record.table, insert.record.key).values == insert.record.values


def test_delete_attribute_with_tag(src, tmp_path):
    """limit goes with its UML ownedAttribute, its EXT attribute (holding its ``unit`` tag) and the
    ``SysML:ValueType`` APP that holds ``unit`` (F19); eaedit's change set also deletes the tag and the xref."""
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            deletes=[Delete("t_attribute", LIMIT), Delete("t_attributetag", UNIT), Delete("t_xref", XREFS[LIMIT])]
        ),
    )
    limit = _eaid(LIMIT)
    removed = [
        _element(BEFORE, limit, tag="ownedAttribute"),
        _element(BEFORE, limit, attr="xmi:idref", tag="attribute"),
        _element(BEFORE, limit, attr="base_Property"),
    ]
    assert all(removed) and "SysML:ValueType" in removed[2]
    for gone in (
        _element(out, limit, tag="ownedAttribute"),
        _element(out, limit, attr="xmi:idref"),
        _element(out, limit, attr="base_Property"),
        _element(AFTER, limit, attr="xmi:idref"),
        _element(AFTER, limit, attr="base_Property"),
    ):
        assert gone is None
    _only_changed(out, [], removed)
    assert reread.get("t_attribute", LIMIT) is None and reread.get("t_attributetag", UNIT) is None


def test_delete_attribute_keeps_its_tags_refused(src):
    reasons = _refused(src, ChangeSet(deletes=[Delete("t_attribute", LIMIT)]))
    assert any(f"t_attributetag {UNIT}" in r and LIMIT in r for r in reasons), reasons
    assert any(f"t_xref {XREFS[LIMIT]}" in r for r in reasons), reasons


def test_delete_every_attribute_removes_the_attributes_element(src, tmp_path):
    """EA writes no ``<attributes/>``: a class left with none loses the element (Zeta had none)."""
    deletes = [Delete("t_attribute", g) for g in XREFS] + [Delete("t_xref", x) for x in XREFS.values()]
    out, _ = _apply(src, tmp_path, lambda r: ChangeSet(deletes=[*deletes, Delete("t_attributetag", UNIT)]))
    text = out.read_text(encoding="cp1252")
    alpha = text[text.index(f'<element xmi:idref="{_eaid(ALPHA)}"') :]
    alpha = alpha[: alpha.index("</element>")]
    assert "<attributes" not in alpha and "<operations>" in alpha
    assert "ownedAttribute" not in _element(out, _eaid(ALPHA), tag="packagedElement")


def test_reorder_attribute(src, tmp_path):
    """eaedit's move_attribute(zz_last_name_first, 2): every attribute of Alpha whose Pos changes is updated; EXT
    ``containment/@position`` holds it. EA keeps the attributes in name order in the file."""

    def build(r):
        def pos(key, new):
            return Update("t_attribute", key, {"attr_pos": (r.get("t_attribute", key).values["attr_pos"], new)})

        return ChangeSet(updates=[pos(SECOND, 0), pos(LIMIT, 1), pos(LAST, 2)])

    out, reread = _apply(src, tmp_path, build)
    assert [reread.get("t_attribute", g).values["attr_pos"] for g in (SECOND, LIMIT, LAST)] == [0, 1, 2]
    before = {g: _element(BEFORE, _eaid(g), attr="xmi:idref", tag="attribute") for g in XREFS}
    after = {g: _element(out, _eaid(g), attr="xmi:idref", tag="attribute") for g in XREFS}
    for guid, (old, new) in {SECOND: ("1", "0"), LIMIT: ("2", "1"), LAST: ("0", "2")}.items():
        assert after[guid] == before[guid].replace(f'position="{old}"', f'position="{new}"')
    text = out.read_text(encoding="cp1252")
    assert text.index(_eaid(SECOND)) < text.index(_eaid(LIMIT)) < text.index(_eaid(LAST))


def test_new_primitive_written_once(src, tmp_path):
    first, second = "{11111111-2222-4333-8444-555555555555}", "{66666666-7777-4888-9999-AAAAAAAAAAAA}"
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[
                _attribute(first, ZETA, "f1", "float", "0", 0),
                _attribute(second, ALPHA, "f2", "float", "0", 3),
            ]
        ),
    )
    text = out.read_text(encoding="cp1252")
    assert text.count('xmi:id="EAJava_float"') == 1
    assert text.count('<type xmi:idref="EAJava_float"/>') == 2
    top = index_document(open_xmi(BEFORE)).max_literal
    literals = [int(n) for g in (first, second) for n in _LITERAL.findall(_element(out, _eaid(g)))]
    assert literals == [top + 1, top + 2, top + 3, top + 4]
    assert reread.get("t_attribute", second).values["attr_type"] == "float"


def test_existing_primitive_not_added(src, tmp_path):
    new = "{11111111-2222-4333-8444-555555555555}"
    out, _ = _apply(src, tmp_path, lambda r: ChangeSet(inserts=[_attribute(new, ZETA, "n", "int", "0", 0)]))
    assert out.read_text(encoding="cp1252").count('xmi:id="EAJava_int"') == 1


def test_new_attribute_type_and_classifier_must_agree(src):
    new = "{11111111-2222-4333-8444-555555555555}"
    reasons = _refused(src, ChangeSet(inserts=[_attribute(new, ZETA, "n", "Beta", Ref("t_object", ALPHA), 0)]))
    assert any(new in r and "must agree" in r for r in reasons), reasons
    reasons = _refused(src, ChangeSet(inserts=[_attribute(new, ZETA, "n", "Alpha", "0", 0)]))
    assert any(new in r and "names an element" in r for r in reasons), reasons


def test_new_attribute_with_tag(src, tmp_path):
    """A tag on a new attribute is built inside its EXT attribute; a valued one gets its APP (F8)."""
    new, tag = "{11111111-2222-4333-8444-555555555555}", "{66666666-7777-4888-9999-AAAAAAAAAAAA}"
    values = {"attr_ea_guid": tag, "attr_elementid": Ref("t_attribute", new), "attr_property": "unit2",
              "attr_value": "kg", "attr_notes": None}  # fmt: skip
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[_attribute(new, ZETA, "n", "int", "0", 0), Insert(Record("t_attributetag", tag, values))]
        ),
    )
    ext = _element(out, _eaid(new), attr="xmi:idref", tag="attribute")
    assert f'<tags>\n<tag xmi:id="{_eaid(tag)}" name="unit2" value="kg"/>\n</tags>' in ext
    assert _element(out, _eaid(new), attr="base_Property") == (
        f'<thecustomprofile:unit2 base_Property="{_eaid(new)}" unit2="kg"/>'
    )
    assert reread.get("t_attributetag", tag).values == {c: v for c, v in values.items() if v is not None}


def test_attribute_of_inserted_class_is_built_inside_it(src, tmp_path):
    """An attribute of a class created in the same change set goes into the new class's fragments (Task 7)."""
    new_class, new = "{11111111-2222-4333-8444-555555555555}", "{66666666-7777-4888-9999-AAAAAAAAAAAA}"
    fresh = read_records(open_xmi(AFTER))[0].get("t_object", "{32E9D5EA-185B-43ec-9465-F08A6C63E14B}").values
    cls = Record("t_object", new_class, {**fresh, "attr_ea_guid": new_class, "attr_name": "N"})
    out, reread = _apply(
        src, tmp_path, lambda r: ChangeSet(inserts=[_attribute(new, new_class, "n", "int", "0", 0), Insert(cls)])
    )
    uml = _element(out, _eaid(new_class), tag="packagedElement")
    assert _element(out, _eaid(new), tag="ownedAttribute") in uml
    ext = _element(out, _eaid(new_class), attr="xmi:idref", tag="element")
    assert _element(out, _eaid(new), attr="xmi:idref", tag="attribute") in ext
    assert reread.get("t_attribute", new).values["attr_object_id"] == Ref("t_object", new_class)


def test_new_attribute_with_stereotype(src, tmp_path):
    """A new attribute's Stereotypes row is built into its ``xrefs`` (before EA's isID row, F13) and gets its APP."""
    new, xref = "{11111111-2222-4333-8444-555555555555}", "{66666666-7777-4888-9999-AAAAAAAAAAAA}"
    optional = "@STEREO;Name=optional;GUID={FC7F4CC1-68E8-4f97-9D0E-028A80E683D6};@ENDSTEREO;"
    stereo = dict(_is_id(xref, new).record.values, attr_name="Stereotypes", attr_description=optional)
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[
                _attribute(new, ZETA, "n", "int", "0", 0, attr_stereotype="optional"),
                _is_id(ADDED_INT_XREF, new),
                Insert(Record("t_xref", xref, stereo)),
            ]
        ),
    )
    ext = _element(out, _eaid(new), attr="xmi:idref", tag="attribute")
    assert '<stereotype stereotype="optional"/>' in ext
    assert ext.index(f"$XID={xref}$XID;") < ext.index(f"$XID={ADDED_INT_XREF}$XID;")
    assert (
        _element(out, _eaid(new), attr="base_Property") == f'<thecustomprofile:optional base_Property="{_eaid(new)}"/>'
    )
    assert reread.get("t_attribute", new).values["attr_stereotype"] == "optional"
    assert reread.get("t_xref", xref).values["attr_description"] == optional


def test_new_attribute_stereotype_without_its_row_refused(src):
    """EA keeps the Stereotype column equal to the first entry of the Stereotypes row, for a new attribute too."""
    new = "{11111111-2222-4333-8444-555555555555}"
    reasons = _refused(src, ChangeSet(inserts=[_attribute(new, ZETA, "n", "int", "0", 0, attr_stereotype="optional")]))
    assert any(new in r and "must agree" in r for r in reasons), reasons


def test_new_untyped_attribute_bounds_refused(src):
    new = "{11111111-2222-4333-8444-555555555555}"
    row = _attribute(new, ZETA, "n", None, None, 0, attr_lowerbound="2", attr_upperbound="1")
    reasons = _refused(src, ChangeSet(inserts=[row]))
    assert any(new in r and "lower bound '2' above upper bound '1'" in r for r in reasons), reasons


def test_new_attribute_with_empty_default_has_no_default_value(src, tmp_path):
    """An empty default is no default: no UML ``defaultValue`` literal, and it reads back empty."""
    new = "{11111111-2222-4333-8444-555555555555}"
    out, reread = _apply(
        src, tmp_path, lambda r: ChangeSet(inserts=[_attribute(new, ZETA, "n", "int", "0", 0, attr_default="")])
    )
    assert "defaultValue" not in _element(out, _eaid(new))
    assert reread.get("t_attribute", new).values["attr_default"] in (None, "")


BEFORE5 = DATA / "nafv4-probe5-before.xmi"
AFTER5 = DATA / "nafv4-probe5-after.xmi"
D_REAL = "{C16738A1-2167-447f-AD5F-D08C55EB7290}"
D_TEXT = "{09AE6418-5B56-4520-BC5B-8194AF7AB32E}"
D_NEG = "{C1944B42-99C0-466e-97D3-75BF44BD9496}"
D_XREFS = {
    D_REAL: "{56EE3520-402C-420c-865B-6FFA45B9CF3E}",
    D_TEXT: "{0830E8E4-6587-4d5d-90EA-B27589FE7C96}",
    D_NEG: "{A94B5D60-CD90-4468-A8C9-77C5D9531FD3}",
}


@pytest.fixture
def src5(tmp_path):
    path = tmp_path / "before5.xmi"
    shutil.copyfile(BEFORE5, path)
    return path


def test_new_attribute_defaults_like_ea(src5, tmp_path):
    """Probe 5 S2: 1.5 and abc are ``uml:LiteralString``, -3 a ``uml:LiteralInteger``; the EXT ``initial body``
    holds the text, and it reads back as the same default."""
    rows = [
        ("d_real", "double", "1.5", 0, D_REAL),
        ("d_text", "string", "abc", 1, D_TEXT),
        ("d_neg", "int", "-3", 2, D_NEG),
    ]
    inserts = []
    for name, type_, default, pos, guid in rows:
        inserts += [_attribute(guid, ZETA, name, type_, "0", pos, attr_default=default), _is_id(D_XREFS[guid], guid)]
    out, reread = _apply(src5, tmp_path, lambda r: ChangeSet(inserts=inserts))
    for name, type_, default, pos, guid in rows:
        ours, ea = _element(out, _eaid(guid), tag="ownedAttribute"), _element(AFTER5, _eaid(guid))
        assert _normalised(ours) == _normalised(ea), name
        ours_ext = _element(out, _eaid(guid), attr="xmi:idref", tag="attribute")
        ea_ext = _element(AFTER5, _eaid(guid), attr="xmi:idref", tag="attribute")
        assert _normalised(ours_ext) == _normalised(ea_ext), name
        assert reread.get("t_attribute", guid).values["attr_default"] == default
    assert 'xmi:type="uml:LiteralString"' in _element(out, _eaid(D_REAL))
    assert 'xmi:type="uml:LiteralInteger"' in _element(out, _eaid(D_NEG))


@pytest.mark.parametrize("default", ["007", "+3", "-0", "-03"])
def test_new_attribute_unobserved_integer_default_refused(src, default):
    """How EA writes an integer with a plus sign, a leading zero or a negative zero is not observed: Integer or String
    is not guessed."""
    new = "{11111111-2222-4333-8444-555555555555}"
    row = _attribute(new, ZETA, "n", "int", "0", 0, attr_default=default)
    reasons = _refused(src, ChangeSet(inserts=[row]))
    assert any(new in r and f"default {default!r}" in r and "not observed" in r for r in reasons), reasons


def test_reorder_like_ea(src5, tmp_path):
    """Probe 5 S1: aa_second to Pos 0 and zz_last_name_first to Pos 1 change only the two
    ``containment/@position`` values."""

    def build(r):
        def pos(key, new):
            return Update("t_attribute", key, {"attr_pos": (r.get("t_attribute", key).values["attr_pos"], new)})

        return ChangeSet(updates=[pos(SECOND, 0), pos(LAST, 1)])

    out, reread = _apply(src5, tmp_path, build)
    assert [reread.get("t_attribute", g).values["attr_pos"] for g in (SECOND, LAST)] == [0, 1]
    for guid, (old, new) in {SECOND: ("1", "0"), LAST: ("0", "1")}.items():
        before = _element(BEFORE5, _eaid(guid), attr="xmi:idref", tag="attribute")
        ours = _element(out, _eaid(guid), attr="xmi:idref", tag="attribute")
        assert ours == before.replace(f'position="{old}"', f'position="{new}"')
        assert ours == _element(AFTER5, _eaid(guid), attr="xmi:idref", tag="attribute")
        assert _element(out, _eaid(guid), tag="ownedAttribute") == _element(BEFORE5, _eaid(guid))
    assert len(out.read_bytes()) == len(BEFORE5.read_bytes())
