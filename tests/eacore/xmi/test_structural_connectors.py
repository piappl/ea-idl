"""Adding, deleting and reconnecting connectors with every copy EA16 writes for them (probe 4, F3, F4, F23-F26).

An association is a UML ``packagedElement`` in its target's package (a navigable target end is an ``ownedAttribute``
of the source class), a generalization a UML child of the source, a dependency a ``packagedElement`` in the source's
package and a NoteLink an ``annotatedElement`` of the note's ``ownedComment``; each also has an EXT ``connector`` and
a ``links`` entry in both end elements. A deleted connector loses all of them and its diagram links (R4); a
reconnected one changes its end's UML type, EXT end and ``links`` entry, and loses the diagram links whose new end is
not on the diagram (F4). EA's after export made its connectors from the new class Fresh: their fragments are
compared with Fresh's id, name and localid replaced by an existing class's (``test_structural_elements`` creates
Fresh with them). The change sets are built by hand from EA's own records (eacore tests do not import eaedit).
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

FRESH = "{32E9D5EA-185B-43ec-9465-F08A6C63E14B}"  # EA's new class: source of its new connectors
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
LINKS = "{8DDC7CF1-005B-4c4f-958C-91F4DAF4B828}"  # association Fresh -> Alpha, src/dst, 1 / 0..*
GENERALIZATION = "{6864E39F-5AC8-424b-A56A-F6A7F335F6DB}"  # Fresh -> Zeta
USES = "{B2ECD17A-F30C-4fb4-BFDC-1D73A09CB817}"  # dependency Fresh -> Alpha
NODE = "{C0F3176B-313D-41e8-A244-109CDAF87EEB}"  # package recursion
IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"  # package types, on diagram recursion
NAME = "{C80FCE8A-8284-4170-8861-36ECC06D8915}"  # package types, not on recursion
CHILDREN = "{FE6E7731-F42B-46db-AFFC-CBDD49D38C53}"  # on recursion
SELF = "{73C21C82-3D34-46f5-A7E4-4130E050BE84}"  # Node -> Node, navigable target, on recursion
NODE_ID = "{8A0299CF-0289-42f6-984A-BCD72B6581B9}"  # Node -> Identifier "id", navigable target, on recursion
OTHER = "{358C4C60-E39D-444c-A5AA-C65C1B2ECC71}"  # Node -> Children, navigable target, on recursion
NOTE = "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}"  # Note in package data, linked to Measurement
NOTE_LINK = "{925CE61D-8292-402a-BA5D-1E0A23255954}"  # Measurement -> NOTE
STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"  # package data
NEW = "{7A1B2C3D-4E5F-4a6b-8c7d-9E0F1A2B3C4D}"
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # association Alpha -> Zeta, Zeta's only connector
UNION = "{37FA5808-2CA4-4cec-8582-FBB736A9F645}"  # association stereotyped union, one of two
UNION_XREF = "{AE6FCC89-7B99-46ac-A68C-362D06B8FCA4}"

_LITERAL = re.compile(r"EAID_LI(\d{6})")
_LOCALID = re.compile(r'ea_localid="(\d+)"')


def _eaid(guid):
    return "EAID_" + guid.strip("{}").replace("-", "_")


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


def _normalised(text):
    return _LOCALID.sub('ea_localid="#"', _LITERAL.sub("EAID_LI######", text))


def _lines(path):
    return Counter(line.strip() for line in path.read_text(encoding="cp1252").splitlines())


def _diff(out):
    return _lines(out) - _lines(BEFORE), _lines(BEFORE) - _lines(out)


def _only_changed(out, added=(), removed=()):
    got_added, got_removed = _diff(out)
    assert got_added == Counter(line for text in added for line in text.split("\n")), got_added
    assert got_removed == Counter(line for text in removed for line in text.split("\n")), got_removed


def _from_fresh(text, guid, name):
    """EA's text for Fresh's connector with Fresh's id and name replaced by another class's."""
    return text.replace(_eaid(FRESH), _eaid(guid)).replace('name="Fresh"', f'name="{name}"')


def _as_new(ea_records, key, **changes):
    values = {**ea_records.get("t_connector", key).values, **changes}
    return Insert(Record("t_connector", values["attr_ea_guid"], values))


def test_add_association_like_ea(src, tmp_path, ea_after):
    """Zeta -> Alpha "links" (roles src/dst, 1 / 0..*), EA's values and GUID with Fresh replaced by Zeta: the UML
    association in Alpha's package with literal ids continuing the file's counter (R2), the EXT connector with a new
    localid, and a ``links`` entry in Zeta and in Alpha."""
    insert = _as_new(ea_after, LINKS, attr_start_object_id=Ref("t_object", ZETA))
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=[insert]))
    links = _eaid(LINKS)
    ours_uml, ea_uml = _element(out, links, tag="packagedElement"), _element(AFTER, links, tag="packagedElement")
    assert _normalised(ours_uml) == _normalised(_from_fresh(ea_uml, ZETA, "Zeta"))
    ours_ext = _element(out, links, attr="xmi:idref", tag="connector")
    assert _normalised(ours_ext) == _normalised(
        _from_fresh(_element(AFTER, links, attr="xmi:idref", tag="connector"), ZETA, "Zeta")
    )
    entry = _from_fresh(_elements(AFTER, links, tag="Association")[0], ZETA, "Zeta")
    assert _elements(out, links, tag="Association") == [entry, entry]
    # the association sits in Alpha's package (F23)
    doc = open_xmi(out)
    index = index_document(doc)
    assert index.uml_package_of[links] == index.uml_package_of[_eaid(ALPHA)]
    # R2: literal ids continue the file's counter in document order; the localids are the file's
    before = index_document(open_xmi(BEFORE))
    assert [int(n) for n in _LITERAL.findall(ours_uml)] == [before.max_literal + i for i in range(1, 5)]
    localids = [int(n) for n in _LOCALID.findall(ours_ext)]
    zeta_ext = _element(BEFORE, _eaid(ZETA), attr="xmi:idref", tag="element")
    alpha_ext = _element(BEFORE, _eaid(ALPHA), attr="xmi:idref", tag="element")
    assert localids == [
        int(_LOCALID.search(zeta_ext).group(1)),
        int(_LOCALID.search(alpha_ext).group(1)),
        before.max_localid["connector"] + 1,
    ]
    _only_changed(out, [ours_uml, ours_ext, entry, entry])
    assert reread.get("t_connector", LINKS).values == insert.record.values


def test_add_association_labels_target_role(src, tmp_path, ea_after):
    """eaedit's new association has no Top_End_Label (nor has EA's own in its repository): EA's export labels the
    target end with its role, ``rt="+dst"``, which re-reads as attr_top_end_label. Written the same; accepted."""
    insert = _as_new(ea_after, LINKS, attr_start_object_id=Ref("t_object", ZETA), attr_top_end_label=None)
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=[insert]))
    ext = _element(out, _eaid(LINKS), attr="xmi:idref", tag="connector")
    assert '<labels lb="1" lt="+src" mt="links" rb="0..*" rt="+dst"/>' in ext
    assert reread.get("t_connector", LINKS).values["attr_top_end_label"] == "+dst"


def test_add_navigable_association(src, tmp_path, ea_before):
    """eaedit's default association has a navigable target: EA writes that end as an ``ownedAttribute`` of the
    source class, as for Node -> Identifier "id" (``uml_association`` checks the builders byte for byte)."""
    insert = _as_new(
        ea_before, NODE_ID, attr_ea_guid=NEW, attr_start_object_id=Ref("t_object", ZETA),
        attr_end_object_id=Ref("t_object", ALPHA), attr_destrole="alpha", attr_top_end_label="+alpha",
    )  # fmt: skip
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=[insert]))
    new, old = _eaid(NEW), _eaid(NODE_ID)
    end = _element(out, f"EAID_dst{new[7:]}", tag="ownedAttribute")
    expected = _element(BEFORE, f"EAID_dst{old[7:]}", tag="ownedAttribute")
    expected = expected.replace(old, new).replace(old[7:], new[7:]).replace('name="id"', 'name="alpha"')
    assert end == expected.replace(_eaid(IDENTIFIER), _eaid(ALPHA))
    association = _element(out, new, tag="packagedElement")
    expected = _element(BEFORE, old, tag="packagedElement").replace(old, new).replace(old[7:], new[7:])
    assert association == expected.replace(_eaid(NODE), _eaid(ZETA))
    zeta_uml = _element(out, _eaid(ZETA), tag="packagedElement")
    assert end in zeta_uml  # Zeta was <packagedElement …/>: it opens to hold the end
    assert reread.get("t_connector", NEW).values == insert.record.values


def test_add_generalization_and_dependency(src, tmp_path, ea_after):
    """EA's Fresh -> Zeta generalization from Alpha instead (a UML child of Alpha, F24) and its Fresh -> Alpha
    dependency "uses" from Zeta instead (a ``packagedElement`` in Zeta's package)."""
    general = _as_new(ea_after, GENERALIZATION, attr_start_object_id=Ref("t_object", ALPHA))
    uses = _as_new(ea_after, USES, attr_start_object_id=Ref("t_object", ZETA))
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=[general, uses]))
    added = []
    for key, guid, name, tag in (
        (GENERALIZATION, ALPHA, "Alpha", "generalization"),
        (USES, ZETA, "Zeta", "packagedElement"),
    ):
        own = _eaid(key)
        uml = _element(out, own, tag=tag)
        assert uml == _from_fresh(_element(AFTER, own, tag=tag), guid, name)
        ext = _element(out, own, attr="xmi:idref", tag="connector")
        expected = _from_fresh(_element(AFTER, own, attr="xmi:idref", tag="connector"), guid, name)
        assert _normalised(ext) == _normalised(expected)
        kind = "Generalization" if key == GENERALIZATION else "Dependency"
        entries = _elements(out, own, tag=kind)
        assert entries == [_from_fresh(_elements(AFTER, own, tag=kind)[0], guid, name)] * 2
        added += [uml, ext, *entries]
        assert reread.get("t_connector", key).values == {
            **ea_after.get("t_connector", key).values,
            "attr_start_object_id": Ref("t_object", guid),
        }
    index = index_document(open_xmi(out))
    general_parent = open_xmi(out).tags[index.uml[_eaid(GENERALIZATION)]].parent
    assert general_parent == index.uml[_eaid(ALPHA)]
    assert index.uml_package_of[_eaid(USES)] == index.uml_package_of[_eaid(ZETA)]
    # Alpha's UML class gains the generalization line only: its other lines are unchanged
    _only_changed(out, added)


def test_link_note(src, tmp_path, ea_before):
    """An existing note in package data linked to Store (eaedit's link_note: Store -> note): an ``annotatedElement``
    of the note's ``ownedComment`` (F24), an EXT connector like the note's existing NoteLink, ``links`` entries.
    EA was observed linking a new note only; this follows F24."""
    insert = _as_new(ea_before, NOTE_LINK, attr_ea_guid=NEW, attr_start_object_id=Ref("t_object", STORE))
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=[insert]))
    comment = _element(out, _eaid(NOTE), tag="ownedComment").split("\n")
    assert comment[1:] == [
        f'<annotatedElement xmi:idref="{_eaid("{360F4F18-9BCE-4efe-A337-2958FE3DCA3C}")}"/>',
        f'<annotatedElement xmi:idref="{_eaid(STORE)}"/>',
        "</ownedComment>",
    ]
    ext = _element(out, _eaid(NEW), attr="xmi:idref", tag="connector")
    existing = _element(BEFORE, _eaid(NOTE_LINK), attr="xmi:idref", tag="connector")
    measurement = '<source xmi:idref="EAID_360F4F18_9BCE_4efe_A337_2958FE3DCA3C">\n<model ea_localid="38" type="Class" '
    measurement += 'name="Measurement"/>'
    store = f'<source xmi:idref="{_eaid(STORE)}">\n<model ea_localid="57" type="Class" name="Store"/>'
    expected = existing.replace(_eaid(NOTE_LINK), _eaid(NEW)).replace(measurement, store)
    assert _normalised(ext) == _normalised(expected)
    entry = f'<NoteLink xmi:id="{_eaid(NEW)}" start="{_eaid(STORE)}" end="{_eaid(NOTE)}"/>'
    assert _elements(out, _eaid(NEW), tag="NoteLink") == [entry, entry]
    _only_changed(out, [comment[2], ext, entry, entry])
    assert reread.get("t_connector", NEW).values == insert.record.values


def _link_deletes(records, connector):
    """The t_diagramlinks Deletes eaedit's delete_connector emits with the connector (R5)."""
    ref = Ref("t_connector", connector)
    return [
        Delete(r.table, r.key) for r in records.records("t_diagramlinks") if r.values.get("attr_connectorid") == ref
    ]


def test_delete_connector_removes_links_and_diagram_link(src, tmp_path, ea_before):
    """Node's self-association: its UML association and navigable end (an ownedAttribute of Node), its EXT
    connector, both ``links`` entries (in Node, twice) and its link on diagram ``recursion`` go (F25, R4). A link has
    no ``seqno``: the diagram's objects keep theirs (F3)."""
    own = _eaid(SELF)
    removed = [
        _element(BEFORE, own, tag="packagedElement"),
        _element(BEFORE, f"EAID_dst{own[7:]}", tag="ownedAttribute"),
        _element(BEFORE, own, attr="xmi:idref", tag="connector"),
        *_elements(BEFORE, own, tag="Association"),
        _element(BEFORE, own, attr="subject"),
    ]
    assert all(removed) and len(removed) == 6 and "seqno" not in removed[-1]
    links = _link_deletes(ea_before, SELF)
    assert len(links) == 1
    out, reread = _apply(src, tmp_path, ChangeSet(deletes=[Delete("t_connector", SELF), *links]))
    for path in (out, AFTER):
        assert _elements(path, own) == [] and _elements(path, own, attr="xmi:idref") == []
        assert _elements(path, own, attr="subject") == []
    _only_changed(out, [], removed)
    assert reread.get("t_connector", SELF) is None


def test_delete_connector_with_stereotype(src, tmp_path, ea_before):
    """A union association: eaedit's delete_connector also deletes its t_xref rows (and tags) and diagram links. Its
    APP goes; the PROFILE stereotype stays, the other union association still applies it."""
    deletes = [Delete("t_connector", UNION), Delete("t_xref", UNION_XREF), *_link_deletes(ea_before, UNION)]
    out, reread = _apply(src, tmp_path, ChangeSet(deletes=deletes))
    own = _eaid(UNION)
    removed = [_element(BEFORE, own, attr="base_Association")]
    assert removed[0].startswith("<thecustomprofile:union ")
    assert _elements(out, own) == [] and _elements(out, own, attr="xmi:idref") == []
    assert _elements(out, own, attr="base_Association") == []
    assert _element(out, "union", tag="packagedElement") is not None
    assert reread.get("t_connector", UNION) is None and reread.get("t_xref", UNION_XREF) is None


def test_delete_connector_keeps_its_diagram_link_refused(src):
    """R5: the t_diagramlinks rows are the source of truth; a link the change set keeps is named."""
    reasons = _refused(src, ChangeSet(deletes=[Delete("t_connector", SELF)]))
    assert any("t_diagramlinks" in r and SELF in r and "must be deleted with it" in r for r in reasons), reasons


def test_delete_connector_keeps_its_xref_refused(src):
    reasons = _refused(src, ChangeSet(deletes=[Delete("t_connector", UNION)]))
    assert any(f"t_xref {UNION_XREF}" in r and "must be deleted with it" in r for r in reasons), reasons


def _reconnect(records, key, **ends):
    """eaedit's reconnect: the connector's ends, and its diagram links as rows (R5): a link whose new end is not on
    its diagram is deleted (F4), one that stays names the new end's diagram object as its SOID/EOID."""
    old = records.get("t_connector", key).values
    changes = {}
    for column, guid in ends.items():
        changes[f"attr_{column}_object_id"] = (old[f"attr_{column}_object_id"], Ref("t_object", guid))
    rows = _link_rows(records, key, ends)
    return ChangeSet(updates=[Update("t_connector", key, changes), *rows.updates], deletes=rows.deletes)


def _link_rows(records, key, ends):
    deletes, updates = [], []
    for link in records.records("t_diagramlinks"):
        if link.values.get("attr_connectorid") != Ref("t_connector", key):
            continue
        style = link.values.get("attr_style") or ""
        for column, guid in ends.items():
            shown = [
                o
                for o in records.records("t_diagramobjects")
                if o.values["attr_diagram_id"] == link.values["attr_diagramid"]
                and o.values["attr_object_id"] == Ref("t_object", guid)
            ]
            if not shown:
                style = None
                break
            duid = re.search(r"DUID=([^;]*)", shown[0].values["attr_objectstyle"]).group(1)
            name = "SOID" if column == "start" else "EOID"
            style = re.sub(rf"(?<![A-Za-z]){name}=[^;]*", f"{name}={duid}", style)
        if style is None:
            deletes.append(Delete(link.table, link.key))
        elif style != link.values.get("attr_style"):
            updates.append(Update(link.table, link.key, {"attr_style": (link.values.get("attr_style"), style)}))
    return ChangeSet(deletes=deletes, updates=updates)


def test_reconnect_target(src, tmp_path, ea_before):
    """Node -> Identifier "id" to Name (F26): the navigable end's UML type, the EXT target and its model, the
    ``links`` entry moves from Identifier to Name, and Node's is rewritten. Name is not on ``recursion``: the link
    goes (F4). The association stays in package types, Name's too."""
    out, reread = _apply(src, tmp_path, _reconnect(ea_before, NODE_ID, end=NAME))
    own = _eaid(NODE_ID)
    end = _element(out, f"EAID_dst{own[7:]}", tag="ownedAttribute")
    assert end == _element(AFTER, f"EAID_dst{own[7:]}", tag="ownedAttribute")
    assert _element(out, own, tag="packagedElement") == _element(AFTER, own, tag="packagedElement")
    ext = _element(out, own, attr="xmi:idref", tag="connector")
    assert _normalised(ext) == _normalised(_element(AFTER, own, attr="xmi:idref", tag="connector"))
    ea_entries = _elements(AFTER, own, tag="Association")
    assert _elements(out, own, tag="Association") == ea_entries
    assert _elements(out, own, attr="subject") == [] == _elements(AFTER, own, attr="subject")
    # the entry moved: Identifier's is gone, Name's is new (EA sorts the links; we append)
    text = out.read_text(encoding="cp1252")
    name_ext = text[text.index(f'<element xmi:idref="{_eaid(NAME)}"') :]
    assert ea_entries[0] in name_ext[: name_ext.index("</element>")]
    identifier_ext = text[text.index(f'<element xmi:idref="{_eaid(IDENTIFIER)}"') :]
    assert own not in identifier_ext[: identifier_ext.index("</element>")]
    added, removed = _diff(out)
    assert set(added) <= {line for text in (end, ext, *ea_entries) for line in text.split("\n")}
    assert sum(removed.values()) == sum(added.values()) + 1  # the diagram link
    assert reread.get("t_connector", NODE_ID).values["attr_end_object_id"] == Ref("t_object", NAME)


def test_reconnect_target_to_another_package_moves_the_association(src, tmp_path, ea_before):
    """Node -> Identifier (package types) to Alpha (package probe): the association moves to probe (R3), with its
    end's type there; Node's navigable end is retyped in place."""
    out, reread = _apply(src, tmp_path, _reconnect(ea_before, NODE_ID, end=ALPHA))
    own = _eaid(NODE_ID)
    index = index_document(open_xmi(out))
    assert index.uml_package_of[own] == index.uml_package_of[_eaid(ALPHA)]
    association = _element(out, own, tag="packagedElement")
    assert association == _element(BEFORE, own, tag="packagedElement")  # the end in it is the source's
    end = _element(out, f"EAID_dst{own[7:]}", tag="ownedAttribute")
    assert end == _element(BEFORE, f"EAID_dst{own[7:]}", tag="ownedAttribute").replace(_eaid(IDENTIFIER), _eaid(ALPHA))
    assert reread.get("t_connector", NODE_ID).values["attr_end_object_id"] == Ref("t_object", ALPHA)


def test_reconnect_source_moves_the_navigable_end(src, tmp_path, ea_before):
    """Node -> Identifier from Zeta instead: the navigable target end is an ownedAttribute of the source class, so
    it moves from Node to Zeta; the source ownedEnd is retyped; Zeta is not on ``recursion``."""
    out, reread = _apply(src, tmp_path, _reconnect(ea_before, NODE_ID, start=ZETA))
    own = _eaid(NODE_ID)
    end = _element(BEFORE, f"EAID_dst{own[7:]}", tag="ownedAttribute")
    assert end in _element(out, _eaid(ZETA), tag="packagedElement")
    assert end not in _element(out, _eaid(NODE), tag="packagedElement")
    association = _element(out, own, tag="packagedElement")
    assert association == _element(BEFORE, own, tag="packagedElement").replace(_eaid(NODE), _eaid(ZETA))
    assert _elements(out, own, attr="subject") == []
    assert reread.get("t_connector", NODE_ID).values["attr_start_object_id"] == Ref("t_object", ZETA)


def test_reconnect_on_the_diagram_keeps_the_link(src, tmp_path, ea_before):
    """Node -> Children to Identifier, both on ``recursion``: the link stays and names Identifier's diagram object
    (its DUID) as its end."""
    out, _ = _apply(src, tmp_path, _reconnect(ea_before, OTHER, end=IDENTIFIER))
    link = _element(out, _eaid(OTHER), attr="subject")
    assert link == _element(BEFORE, _eaid(OTHER), attr="subject").replace("EOID=4A73094F;", "EOID=DF5F5AE4;")


def test_unsupported_connector_kind_refused(src, ea_after):
    insert = _as_new(ea_after, USES, attr_start_object_id=Ref("t_object", ZETA), attr_connector_type="Realisation")
    (reason,) = _refused(src, ChangeSet(inserts=[insert]))
    assert f"cannot insert t_connector {USES} into XMI" in reason and "Realisation" in reason, reason


def test_connector_to_inserted_element_is_built_into_it(src, tmp_path, ea_after):
    """A connector whose source is created in the same change set: its ``links`` entry and generalization are built
    into the new element's fragments (Task 7; ``test_structural_elements`` compares EA's whole Fresh)."""
    fresh = Insert(ea_after.get("t_object", FRESH))
    out, reread = _apply(src, tmp_path, ChangeSet(inserts=[_as_new(ea_after, GENERALIZATION), fresh]))
    fresh_ext = _element(out, _eaid(FRESH), attr="xmi:idref", tag="element")
    assert _elements(out, _eaid(GENERALIZATION), tag="Generalization")[0] in fresh_ext
    assert _element(out, _eaid(GENERALIZATION), tag="generalization") in _element(
        out, _eaid(FRESH), tag="packagedElement"
    )
    assert reread.get("t_connector", GENERALIZATION).values == ea_after.get("t_connector", GENERALIZATION).values


MID = "{06207E99-C2A1-4789-B474-745918A41194}"  # class in probe without connectors: no <links>


def test_first_link_opens_links_and_last_removes_it(src, tmp_path, ea_after, ea_before):
    """EA writes no ``<links/>``: Mid (no connectors) gains a ``links`` element as its EXT element's last child (a
    generalization Mid -> Alpha), as EA's new class Fresh has; Zeta, whose only connector owns is deleted, loses its
    ``links``."""
    general = _as_new(
        ea_after, GENERALIZATION, attr_start_object_id=Ref("t_object", MID), attr_end_object_id=Ref("t_object", ALPHA)
    )
    out, _ = _apply(src, tmp_path, ChangeSet(inserts=[general], deletes=[Delete("t_connector", OWNS)]))
    text = out.read_text(encoding="cp1252")

    def ext(guid):
        at = text.index(f'<element xmi:idref="{_eaid(guid)}"')
        return text[at : text.index("\n\t\t\t</element>", at)]

    entry = _from_fresh(_elements(AFTER, _eaid(GENERALIZATION), tag="Generalization")[0], MID, "Mid")
    entry = entry.replace(_eaid(ZETA), _eaid(ALPHA))
    assert ext(MID).endswith(f"/>\n\t\t\t\t<links>\n\t\t\t\t\t{entry}\n\t\t\t\t</links>")
    assert "<links" not in ext(ZETA)
    assert ext(ZETA).endswith("<extendedProperties " + ext(ZETA).split("<extendedProperties ")[1])


def test_reconnect_in_two_updates_planned_once(src, tmp_path, ea_before):
    old = ea_before.get("t_connector", NODE_ID).values
    updates = [
        Update("t_connector", NODE_ID, {"attr_start_object_id": (old["attr_start_object_id"], Ref("t_object", ZETA))}),
        Update("t_connector", NODE_ID, {"attr_end_object_id": (old["attr_end_object_id"], Ref("t_object", NAME))}),
    ]
    rows = _link_rows(ea_before, NODE_ID, {"start": ZETA, "end": NAME})
    assert len(rows.deletes) == 1
    _, reread = _apply(src, tmp_path, ChangeSet(updates=updates + rows.updates, deletes=rows.deletes))
    values = reread.get("t_connector", NODE_ID).values
    assert values["attr_start_object_id"] == Ref("t_object", ZETA)
    assert values["attr_end_object_id"] == Ref("t_object", NAME)


def test_column_the_export_cannot_hold_refused_unless_default(src, tmp_path, ea_after):
    """EA's XMI has no place for a connector's Bold, edges, Target2, diagram or sequence points: eaedit's default 0
    is accepted (the re-read leaves them out), any other value is refused naming the column."""
    zero = _as_new(ea_after, LINKS, attr_start_object_id=Ref("t_object", ZETA), attr_isbold=0, attr_diagramid=0)
    _apply(src, tmp_path, ChangeSet(inserts=[zero]))
    bold = _as_new(ea_after, LINKS, attr_start_object_id=Ref("t_object", ZETA), attr_isbold=1)
    (reason,) = _refused(src, ChangeSet(inserts=[bold]))
    assert "attr_isbold" in reason and "only 0" in reason, reason


def test_end_in_no_uml_package_refused(ea_after):
    """A dependency goes in its source's UML package: a source in none is refused, not looked up under ''."""
    from eacore.xmi.structure import plan_structure

    doc = open_xmi(BEFORE)
    index = index_document(doc)
    index.uml[""] = index.uml[index.uml_package_of.pop(_eaid(ZETA))]  # an id-less package must not be found
    records = read_records(doc)[0]
    uses = _as_new(ea_after, USES, attr_start_object_id=Ref("t_object", ZETA))
    plan = plan_structure(doc, index, records, ChangeSet(inserts=[uses]), doc.encoding)
    assert any(f"{_eaid(ZETA)} is in no UML package" in r for r in plan.refusals), plan.refusals


def test_index_skips_entries_without_ids():
    """An EXT element, connector or links entry without an id is not indexed under ''."""
    text = BEFORE.read_text(encoding="cp1252")
    zeta, owns = _eaid(ZETA), _eaid(OWNS)
    text = text.replace(f'<element xmi:idref="{zeta}"', "<element", 1)
    text = text.replace(f'<connector xmi:idref="{owns}"', "<connector", 1)
    text = text.replace(f'<Association xmi:id="{owns}"', "<Association", 1)
    from types import SimpleNamespace

    from eacore.xmi.scan import scan_tags

    index = index_document(SimpleNamespace(text=text, tags=scan_tags(text)))
    assert "" not in index.ext_elements and "" not in index.ext_connectors and "" not in index.links
    assert zeta not in index.ext_elements and owns not in index.ext_connectors
    assert len(index.links[owns]) == 1
