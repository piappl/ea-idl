"""Adding, deleting and switching tagged values with their profile copies, as EA16 writes them (probe 4).

Each test applies one group of the probe's tag edits to EA's "before" export and compares every element it
touched with EA's own "after" export, by element text with indentation ignored: the EXT ``tag``, the profile
application (APP) in ``uml:Model`` and the ``thecustomprofile`` stereotype/extension pair (PROFILE). Nothing
else may change but the ``tags`` container opening or collapsing. The change sets are built the way an eaedit
``Session`` builds them (eacore tests do not import eaedit): a new tag is a record of its owner Ref, name, value,
notes and GUID; the GUIDs are EA's, from the probe's run log.
"""

import shutil
from collections import Counter
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet, Delete, Insert, Update
from eacore.records import Record, Ref
from eacore.xmi import structure
from eacore.xmi.codec import decode_attr
from eacore.xmi.document import open_xmi

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe4-before.xmi"
AFTER = DATA / "nafv4-probe4-after.xmi"

ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
SECOND = "{0B8380EF-9ABB-4ba6-B657-27D39107F602}"  # attribute aa_second of Alpha
LIMIT = "{84F30D97-157E-44a5-A3BB-5996D97693A6}"  # attribute limit of Alpha, with tag unit
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # association Alpha -> Zeta
IMPLEMENTS = "{F610F724-B54B-493b-B763-ED4BD6079B71}"  # abstraction with an empty URI tag
NEW_TAG = "{C012AE52-011B-4a29-B9FE-93B7AEDE48A3}"
NEW_EMPTY = "{324157E4-1BFC-4c11-8499-626B4D2C38B2}"
NEW_MEMO = "{600C7D43-4619-4c6e-B186-DDDA3E53F883}"
NEW_WITH_NOTES = "{F0451237-E057-4cc3-8B77-8007BB7701D5}"
NEW_ATTR_TAG = "{D5E1E7C4-B585-47a2-809B-4311DA78C82E}"
CONN_TAG = "{4DA473FF-8C1E-42f7-A3BE-D98DE27D3E27}"
BPLAIN = "{C93BFB97-9DA4-4d48-9D9D-B15154930D5D}"
APLAIN = "{0627F263-A2A1-4072-9D6C-A347DF902C37}"
EMPTY_VALUE = "{4CE8A0E5-B9EE-4cc2-8B32-211FADB266B5}"
WITH_NOTES = "{CF8DDAB7-EFE1-4610-A438-24A82ADCB528}"
UNIT = "{0A651C6E-6257-491e-B421-094D7BDF89D3}"
URI = "{000200D0-E033-1be0-80A2-E1E95215D0EF}"

_OWNER = {
    "t_objectproperties": "attr_object_id",
    "t_attributetag": "attr_elementid",
    "t_connectortag": "attr_elementid",
}
_OWNER_TABLE = {"t_objectproperties": "t_object", "t_attributetag": "t_attribute", "t_connectortag": "t_connector"}
#: lines that open or collapse a ``tags`` container
_CONTAINER = {"<tags>", "</tags>", "<tags/>"}


def _eaid(guid):
    return "EAID_" + guid.strip("{}").replace("-", "_")


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "before.xmi"
    shutil.copyfile(BEFORE, path)
    return path


def _tag(table, guid, owner, name, value, notes=None):
    """A new tag row as eaedit's ``set_tag`` builds it."""
    values = {
        _OWNER[table]: Ref(_OWNER_TABLE[table], owner),
        "attr_property": name,
        "attr_value": value,
        "attr_notes": notes,
        "attr_ea_guid": guid,
    }
    return Insert(Record(table, guid, values))


def _update(records, table, guid, **new):
    old = records.get(table, guid).values
    return Update(table, guid, {f"attr_{c}": (old.get(f"attr_{c}"), v) for c, v in new.items()})


def _apply(src, tmp_path, build):
    backend = XmiBackend.for_file(src)
    changes = build(backend.load())
    assert backend.check(changes) == []
    out = backend.apply(changes, tmp_path / "out.xmi")
    return out, XmiBackend.for_file(out).load()


def _texts(path, *keys):
    """{key: [element text, one stripped line per line]} for each key: ``("id", xmi:id)`` or ``("app", tag name,
    owner id)``, a profile application ``<tag name base_X="owner"/>``."""
    doc = open_xmi(path)
    out = {key: [] for key in keys}
    for tag in doc.tags:
        attrs = {n: decode_attr(doc.text[s.start : s.end]) for n, s in tag.attrs.items()}
        for key in keys:
            if key[0] == "id":
                hit = attrs.get("xmi:id") == key[1]
            else:
                hit = tag.name == key[1] and any(n.startswith("base_") and v == key[2] for n, v in attrs.items())
            if hit:
                text = doc.text[tag.start : tag.close_end]
                out[key].append("\n".join(line.strip() for line in text.splitlines()))
    return out


def _lines(path):
    return Counter(line.strip() for line in path.read_text(encoding="cp1252").splitlines())


def _check(out, present, absent=()):
    """Every key in ``present`` reads as in EA's after file, every key in ``absent`` is gone (as in EA's), and
    the output differs from the before file only in those elements and ``tags`` containers."""
    keys = [*present, *absent]
    ours, ea, before = _texts(out, *keys), _texts(AFTER, *keys), _texts(BEFORE, *keys)
    for key in present:
        assert len(ea[key]) == 1, key
        assert ours[key] == ea[key], key
    for key in absent:
        assert ours[key] == [], key
        assert ea[key] == [], key
    allowed_added = Counter(line for key in present for text in ours[key] for line in text.split("\n"))
    allowed_removed = Counter(line for key in keys for text in before[key] for line in text.split("\n"))
    added = _lines(out) - _lines(BEFORE)
    removed = _lines(BEFORE) - _lines(out)
    assert set(added - allowed_added) <= _CONTAINER, added - allowed_added
    assert set(removed - allowed_removed) <= _CONTAINER, removed - allowed_removed


def _profile(name, meta):
    return [("id", name), ("id", f"{meta}_{name}")]


def test_new_element_tags(src, tmp_path):
    out, reread = _apply(
        src,
        tmp_path,
        lambda rs: ChangeSet(
            inserts=[
                _tag("t_objectproperties", NEW_TAG, ZETA, "newTag", "x"),
                _tag("t_objectproperties", NEW_EMPTY, ZETA, "newEmpty", ""),
                _tag("t_objectproperties", NEW_MEMO, ZETA, "newMemo", "<memo>", "memo text"),
                _tag("t_objectproperties", NEW_WITH_NOTES, ZETA, "newWithNotes", "y", "tag notes"),
            ]
        ),
    )
    zeta = _eaid(ZETA)
    present = [("id", _eaid(g)) for g in (NEW_TAG, NEW_EMPTY, NEW_MEMO, NEW_WITH_NOTES)]
    present += [("app", f"thecustomprofile:{n}", zeta) for n in ("newTag", "newMemo", "newWithNotes")]
    present += [*_profile("newTag", "Class"), *_profile("newMemo", "Class"), *_profile("newWithNotes", "Class")]
    # an empty tag has no APP, and no PROFILE stereotype (F6)
    _check(out, present, absent=[("app", "thecustomprofile:newEmpty", zeta), *_profile("newEmpty", "Class")])
    memo = reread.get("t_objectproperties", NEW_MEMO).values
    assert (memo["attr_value"], memo["attr_notes"], memo["attr_object_id"]) == (
        "<memo>",
        "memo text",
        Ref("t_object", ZETA),
    )
    assert reread.get("t_objectproperties", NEW_EMPTY).values.get("attr_value") is None


def test_delete_tag_removes_app_and_unused_profile_stereotype(src, tmp_path):
    out, reread = _apply(src, tmp_path, lambda rs: ChangeSet(deletes=[Delete("t_objectproperties", BPLAIN)]))
    alpha = _eaid(ALPHA)
    _check(
        out, [], absent=[("id", _eaid(BPLAIN)), ("app", "thecustomprofile:Bplain", alpha), *_profile("Bplain", "Class")]
    )
    assert reread.get("t_objectproperties", BPLAIN) is None


def test_clear_and_set_tag_value(src, tmp_path):
    out, reread = _apply(
        src,
        tmp_path,
        lambda rs: ChangeSet(
            updates=[
                _update(rs, "t_objectproperties", APLAIN, value=None),
                _update(rs, "t_objectproperties", EMPTY_VALUE, value="now set"),
            ]
        ),
    )
    alpha = _eaid(ALPHA)
    present = [("id", _eaid(APLAIN)), ("id", _eaid(EMPTY_VALUE)), ("app", "thecustomprofile:emptyValue", alpha)]
    present += _profile("emptyValue", "Class")
    _check(out, present, absent=[("app", "thecustomprofile:aplain", alpha), *_profile("aplain", "Class")])
    assert reread.get("t_objectproperties", APLAIN).values.get("attr_value") is None
    assert reread.get("t_objectproperties", EMPTY_VALUE).values["attr_value"] == "now set"


def test_tag_to_memo(src, tmp_path):
    out, reread = _apply(
        src,
        tmp_path,
        lambda rs: ChangeSet(
            updates=[_update(rs, "t_objectproperties", WITH_NOTES, value="<memo>", notes="now a memo")]
        ),
    )
    # the APP stays and holds the notes now; its PROFILE stereotype is kept
    _check(out, [("id", _eaid(WITH_NOTES)), ("app", "thecustomprofile:withNotes", _eaid(ALPHA))])
    assert _texts(out, *_profile("withNotes", "Class")) == _texts(BEFORE, *_profile("withNotes", "Class"))
    values = reread.get("t_objectproperties", WITH_NOTES).values
    assert (values["attr_value"], values["attr_notes"]) == ("<memo>", "now a memo")


def test_attribute_tag_add_and_delete(src, tmp_path):
    out, reread = _apply(
        src,
        tmp_path,
        lambda rs: ChangeSet(
            inserts=[_tag("t_attributetag", NEW_ATTR_TAG, SECOND, "newAttrTag", "1")],
            deletes=[Delete("t_attributetag", UNIT)],
        ),
    )
    present = [("id", _eaid(NEW_ATTR_TAG)), ("app", "thecustomprofile:newAttrTag", _eaid(SECOND))]
    present += _profile("newAttrTag", "Property")
    # EA deleted limit itself in the probe: its tag is gone there too
    _check(out, present, absent=[("id", _eaid(UNIT))])
    # unit's value sits in SysML's ValueType application, which is no copy of ours: untouched
    sysml = ("app", "SysML:ValueType", _eaid(LIMIT))
    assert _texts(out, sysml) == _texts(BEFORE, sysml) != {sysml: []}
    limit = open_xmi(out)
    ext = [t for t in limit.tags if t.name == "attribute" and _eaid(LIMIT) in limit.text[t.start : t.end]]
    body = limit.text[ext[0].start : ext[0].close_end]
    assert "<tags/>" in body and "unit" not in body
    assert reread.get("t_attributetag", UNIT) is None
    assert reread.get("t_attributetag", NEW_ATTR_TAG).values["attr_elementid"] == Ref("t_attribute", SECOND)


def test_connector_tag_add_and_delete(src, tmp_path):
    out, reread = _apply(
        src,
        tmp_path,
        lambda rs: ChangeSet(
            inserts=[_tag("t_connectortag", CONN_TAG, OWNS, "connTag", "c")],
            deletes=[Delete("t_connectortag", URI)],
        ),
    )
    present = [("id", _eaid(CONN_TAG)), ("app", "thecustomprofile:connTag", _eaid(OWNS))]
    present += _profile("connTag", "Association")
    _check(out, present, absent=[("id", _eaid(URI))])
    doc = open_xmi(out)
    (connector,) = [
        t for t in doc.tags if t.name == "connector" and f'xmi:idref="{_eaid(IMPLEMENTS)}"' in doc.text[t.start : t.end]
    ]
    assert "<tags/>" in doc.text[connector.start : connector.close_end]
    assert reread.get("t_connectortag", URI) is None
    assert reread.get("t_connectortag", CONN_TAG).values["attr_value"] == "c"


def test_insert_and_delete_under_one_parent(src, tmp_path):
    """A new tag and a deleted one in the same ``tags``: the removal and the insert compose."""
    out, reread = _apply(
        src,
        tmp_path,
        lambda rs: ChangeSet(
            inserts=[_tag("t_objectproperties", NEW_TAG, ALPHA, "newTag", "x")],
            deletes=[Delete("t_objectproperties", BPLAIN)],
        ),
    )
    assert reread.get("t_objectproperties", BPLAIN) is None
    assert reread.get("t_objectproperties", NEW_TAG).values["attr_object_id"] == Ref("t_object", ALPHA)


def test_delete_only_tag_and_add_one_reopens(src, tmp_path):
    out, reread = _apply(
        src,
        tmp_path,
        lambda rs: ChangeSet(
            inserts=[_tag("t_connectortag", CONN_TAG, IMPLEMENTS, "plain", "")],
            deletes=[Delete("t_connectortag", URI)],
        ),
    )
    assert reread.get("t_connectortag", URI) is None
    assert reread.get("t_connectortag", CONN_TAG).values["attr_property"] == "plain"


def test_unsupported_insert_refused(src, tmp_path):
    backend = XmiBackend.for_file(src)
    values = {"attr_object_id": Ref("t_object", ZETA), "attr_name": "op", "attr_ea_guid": "{NEW-OP}"}
    changes = ChangeSet(inserts=[Insert(Record("t_operation", "{NEW-OP}", values))])
    (reason,) = backend.check(changes)
    assert "cannot insert t_operation {NEW-OP} into XMI: not observed in EA" in reason
    before = src.read_bytes()
    with pytest.raises(XmiPatchError, match="not observed in EA"):
        backend.apply(changes, tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()
    assert src.read_bytes() == before


def test_tag_on_owner_outside_the_file_refused(src):
    backend = XmiBackend.for_file(src)
    missing = "{00000000-0000-0000-0000-000000000000}"
    (reason,) = backend.check(ChangeSet(inserts=[_tag("t_objectproperties", NEW_TAG, missing, "t", "v")]))
    assert f"t_objectproperties {NEW_TAG}" in reason and "not in this export" in reason


def test_connector_tag_value_on_non_association_refused(src):
    """EA's APP base for a valued tag on an Abstraction is not evidenced."""
    backend = XmiBackend.for_file(src)
    (reason,) = backend.check(ChangeSet(inserts=[_tag("t_connectortag", CONN_TAG, IMPLEMENTS, "t", "v")]))
    assert "Abstraction" in reason


def test_insert_column_the_writer_drops_fails_verification(src, tmp_path, monkeypatch):
    """R8: an inserted record's columns must read back; one that does not names the column."""
    original = structure.ext_tag

    def drop_value(table, values, *, encoding):
        return original(table, {**values, "attr_value": None}, encoding=encoding)

    monkeypatch.setattr(structure, "ext_tag", drop_value)
    backend = XmiBackend.for_file(src)
    with pytest.raises(XmiPatchError, match=rf"t_objectproperties {NEW_TAG} attr_value"):
        backend.apply(ChangeSet(inserts=[_tag("t_objectproperties", NEW_TAG, ZETA, "newTag", "x")]), tmp_path / "o.xmi")
    assert not (tmp_path / "o.xmi").exists()


PART = "{04468E7C-0837-4f18-926C-CDE648A3912B}"  # Part children of Recursion
NOTE = "{5FFA3B49-DD5B-4519-B4F7-AD9BB3670BBE}"  # Note in message
REQ = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"  # Requirement REQ-1


@pytest.mark.parametrize(("owner", "kind"), [(PART, "Part"), (NOTE, "Note")])
def test_valued_tag_on_unevidenced_element_kind_refused(src, owner, kind):
    """A valued tag's APP base follows its owner's UML metaclass; no export shows one on a Part or a Note, so it
    is refused naming the owner rather than guessed as base_Class."""
    backend = XmiBackend.for_file(src)
    (reason,) = backend.check(ChangeSet(inserts=[_tag("t_objectproperties", NEW_TAG, owner, "t", "v")]))
    assert f"t_objectproperties {NEW_TAG}" in reason
    assert f"{kind} t_object {owner}" in reason and "not evidenced" in reason


def test_valueless_tag_on_note_written(src, tmp_path):
    """A valueless tag has no APP: it is written on any owner, as its EXT tag only."""
    out, reread = _apply(
        src, tmp_path, lambda r: ChangeSet(inserts=[_tag("t_objectproperties", NEW_TAG, NOTE, "t", "")])
    )
    assert reread.get("t_objectproperties", NEW_TAG).values["attr_property"] == "t"
    assert "thecustomprofile:t " not in out.read_text(encoding="cp1252")


def test_valued_tag_on_requirement_is_base_class(src, tmp_path):
    """A Requirement is a uml:Class: its tag's APP is base_Class."""
    out, reread = _apply(
        src, tmp_path, lambda r: ChangeSet(inserts=[_tag("t_objectproperties", NEW_TAG, REQ, "t", "v")])
    )
    assert reread.get("t_objectproperties", NEW_TAG).values["attr_value"] == "v"
    assert f'<thecustomprofile:t base_Class="{_eaid(REQ)}" t="v"/>' in out.read_text(encoding="cp1252")


def test_insert_column_the_writer_adds_fails_verification(src, tmp_path, monkeypatch):
    """The insert check is two-sided: a column the re-read gives that the intended record lacks fails, naming it."""
    original = structure.ext_tag

    def add_notes(table, values, *, encoding):
        return original(table, {**values, "attr_notes": "not asked for"}, encoding=encoding)

    monkeypatch.setattr(structure, "ext_tag", add_notes)
    backend = XmiBackend.for_file(src)
    insert = _tag("t_objectproperties", NEW_TAG, ZETA, "newTag", "x")
    del insert.record.values["attr_notes"]  # the intended record has no notes column at all
    with pytest.raises(XmiPatchError, match=rf"t_objectproperties {NEW_TAG} attr_notes reads back as 'not asked for'"):
        backend.apply(ChangeSet(inserts=[insert]), tmp_path / "o.xmi")
    assert not (tmp_path / "o.xmi").exists()
