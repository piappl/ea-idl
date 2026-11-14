"""Adding and removing stereotypes with every copy EA16 writes for them (probe 4, F11-F15).

A stereotype is the owner's Stereotype column, its ``Stereotypes`` ``t_xref`` row and a profile application
(APP) in ``uml:Model``. Each probe edit is applied to EA's "before" export and every element it touched is
compared with EA's own "after" export, by element text with indentation ignored: the EXT ``properties`` (or an
attribute's ``stereotype``), the ``xrefs``, a connector's ``labels``, the APP, and the ``thecustomprofile``
stereotype/extension pair (PROFILE). Nothing else may change but a ``tags`` container opening. The change sets are
built the way an eaedit ``Session`` builds them (eacore tests do not import eaedit); the GUIDs are EA's.
"""

import shutil
from collections import Counter
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet, Delete, Insert, Update
from eacore.records import Record, Ref
from eacore.xmi.codec import decode_attr
from eacore.xmi.document import open_xmi

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe4-before.xmi"
AFTER = DATA / "nafv4-probe4-after.xmi"

ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
PROBE = "{6C2D8279-3CBE-4ff4-9E5E-211D1FE8EF25}"  # package probe
IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"  # DataElement + IDL::idlTypedef
OPTIONS = "{2BA2F20C-B450-44dc-BEAC-4F6B0CDD57DB}"  # DataElement + idlMap, the only idlMap
LAST = "{031D90C7-5FAB-45c1-8CB7-061234790BB3}"  # attribute zz_last_name_first of Alpha
OPTIONAL_ONE = "{481081C3-5D91-4bf4-B76B-9A36CDD905F8}"  # attribute with SysML1.4::optional
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # association Alpha -> Zeta
UNION = "{37FA5808-2CA4-4cec-8582-FBB736A9F645}"  # association stereotyped union, one of two

ZETA_XREF = "{41970196-AC0F-4a83-965F-6A65D65FB836}"
PROBE_XREF = "{69C9D0ED-721F-437a-ACE6-AE120DA1553C}"
IDENTIFIER_XREF = "{0A7D90D2-00AA-4ae6-9BB0-C6D402AC3371}"
OPTIONS_XREF = "{40F9F21B-3A9B-435a-8643-81A53D932781}"
LAST_XREF = "{AA3296ED-DD0B-4cdb-9053-5E5B539B0542}"
OPTIONAL_ONE_XREF = "{F7934C82-1320-4f3d-9F59-4EF706A3C77A}"
OWNS_XREF = "{D96C5A88-DB81-4da9-9B3B-0005F6A540D2}"
UNION_XREF = "{AE6FCC89-7B99-46ac-A68C-362D06B8FCA4}"

DATA_ELEMENT = "@STEREO;Name=DataElement;FQName=NAFv4-Core::DataElement;@ENDSTEREO;"

_CONTAINER = {"<tags>", "</tags>", "<tags/>"}


def _eaid(guid, prefix="EAID_"):
    return prefix + guid.strip("{}").replace("-", "_")


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "before.xmi"
    shutil.copyfile(BEFORE, path)
    return path


def _xref(xid, client, kind, description):
    """A new ``Stereotypes`` row as eaedit's ``write_stereotypes`` builds it, with EA's defaults."""
    values = {
        "attr_xrefid": xid,
        "attr_name": "Stereotypes",
        "attr_type": f"{kind} property",
        "attr_visibility": "Public",
        "attr_partition": "0",
        "attr_description": description,
        "attr_client": client,
        "attr_supplier": "<none>",
    }
    return Insert(Record("t_xref", xid, values))


def _tag(guid, owner, name, notes=None):
    values = {
        "attr_object_id": Ref("t_object", owner),
        "attr_property": name,
        "attr_value": None,
        "attr_notes": notes,
        "attr_ea_guid": guid,
    }
    return Insert(Record("t_objectproperties", guid, values))


def _update(records, table, key, **new):
    old = records.get(table, key).values
    return Update(table, key, {f"attr_{c}": (old.get(f"attr_{c}"), v) for c, v in new.items()})


def _apply(src, tmp_path, build):
    backend = XmiBackend.for_file(src)
    changes = build(backend.load())
    assert backend.check(changes) == []
    out = backend.apply(changes, tmp_path / "out.xmi")
    return out, XmiBackend.for_file(out).load()


_OWNER_TAGS = {"element", "attribute", "connector"}


def _texts(path, *keys):
    """{key: [element text, one stripped line per line]} for each key: ``("id", xmi:id)``, ``("app", tag name,
    owner id)`` (a profile application), or ``("ext", owner idref, child)`` (a child of an EXT element, attribute
    or connector)."""
    doc = open_xmi(path)
    out = {key: [] for key in keys}

    def attrs(tag):
        return {n: decode_attr(doc.text[s.start : s.end]) for n, s in tag.attrs.items()}

    for tag in doc.tags:
        mine = attrs(tag)
        parent = doc.tags[tag.parent] if tag.parent is not None else None
        for key in keys:
            if key[0] == "id":
                hit = mine.get("xmi:id") == key[1]
            elif key[0] == "app":
                hit = tag.name == key[1] and any(n.startswith("base_") and v == key[2] for n, v in mine.items())
            else:
                hit = (
                    tag.name == key[2]
                    and parent is not None
                    and parent.name in _OWNER_TAGS
                    and attrs(parent).get("xmi:idref") == key[1]
                )
            if hit:
                text = doc.text[tag.start : tag.close_end]
                out[key].append("\n".join(line.strip() for line in text.splitlines()))
    return out


def _lines(path):
    return Counter(line.strip() for line in path.read_text(encoding="cp1252").splitlines())


def _check(out, present, absent=(), expected=None):
    """Every key in ``present`` reads as in EA's after file (or as ``expected`` gives it, for edits the probe did
    not make), every key in ``absent`` is gone, and the output differs from the before file only in those
    elements and ``tags`` containers."""
    expected = expected or {}
    keys = [*present, *absent]
    ours, ea, before = _texts(out, *keys), _texts(AFTER, *keys), _texts(BEFORE, *keys)
    for key in present:
        want = [expected[key]] if key in expected else ea[key]
        assert len(want) == 1, key
        assert ours[key] == want, key
    for key in absent:
        assert ours[key] == [], key
        if not expected:
            assert ea[key] == [], key
    allowed_added = Counter(line for key in present for text in ours[key] for line in text.split("\n"))
    allowed_removed = Counter(line for key in keys for text in before[key] for line in text.split("\n"))
    added = _lines(out) - _lines(BEFORE)
    removed = _lines(BEFORE) - _lines(out)
    assert set(added - allowed_added) <= _CONTAINER, added - allowed_added
    assert set(removed - allowed_removed) <= _CONTAINER, removed - allowed_removed


def _xrefs_line(xid, client, description, kind="element"):
    """EA's ``xrefs`` with the one ``Stereotypes`` row (text as written)."""
    return (
        f'<xrefs value="$XREFPROP=$XID={xid}$XID;$NAM=Stereotypes$NAM;$TYP={kind} property$TYP;$VIS=Public$VIS;'
        f'$PAR=0$PAR;$DES={description}$DES;$CLT={client}$CLT;$SUP=&lt;none&gt;$SUP;$ENDXREF;"/>'
    )


def _profile(name, meta):
    return [("id", name), ("id", f"{meta}_{name}")]


def test_add_mdg_stereotype_to_class(src, tmp_path):
    is_encapsulated, uri = "{501B1315-B5D3-0eb5-8DC3-913DD1B7EA62}", "{000200D0-E033-1be0-95BB-9B4DE0CF3BAA}"
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[
                _xref(ZETA_XREF, ZETA, "element", DATA_ELEMENT),
                _tag(is_encapsulated, ZETA, "isEncapsulated", "Values: true,false\r\n"),
                _tag(uri, ZETA, "URI"),
            ],
            updates=[_update(r, "t_object", ZETA, stereotype="DataElement")],
        ),
    )
    zeta = _eaid(ZETA)
    _check(
        out,
        [
            ("ext", zeta, "properties"),
            ("ext", zeta, "xrefs"),
            ("app", "NAFv4-Core:DataElement", zeta),
            ("id", _eaid(is_encapsulated)),
            ("id", _eaid(uri)),
        ],
    )
    assert reread.get("t_object", ZETA).values["attr_stereotype"] == "DataElement"
    assert reread.get("t_xref", ZETA_XREF).values["attr_description"] == DATA_ELEMENT


def test_remove_one_of_two_stereotypes(src, tmp_path):
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(updates=[_update(r, "t_xref", IDENTIFIER_XREF, description=DATA_ELEMENT)]),
    )
    identifier = _eaid(IDENTIFIER)
    # IDL::idlTypedef is still applied elsewhere: its PROFILE pair stays
    _check(
        out,
        [("ext", identifier, "xrefs"), *_profile("IDL::idlTypedef", "Class")],
        absent=[("app", "thecustomprofile:IDL__idlTypedef", identifier)],
    )
    assert reread.get("t_xref", IDENTIFIER_XREF).values["attr_description"] == DATA_ELEMENT


def test_attribute_stereotype(src, tmp_path):
    optional = "@STEREO;Name=optional;GUID={FC7F4CC1-68E8-4f97-9D0E-028A80E683D6};@ENDSTEREO;"
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[_xref(LAST_XREF, LAST, "attribute", optional)],
            updates=[_update(r, "t_attribute", LAST, stereotype="optional")],
        ),
    )
    last = _eaid(LAST)
    # F13: the Stereotypes row goes before the CustomProperties row
    _check(
        out,
        [
            ("ext", last, "stereotype"),
            ("ext", last, "xrefs"),
            ("app", "thecustomprofile:optional", last),
            *_profile("optional", "Property"),
        ],
    )
    assert reread.get("t_attribute", LAST).values["attr_stereotype"] == "optional"


def test_connector_stereotype_label(src, tmp_path):
    union = "@STEREO;Name=union;GUID={D97D5739-0B4A-4e62-B86D-C87FD97C4F73};@ENDSTEREO;"
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[_xref(OWNS_XREF, OWNS, "connector", union)],
            updates=[_update(r, "t_connector", OWNS, stereotype="union")],
        ),
    )
    owns = _eaid(OWNS)
    _check(
        out,
        [
            ("ext", owns, "properties"),
            ("ext", owns, "labels"),
            ("ext", owns, "xrefs"),
            ("app", "thecustomprofile:union", owns),
            *_profile("union", "Association"),
        ],
    )
    assert reread.get("t_connector", OWNS).values["attr_stereotype"] == "union"


def test_connector_stereotype_with_eaedit_label(src, tmp_path):
    """eaedit also stores the label as Btm_Mid_Label, which EA exports as ``extendedProperties/@conditional``
    (the fixture's other union association)."""
    union = "@STEREO;Name=union;GUID={D97D5739-0B4A-4e62-B86D-C87FD97C4F73};@ENDSTEREO;"
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[_xref(OWNS_XREF, OWNS, "connector", union)],
            updates=[_update(r, "t_connector", OWNS, stereotype="union", btm_mid_label="«union»")],
        ),
    )
    owns = _eaid(OWNS)
    expected = {("ext", owns, "extendedProperties"): '<extendedProperties conditional="«union»"/>'}
    present = [
        ("ext", owns, "properties"),
        ("ext", owns, "labels"),
        ("ext", owns, "xrefs"),
        ("ext", owns, "extendedProperties"),
        ("app", "thecustomprofile:union", owns),
    ]
    _check(out, present, expected=expected)
    assert reread.get("t_connector", OWNS).values["attr_btm_mid_label"] == "«union»"


def test_package_stereotype(src, tmp_path):
    kind, uri = "{003C79C6-FF0E-c1ff-BF8A-470CB2230D1B}", "{000200D0-E033-1be0-B40A-5C4D6BCC3605}"
    model = "@STEREO;Name=DataModel;FQName=NAFv4-Core::DataModel;@ENDSTEREO;"
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            inserts=[
                _xref(PROBE_XREF, PROBE, "element", model),
                _tag(kind, PROBE, "kind", "Values: Conceptual,Logical,Physical\r\n"),
                _tag(uri, PROBE, "URI"),
            ],
            updates=[_update(r, "t_object", PROBE, stereotype="DataModel")],
        ),
    )
    probe = _eaid(PROBE, "EAPK_")
    _check(
        out,
        [
            ("ext", probe, "properties"),
            ("ext", probe, "xrefs"),
            ("app", "NAFv4-Core:DataModel", probe),
            ("id", _eaid(kind)),
            ("id", _eaid(uri)),
        ],
    )
    assert reread.get("t_object", PROBE).values["attr_stereotype"] == "DataModel"


def test_remove_last_stereotype_of_connector(src, tmp_path):
    """Deleting the only xrefs row leaves ``<xrefs/>``; the stereotype and its label go."""
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            deletes=[Delete("t_xref", UNION_XREF)], updates=[_update(r, "t_connector", UNION, stereotype=None)]
        ),
    )
    union = _eaid(UNION)
    expected = {
        ("ext", union, "properties"): '<properties ea_type="Association" direction="Unspecified"/>',
        ("ext", union, "labels"): "<labels/>",
        ("ext", union, "xrefs"): "<xrefs/>",
    }
    _check(
        out,
        list(expected),
        absent=[("app", "thecustomprofile:union", union)],
        expected=expected,
    )
    # the other union association keeps the PROFILE pair
    assert 'xmi:id="Association_union"' in out.read_text(encoding="cp1252")
    assert reread.get("t_xref", UNION_XREF) is None
    assert reread.get("t_connector", UNION).values.get("attr_stereotype") is None


def test_remove_last_custom_stereotype_removes_profile_pair(src, tmp_path):
    out, _ = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(updates=[_update(r, "t_xref", OPTIONS_XREF, description=DATA_ELEMENT)]),
    )
    options = _eaid(OPTIONS)
    text = out.read_text(encoding="cp1252")
    assert "Name=idlMap" not in text
    xrefs = ("ext", options, "xrefs")
    _check(
        out,
        [xrefs],
        absent=[("app", "thecustomprofile:idlMap", options), *_profile("idlMap", "Class")],
        expected={xrefs: _xrefs_line(OPTIONS_XREF, OPTIONS, DATA_ELEMENT)},
    )


def test_new_qualified_stereotype_of_unloaded_profile(src, tmp_path):
    """R5: ``FQName=IDL::idlNew`` without ``xmlns:IDL`` is ``thecustomprofile:IDL__idlNew`` with
    ``__EAStereoName``, and a PROFILE pair named ``IDL::idlNew`` (as EA has for IDL::idlTypedef)."""
    typedef = "@STEREO;Name=idlTypedef;FQName=IDL::idlTypedef;@ENDSTEREO;"
    description = DATA_ELEMENT + typedef + "@STEREO;Name=idlNew;FQName=IDL::idlNew;@ENDSTEREO;"
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(updates=[_update(r, "t_xref", IDENTIFIER_XREF, description=description)]),
    )
    identifier = _eaid(IDENTIFIER)
    app = ("app", "thecustomprofile:IDL__idlNew", identifier)
    expected = {
        app: f'<thecustomprofile:IDL__idlNew base_Class="{identifier}" __EAStereoName="IDL::idlNew"/>',
        ("id", "IDL::idlNew"): "\n".join(
            [
                '<packagedElement xmi:type="uml:Stereotype" xmi:id="IDL::idlNew" name="IDL::idlNew">',
                '<ownedAttribute xmi:type="uml:Property" xmi:id="IDL::idlNew-base_Class" name="base_Class" '
                'association="Class_IDL::idlNew">',
                '<type href="http://schema.omg.org/spec/UML/2.1/Class"/>',
                "</ownedAttribute>",
                "</packagedElement>",
            ]
        ),
    }
    expected[("id", "Class_IDL::idlNew")] = "\n".join(
        [
            '<packagedElement xmi:type="uml:Extension" xmi:id="Class_IDL::idlNew" name="A_Class_IDL::idlNew" '
            'memberEnd="extension_IDL::idlNew IDL::idlNew-base_Class">',
            '<ownedEnd xmi:type="uml:ExtensionEnd" xmi:id="extension_IDL::idlNew" name="extension_IDL::idlNew" '
            'type="IDL::idlNew" isComposite="true" lower="0" upper="1" '
            'memberEnd="extension_IDL::idlNew IDL::idlNew-base_Class"/>',
            "</packagedElement>",
        ]
    )
    xrefs = ("ext", identifier, "xrefs")
    expected[xrefs] = _xrefs_line(IDENTIFIER_XREF, IDENTIFIER, description)
    _check(out, list(expected), expected=expected)
    assert reread.get("t_xref", IDENTIFIER_XREF).values["attr_description"] == description


def test_remove_stereotype_of_profile_not_embedded(src, tmp_path):
    """SysML1.4::optional is written ``<SysML:optional/>`` (the file shows the mapping); removing it removes that
    APP although SysML is not embedded."""
    out, reread = _apply(
        src,
        tmp_path,
        lambda r: ChangeSet(
            deletes=[Delete("t_xref", OPTIONAL_ONE_XREF)],
            updates=[_update(r, "t_attribute", OPTIONAL_ONE, stereotype=None)],
        ),
    )
    one = _eaid(OPTIONAL_ONE)
    expected = {("ext", one, "stereotype"): "<stereotype/>", ("ext", one, "xrefs"): "<xrefs/>"}
    _check(out, list(expected), absent=[("app", "SysML:optional", one)], expected=expected)
    assert reread.get("t_attribute", OPTIONAL_ONE).values.get("attr_stereotype") is None


@pytest.mark.parametrize(
    ("fqname", "reason"),
    [
        ("SysML1.4::optional", "profile SysML is not embedded in this export"),
        ("SysML::Block", "profile SysML is not embedded in this export"),
        ("NAFv4-Core::NoSuch", "profile NAFv4-Core in this export has no stereotype NoSuch"),
    ],
)
def test_stereotype_without_embedded_profile_refused(src, fqname, reason):
    backend = XmiBackend.for_file(src)
    records = backend.load()
    name = fqname.rpartition("::")[2]
    changes = ChangeSet(
        inserts=[_xref(LAST_XREF, LAST, "attribute", f"@STEREO;Name={name};FQName={fqname};@ENDSTEREO;")],
        updates=[_update(records, "t_attribute", LAST, stereotype=name)],
    )
    reasons = backend.check(changes)
    assert len(reasons) == 1
    assert f"t_xref {LAST_XREF}" in reasons[0] and reason in reasons[0], reasons
    before = src.read_bytes()
    with pytest.raises(XmiPatchError, match=reason):
        backend.apply(changes)
    assert src.read_bytes() == before


def test_stereotype_column_and_list_must_agree(src):
    backend = XmiBackend.for_file(src)
    records = backend.load()
    changes = ChangeSet(updates=[_update(records, "t_object", ZETA, stereotype="DataElement")])
    (reason,) = backend.check(changes)
    assert f"t_object {ZETA}" in reason and "Stereotypes" in reason


def test_stereotype_on_owner_outside_the_file_refused(src):
    backend = XmiBackend.for_file(src)
    missing = "{00000000-0000-0000-0000-000000000001}"
    (reason,) = backend.check(ChangeSet(inserts=[_xref(ZETA_XREF, missing, "element", DATA_ELEMENT)]))
    assert f"t_xref {ZETA_XREF}" in reason and "not in this export" in reason
