"""Creating, deleting and moving elements and packages with every copy EA16 writes for them (probe 4, F2, F3, F18,
F20-F22, F27-F29).

A new class, enumeration or requirement is a UML ``packagedElement`` in its package and an EXT ``element`` right after
its package's (R1); a new package is a UML ``packagedElement uml:Package`` and an EXT ``element`` built from its
t_object and t_package rows (F27). Children created in the same change set (attributes, tags, stereotypes, connector
ends, elements of a new package) are built inside the new fragments. A deleted element loses its fragments, APPs and
diagram objects (the diagram's ``seqno`` renumbered densely, F3); a moved one is cut and re-inserted in its new package
(R3). The change sets are built by hand from EA's own records (eacore tests do not import eaedit).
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

PROBE = "{6C2D8279-3CBE-4ff4-9E5E-211D1FE8EF25}"
DATA_PKG = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
# EA's new records (probe 4 run.log)
FRESH = "{32E9D5EA-185B-43ec-9465-F08A6C63E14B}"
FRESH_ENUM = "{AAFF0628-B561-4118-A477-5619E8B297D3}"
LIT_A = "{DB25B864-C20D-4c4b-8AEF-599ED3AB30E8}"
LINKS = "{8DDC7CF1-005B-4c4f-958C-91F4DAF4B828}"  # association Fresh -> Alpha
GENERALIZATION = "{6864E39F-5AC8-424b-A56A-F6A7F335F6DB}"  # Fresh -> Zeta
USES = "{B2ECD17A-F30C-4fb4-BFDC-1D73A09CB817}"  # dependency Fresh -> Alpha
FRESH_PKG = "{967F9088-2ECC-489f-9264-0AFDDC6B9856}"
IN_FRESH = "{F72D9280-CF1B-486c-811F-37B5C9C54612}"
# deleted: Children, on diagram recursion, with association Node -> Children and a Part typed by it
CHILDREN = "{FE6E7731-F42B-46db-AFFC-CBDD49D38C53}"
CHILDREN_TAGS = ("{501B1315-B5D3-0eb5-AA00-0D3A860ADAB0}", "{000200D0-E033-1be0-A57E-ACC4ED9243B1}")
CHILDREN_XREF = "{A8E4FEF8-E6DB-48cc-A2CF-9355E136C8F0}"
OTHER = "{358C4C60-E39D-444c-A5AA-C65C1B2ECC71}"  # association Node -> Children "other_children"
PART = "{E0978C47-CD85-479b-87B5-55693D91EB09}"  # Part other_children of Node, typed by Children (PDATA1)
PART_XREF = "{23E8C1BC-714D-4600-81B7-6E6310712CC0}"  # its _connectorRef property: Supplier is OTHER
# moved
REQ_1 = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"  # probe -> data
MOVER = "{921CAE5B-D59B-462f-96A2-56441F73D83B}"  # package probe -> data, holding Moved
MOVED = "{252E59A4-B6FF-46e5-92AD-CCF2C5692FA5}"
# deleted package doomed: DoomedClass with attribute d (and its isID row), tag dt and association doomedLink to Alpha
DOOMED = "{786F91D1-915C-4c33-B799-0EFD78C1E04E}"
DOOMED_CLASS = "{DEEFB965-685A-48bf-A6A4-5A722CD33027}"
DOOMED_ATTR = "{4AD30500-0222-4d4f-A61C-FECE6B34902C}"
DOOMED_XREF = "{A848977A-3C89-4be1-99F6-4ACC7362379C}"
DT = "{CC66227C-E334-435e-A266-88E7D7456C19}"
DOOMED_LINK = "{714E15F3-10C5-46a5-94DB-066FEC96B6C7}"
NEW = "{7A1B2C3D-4E5F-4a6b-8c7d-9E0F1A2B3C4D}"

_LITERAL = re.compile(r"EAID_LI(\d{6})")
_LOCALID = re.compile(r'ea_localid="(\d+)"')


def _eaid(guid, package=False):
    return ("EAPK_" if package else "EAID_") + guid.strip("{}").replace("-", "_")


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "before.xmi"
    shutil.copyfile(BEFORE, path)
    return path


@pytest.fixture(scope="module")
def ea_after():
    return read_records(open_xmi(AFTER))[0]


@pytest.fixture(scope="module")
def ea_before():
    return read_records(open_xmi(BEFORE))[0]


def _apply(src, tmp_path, changes):
    backend = XmiBackend.for_file(src)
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


def _elements(path, value, *, attr="xmi:id", tag=None):
    """The stripped lines of every element with ``attr`` = ``value`` (and name ``tag``), in document order."""
    doc = open_xmi(path)
    found = []
    for t in doc.tags:
        span = t.attrs.get(attr)
        if span is not None and doc.text[span.start : span.end] == value and (tag is None or t.name == tag):
            found.append("\n".join(line.strip() for line in doc.text[t.start : t.close_end].splitlines()))
    return found


def _element(path, value, *, attr="xmi:id", tag=None):
    found = _elements(path, value, attr=attr, tag=tag)
    assert len(found) <= 1, value
    return found[0] if found else None


def _ext(path, guid, package=False):
    return _element(path, _eaid(guid, package), attr="xmi:idref", tag="element")


def _normalised(text):
    return _LOCALID.sub('ea_localid="#"', _LITERAL.sub("EAID_LI######", text))


def _lines(path):
    return Counter(line.strip() for line in path.read_text(encoding="cp1252").splitlines())


def _only_changed(out, added=(), removed=()):
    """The output differs from the input by exactly the lines of ``added`` and ``removed`` (net of each other)."""
    got_added, got_removed = _lines(out) - _lines(BEFORE), _lines(BEFORE) - _lines(out)
    plus = Counter(line for text in added for line in text.split("\n"))
    minus = Counter(line for text in removed for line in text.split("\n"))
    assert got_added == plus - minus, got_added
    assert got_removed == minus - plus, got_removed


def _created(ea, *keys):
    """EA's records of ``keys`` (elements, packages, attributes, connectors) as inserts, with their tags and
    ``t_xref`` rows."""
    inserts = []
    for key in keys:
        for table in ("t_package", "t_object", "t_attribute", "t_connector"):
            record = ea.get(table, key)
            if record is not None:
                inserts.append(Insert(record))
    owners = {Ref(i.record.table, i.record.key) for i in inserts}
    for table, column in (("t_objectproperties", "attr_object_id"), ("t_attributetag", "attr_elementid")):
        inserts += [Insert(r) for r in ea.records(table) if r.values.get(column) in owners]
    inserts += [Insert(r) for r in ea.records("t_xref") if r.values.get("attr_client") in keys]
    return inserts


def _following(path, guid, package=False):
    """The xmi:idref of the EXT elements right after ``guid``'s, in document order."""
    doc = open_xmi(path)
    index = index_document(doc)
    me = index.ext_elements[_eaid(guid, package)]
    siblings = [t.index for t in doc.tags if t.parent == doc.tags[me].parent]
    names = []
    for i in siblings[siblings.index(me) + 1 :]:
        span = doc.tags[i].attrs["xmi:idref"]
        names.append(doc.text[span.start : span.end])
    return names


def test_create_class_and_enum_like_ea(src, tmp_path, ea_after):
    """EA's Fresh (notes, alias) with its generalization to Zeta, association ``links`` and dependency ``uses`` to
    Alpha, and FreshEnum with literal LIT_A (an ``ownedAttribute`` with no type, F18, classifier '0'), as EA made them:
    UML and EXT fragments equal EA's after export apart from localids and literal numbers (R2); the EXT elements
    follow their package's (R1)."""
    inserts = _created(ea_after, FRESH, FRESH_ENUM, LIT_A, GENERALIZATION, LINKS, USES)
    assert ea_after.get("t_attribute", LIT_A).values["attr_classifier"] == "0"  # EA's .qea has '0' (reader parity)
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=inserts))
    added = []
    for guid in (FRESH, FRESH_ENUM):
        uml = _element(out, _eaid(guid), tag="packagedElement")
        assert _normalised(uml) == _normalised(_element(AFTER, _eaid(guid), tag="packagedElement")), guid
        ext = _ext(out, guid)
        assert _normalised(ext) == _normalised(_ext(AFTER, guid)), guid
        added += [uml, ext]
    for guid, tag in ((LINKS, "packagedElement"), (USES, "packagedElement")):
        uml = _element(out, _eaid(guid), tag=tag)
        assert _normalised(uml) == _normalised(_element(AFTER, _eaid(guid), tag=tag))
        added.append(uml)
    for guid, kind in ((GENERALIZATION, "Generalization"), (LINKS, "Association"), (USES, "Dependency")):
        ext = _element(out, _eaid(guid), attr="xmi:idref", tag="connector")
        assert _normalised(ext) == _normalised(_element(AFTER, _eaid(guid), attr="xmi:idref", tag="connector"))
        entries = _elements(out, _eaid(guid), tag=kind)
        assert entries == _elements(AFTER, _eaid(guid), tag=kind)
        added += [ext, entries[1]]  # the one in Fresh is part of its EXT element
    _only_changed(out, added)
    # R2: localids continue the file's counters
    before = index_document(open_xmi(BEFORE))
    localids = [int(_LOCALID.search(_ext(out, g)).group(1)) for g in (FRESH, FRESH_ENUM)]
    assert localids == [before.max_localid["element"] + 1, before.max_localid["element"] + 2]
    # R1: right after their package's EXT element
    assert _following(out, PROBE, package=True)[:2] == [_eaid(FRESH), _eaid(FRESH_ENUM)]
    for insert in inserts:
        assert reread.get(insert.record.table, insert.record.key).values == insert.record.values


NEWBIE = "{A1B2C3D4-0000-4000-8000-000000000001}"
NEWBIE_ATTR = "{A1B2C3D4-0000-4000-8000-000000000002}"
NEWBIE_TAG = "{A1B2C3D4-0000-4000-8000-000000000003}"
NEWBIE_XREF = "{A1B2C3D4-0000-4000-8000-000000000004}"
ADDED_INT = "{3995BBE2-4EF3-42a9-93A2-F92DDFD1A1BF}"  # EA's new int attribute of Zeta


def _newbie(ea_after):
    """A new class with an attribute, a tag and the MDG stereotype NAFv4-Core::DataElement, all in one change set."""
    cls = {
        **ea_after.get("t_object", FRESH).values,
        "attr_ea_guid": NEWBIE,
        "attr_name": "Newbie",
        "attr_stereotype": "DataElement",
    }
    attribute = {
        **ea_after.get("t_attribute", ADDED_INT).values,
        "attr_ea_guid": NEWBIE_ATTR,
        "attr_object_id": Ref("t_object", NEWBIE),
    }
    tag = {
        "attr_ea_guid": NEWBIE_TAG,
        "attr_object_id": Ref("t_object", NEWBIE),
        "attr_property": "k",
        "attr_value": "v",
    }
    xref = {
        "attr_xrefid": NEWBIE_XREF,
        "attr_name": "Stereotypes",
        "attr_type": "element property",
        "attr_visibility": "Public",
        "attr_partition": "0",
        "attr_description": "@STEREO;Name=DataElement;FQName=NAFv4-Core::DataElement;@ENDSTEREO;",
        "attr_client": NEWBIE,
        "attr_supplier": "<none>",
    }
    return [
        Insert(Record("t_attribute", NEWBIE_ATTR, attribute)),
        Insert(Record("t_objectproperties", NEWBIE_TAG, tag)),
        Insert(Record("t_xref", NEWBIE_XREF, xref)),
        Insert(Record("t_object", NEWBIE, cls)),
    ]


def test_new_class_with_attribute_tag_stereotype_in_one_commit(src, tmp_path, ea_after):
    """Review Focus 1: the attribute, tag and stereotype of a class created in the same change set are built inside
    the new class's fragments (whatever the order of the inserts), and the tag's and stereotype's APPs are added."""
    inserts = _newbie(ea_after)
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=inserts))
    me = _eaid(NEWBIE)
    uml = _element(out, me, tag="packagedElement").split("\n")
    assert uml[0] == f'<packagedElement xmi:type="uml:Class" xmi:id="{me}" name="Newbie" visibility="public">'
    assert uml[1].startswith(f'<ownedAttribute xmi:type="uml:Property" xmi:id="{_eaid(NEWBIE_ATTR)}" name="added_int"')
    ext = _ext(out, NEWBIE)
    assert 'scope="public" stereotype="DataElement" isRoot="false"' in ext
    assert f'<tags>\n<tag xmi:id="{_eaid(NEWBIE_TAG)}" name="k" value="v" modelElement="{me}"/>\n</tags>' in ext
    assert f"$XID={NEWBIE_XREF}$XID;$NAM=Stereotypes$NAM;" in ext
    assert f'<attributes>\n<attribute xmi:idref="{_eaid(NEWBIE_ATTR)}" name="added_int" scope="Public">' in ext
    text = out.read_text(encoding="cp1252")
    assert f'<NAFv4-Core:DataElement base_Class="{me}"/>' in text
    assert f'<thecustomprofile:k base_Class="{me}" k="v"/>' in text
    assert 'xmi:id="Class_k"' in text  # the PROFILE pair of the new tag (F6)
    for insert in inserts:
        assert reread.get(insert.record.table, insert.record.key).values == insert.record.values


def _children_deletes(ea_before):
    """What eaedit's delete_element(Children) changes: Children, its tags, stereotype row and association, and the
    references to them cleared (the Part's PDATA1, the Part's _connectorRef Supplier)."""
    part = ea_before.get("t_object", PART).values
    supplier = ea_before.get("t_xref", PART_XREF).values["attr_supplier"]
    return ChangeSet(
        deletes=[
            Delete("t_object", CHILDREN),
            *(Delete("t_objectproperties", key) for key in CHILDREN_TAGS),
            Delete("t_xref", CHILDREN_XREF),
            Delete("t_connector", OTHER),
            *_diagram_rows(ea_before, [CHILDREN], [OTHER]),
        ],
        updates=[
            Update("t_object", PART, {"attr_pdata1": (part["attr_pdata1"], None)}),
            Update("t_xref", PART_XREF, {"attr_supplier": (supplier, "<none>")}),
        ],
    )


def _diagram_rows(ea, objects, connectors):
    """The t_diagramobjects and t_diagramlinks Deletes eaedit emits with deleted elements and connectors (R5)."""
    elements = {Ref("t_object", k) for k in objects}
    links = {Ref("t_connector", k) for k in connectors}
    return [
        *(Delete(r.table, r.key) for r in ea.records("t_diagramobjects") if r.values.get("attr_object_id") in elements),
        *(Delete(r.table, r.key) for r in ea.records("t_diagramlinks") if r.values.get("attr_connectorid") in links),
    ]


def _diagram_objects(path, name):
    """The stripped ``element`` lines (with a ``seqno``) of the diagram named ``name``."""
    text = path.read_text(encoding="cp1252")
    at = text.index(f'<properties name="{name}"')
    body = text[at : text.index("</diagram>", at)]
    return [line.strip() for line in body.splitlines() if "<element " in line and "seqno=" in line]


def test_delete_element_removes_diagram_objects(src, tmp_path, ea_before):
    """Children: its UML and EXT element, its association 358C4C60 (with Node's navigable end and ``links`` entry),
    its APPs and its diagram object and link go; diagram ``recursion``'s objects are renumbered 1..2 as in EA's export
    (F3). The Part typed by it loses its ``propertyType`` and UML ``type`` (R6: eaedit clears PDATA1; EA keeps them,
    F21), and its _connectorRef row's Supplier is rewritten in its ``xrefs``."""
    out, reread = _apply(src, tmp_path, _children_deletes(ea_before))
    children, other = _eaid(CHILDREN), _eaid(OTHER)
    for path in (out, AFTER):
        assert _element(path, children, tag="packagedElement") is None
        assert _ext(path, CHILDREN) is None
        assert _element(path, other, tag="packagedElement") is None
        assert _element(path, f"EAID_dst{other[7:]}") is None
        assert _element(path, other, attr="xmi:idref", tag="connector") is None
        assert _elements(path, other, tag="Association") == []
        assert _elements(path, children, attr="subject") == []
        assert _elements(path, other, attr="subject") == []
        assert _elements(path, children, attr="base_Class") == []
    assert _diagram_objects(out, "recursion") == _diagram_objects(AFTER, "recursion")
    # R6: the Part's references to Children are cleared
    part_uml = _element(BEFORE, _eaid(PART), tag="ownedAttribute")
    part_line = part_uml.split("\n")[0]
    assert _element(out, _eaid(PART), tag="ownedAttribute") == part_line[:-1] + "/>"
    part_ext = _ext(out, PART)
    assert '<extendedProperties tagged="0" package_name="recursion"/>' in part_ext
    assert f"$CLT={PART}$CLT;$SUP=&lt;none&gt;$SUP;" in part_ext
    old_objects, new_objects = _diagram_objects(BEFORE, "recursion"), _diagram_objects(out, "recursion")
    old_ext, new_ext = _ext(BEFORE, PART).split("\n"), part_ext.split("\n")
    _only_changed(
        out,
        added=[part_line[:-1] + "/>", *new_objects, *(line for line in new_ext if line not in old_ext)],
        removed=[
            _element(BEFORE, children, tag="packagedElement"),
            _element(BEFORE, other, tag="packagedElement"),
            _element(BEFORE, f"EAID_dst{other[7:]}"),
            part_uml,
            _ext(BEFORE, CHILDREN),
            _element(BEFORE, other, attr="xmi:idref", tag="connector"),
            _elements(BEFORE, other, tag="Association")[1],  # the one in Node; Children's goes with it
            *_elements(BEFORE, children, attr="base_Class"),
            *(line for line in old_objects if line not in new_objects),
            *_elements(BEFORE, other, attr="subject"),
            *(line for line in old_ext if line not in new_ext),
        ],
    )
    assert reread.get("t_object", CHILDREN) is None
    assert reread.get("t_object", PART).values.get("attr_pdata1") is None
    assert reread.get("t_xref", PART_XREF).values["attr_supplier"] == "<none>"


def test_delete_element_keeping_its_records_refused(src, ea_before):
    """An element's tags, stereotype rows and connectors must be deleted with it (eaedit's delete_element does)."""
    reasons = _refused(src, ChangeSet(deletes=[Delete("t_object", CHILDREN)]))
    assert any(
        f"t_object {CHILDREN}" in r and CHILDREN_TAGS[0] in r and f"t_connector {OTHER}" in r for r in reasons
    ), reasons


def _moved(ea_before, key, package, modified, table="t_object", column="attr_package_id"):
    values = ea_before.get(table, key).values
    return Update(
        table,
        key,
        {
            column: (values[column], Ref("t_package", package)),
            "attr_modifieddate": (values["attr_modifieddate"], modified),
        },
    )


def test_move_element(src, tmp_path, ea_before):
    """REQ-1 from probe to data (F22): its UML ``packagedElement`` and EXT element are cut and re-inserted in data
    (R3), with ``model/@package`` and ``package_name`` changed; its modified date (a value patch inside the moved
    element) goes with it. Both equal EA's after export."""
    out, reread = _apply(src, tmp_path, ChangeSet(updates=[_moved(ea_before, REQ_1, DATA_PKG, "2026-11-14 19:06:42")]))
    me = _eaid(REQ_1)
    assert _element(out, me, tag="packagedElement") == _element(AFTER, me, tag="packagedElement")
    assert _ext(out, REQ_1) == _ext(AFTER, REQ_1)
    index = index_document(open_xmi(out))
    assert index.uml_package_of[me] == _eaid(DATA_PKG, package=True)
    assert _following(out, DATA_PKG, package=True)[0] == me
    values = reread.get("t_object", REQ_1).values
    assert values["attr_package_id"] == Ref("t_package", DATA_PKG)
    assert values["attr_modifieddate"] == "2026-11-14 19:06:42"
    old, new = _ext(BEFORE, REQ_1).split("\n"), _ext(out, REQ_1).split("\n")
    _only_changed(out, [line for line in new if line not in old], [line for line in old if line not in new])


def test_create_package_with_class(src, tmp_path, ea_after):
    """EA's fresh_pkg (its t_package and t_object rows build one EXT element, F27) holding InFresh, created together:
    InFresh is built inside fresh_pkg's UML package, and its EXT element follows the package's."""
    inserts = _created(ea_after, FRESH_PKG, IN_FRESH)
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=inserts))
    pkg = _eaid(FRESH_PKG, package=True)
    assert _element(out, pkg, tag="packagedElement") == _element(AFTER, pkg, tag="packagedElement")
    for guid, package in ((FRESH_PKG, True), (IN_FRESH, False)):
        assert _normalised(_ext(out, guid, package)) == _normalised(_ext(AFTER, guid, package))
    before = index_document(open_xmi(BEFORE))
    assert int(_LOCALID.search(_ext(out, FRESH_PKG, True)).group(1)) == before.max_localid["package"] + 1
    assert _following(out, PROBE, package=True)[:2] == [pkg, _eaid(IN_FRESH)]
    _only_changed(out, [_element(out, pkg, tag="packagedElement"), _ext(out, FRESH_PKG, True), _ext(out, IN_FRESH)])
    for insert in inserts:
        assert reread.get(insert.record.table, insert.record.key).values == insert.record.values


def test_move_package(src, tmp_path, ea_before):
    """mover from probe to data (F28): its UML subtree and EXT element move, with ``model/@package`` and
    ``package_name``; its contents' ``package_name`` names mover itself and is unchanged."""
    changes = ChangeSet(
        updates=[
            _moved(ea_before, MOVER, DATA_PKG, "2026-11-14 19:06:43"),
            _moved(ea_before, MOVER, DATA_PKG, "2026-11-14 19:06:43", table="t_package", column="attr_parent_id"),
        ]
    )
    out, reread = _apply(src, tmp_path, changes)
    pkg = _eaid(MOVER, package=True)
    assert _element(out, pkg, tag="packagedElement") == _element(AFTER, pkg, tag="packagedElement")
    assert _ext(out, MOVER, True) == _ext(AFTER, MOVER, True)
    assert _ext(out, MOVED) == _ext(BEFORE, MOVED)
    index = index_document(open_xmi(out))
    assert index.uml_package_of[pkg] == _eaid(DATA_PKG, package=True)
    assert reread.get("t_package", MOVER).values["attr_parent_id"] == Ref("t_package", DATA_PKG)
    assert reread.get("t_object", MOVER).values["attr_package_id"] == Ref("t_package", DATA_PKG)
    old, new = _ext(BEFORE, MOVER, True).split("\n"), _ext(out, MOVER, True).split("\n")
    _only_changed(out, [line for line in new if line not in old], [line for line in old if line not in new])


def test_move_package_rows_together(src, ea_before):
    """A package's t_object Package_ID and t_package Parent_ID are one place in the file: moved together."""
    changes = ChangeSet(updates=[_moved(ea_before, MOVER, DATA_PKG, "2026-11-14 19:06:43")])
    reasons = _refused(src, changes)
    assert any(f"t_object {MOVER}" in r and "attr_parent_id" in r for r in reasons), reasons


def test_delete_package_recursive(src, tmp_path):
    """doomed with everything in it (F29): its class, the class's attribute, tag and association to Alpha, the APP
    and PROFILE stereotype ``dt``. Nothing else changes, and each is gone from EA's after export too."""
    deletes = [
        Delete("t_package", DOOMED),
        Delete("t_object", DOOMED),
        Delete("t_object", DOOMED_CLASS),
        Delete("t_attribute", DOOMED_ATTR),
        Delete("t_xref", DOOMED_XREF),
        Delete("t_objectproperties", DT),
        Delete("t_connector", DOOMED_LINK),
    ]
    out, reread = _apply(src, tmp_path, ChangeSet(deletes=deletes))
    link = _eaid(DOOMED_LINK)
    removed = [
        _element(BEFORE, _eaid(DOOMED, package=True), tag="packagedElement"),
        _element(BEFORE, link, tag="packagedElement"),
        _ext(BEFORE, DOOMED, True),
        _ext(BEFORE, DOOMED_CLASS),
        _element(BEFORE, link, attr="xmi:idref", tag="connector"),
        _elements(BEFORE, link, tag="Association")[1],  # Alpha's; DoomedClass's goes with it
        *_elements(BEFORE, _eaid(DOOMED_CLASS), attr="base_Class"),
        _element(BEFORE, "dt"),
        _element(BEFORE, "Class_dt"),
    ]
    for text in removed:
        assert text not in AFTER.read_text(encoding="cp1252").replace("\t", "")
    _only_changed(out, removed=removed)
    for table, key in ((d.table, d.key) for d in deletes):
        assert reread.get(table, key) is None


def test_delete_package_keeping_its_contents_refused(src):
    reasons = _refused(src, ChangeSet(deletes=[Delete("t_package", DOOMED), Delete("t_object", DOOMED)]))
    assert any(f"t_object {DOOMED_CLASS}" in r for r in reasons), reasons


NODE = "{C0F3176B-313D-41e8-A244-109CDAF87EEB}"  # class in recursion owning three Parts
NOTE = "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}"  # Note in package data


def _cascade(ea, objects):
    """What eaedit's cascade deletes with ``objects`` (and the elements nested under them): their attributes, tags,
    ``t_xref`` rows and connectors, with the connectors' tags."""
    objects = set(objects)
    objects |= {
        r.key for r in ea.records("t_object") if r.values.get("attr_parentid") in {Ref("t_object", k) for k in objects}
    }
    refs = {Ref("t_object", k) for k in objects}
    deletes = [Delete("t_object", k) for k in objects]
    attributes = [r.key for r in ea.records("t_attribute") if r.values.get("attr_object_id") in refs]
    connectors = [
        r.key
        for r in ea.records("t_connector")
        if refs & {r.values.get("attr_start_object_id"), r.values.get("attr_end_object_id")}
    ]
    deletes += [Delete("t_attribute", k) for k in attributes] + [Delete("t_connector", k) for k in connectors]
    owners = refs | {Ref("t_attribute", k) for k in attributes} | {Ref("t_connector", k) for k in connectors}
    for table, column in (
        ("t_objectproperties", "attr_object_id"),
        ("t_attributetag", "attr_elementid"),
        ("t_connectortag", "attr_elementid"),
    ):
        deletes += [Delete(table, r.key) for r in ea.records(table) if r.values.get(column) in owners]
    guids = objects | set(attributes) | set(connectors)
    deletes += [Delete("t_xref", r.key) for r in ea.records("t_xref") if r.values.get("attr_client") in guids]
    return deletes + _diagram_rows(ea, objects, connectors)


def test_part_deleted_with_its_owner(src, tmp_path, ea_before):
    """R7: Node with its Parts (nested through attr_parentid): their EXT elements and Node's whole UML class go."""
    deletes = _cascade(ea_before, [NODE])
    assert Delete("t_object", PART) in deletes
    out, reread = _apply(src, tmp_path, ChangeSet(deletes=deletes))
    assert _ext(out, PART) is None and _element(out, _eaid(PART)) is None
    assert reread.get("t_object", NODE) is None and reread.get("t_object", PART) is None


def test_part_deleted_alone_refused(src, ea_before):
    """A Part alone would leave its owner's UML class without its ``ownedAttribute``: EA was not seen doing that."""
    reasons = _refused(src, ChangeSet(deletes=_cascade(ea_before, [PART])))
    assert any(f"t_object {PART}" in r and f"without its owner t_object {NODE}" in r for r in reasons), reasons
    assert all("not observed in EA" in r for r in reasons if f"t_object {PART}" in r), reasons


def test_note_deleted_alone_refused(src, ea_before):
    """A Note is deleted only with its package (R7, decision 7); alone it is refused naming it and its package."""
    reasons = _refused(src, ChangeSet(deletes=_cascade(ea_before, [NOTE])))
    assert reasons == [
        f"cannot delete t_object {NOTE} from XMI: deleting a Note without its package t_package {DATA_PKG} is not "
        "observed in EA"
    ]


def test_note_deleted_with_its_package_passes_that_check(src, ea_before):
    """With its package deleted the Note's own check passes (no fixture package holding a Note can be deleted: each
    holds diagrams, stage 5, which refuses the package itself)."""
    objects = [
        r.key for r in ea_before.records("t_object") if r.values.get("attr_package_id") == Ref("t_package", DATA_PKG)
    ]
    deletes = [Delete("t_package", DATA_PKG), *_cascade(ea_before, [DATA_PKG, *objects])]
    reasons = _refused(src, ChangeSet(deletes=deletes))
    assert any("holds 1 diagram(s)" in r or "diagram(s)" in r for r in reasons), reasons
    assert not any("without its package" in r for r in reasons), reasons


def test_unsupported_element_kind_refused(src, ea_after):
    values = {**ea_after.get("t_object", FRESH).values, "attr_ea_guid": NEW, "attr_object_type": "Activity"}
    reasons = _refused(src, ChangeSet(inserts=[Insert(Record("t_object", NEW, values))]))
    assert reasons == [f"cannot insert t_object {NEW} into XMI: a t_object of type Activity is not observed in EA"]


def test_column_without_place_in_xmi(src, tmp_path, ea_after):
    """R8: a column the export cannot hold (``attr_effort``, ``attr_diagram_id``, a class's PDATA4 …) is accepted
    only with the value EA itself stores for its new elements (probe4-after.qea), and is not read back; any other
    value is refused naming it."""
    values = {**ea_after.get("t_object", FRESH).values}
    defaults = {**values, "attr_effort": 0, "attr_diagram_id": 0, "attr_classifier": 0, "attr_pdata4": "0"}
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=[Insert(Record("t_object", FRESH, defaults))]))
    assert reread.get("t_object", FRESH).values == values
    reasons = _refused(src, ChangeSet(inserts=[Insert(Record("t_object", FRESH, {**values, "attr_effort": 5}))]))
    assert len(reasons) == 1 and "attr_effort" in reasons[0], reasons


def test_enumeration_writes_no_is_active(src, tmp_path, ea_after):
    """EA writes no ``isActive`` for an enumeration (F20) though its .qea holds 0: eaedit's 0 is accepted unwritten."""
    values = {**ea_after.get("t_object", FRESH_ENUM).values, "attr_isactive": 0}
    out, _ = _apply(src, tmp_path, ChangeSet(inserts=[Insert(Record("t_object", FRESH_ENUM, values))]))
    assert "isActive" not in _ext(out, FRESH_ENUM)
