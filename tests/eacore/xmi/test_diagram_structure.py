"""Diagram inserts and deletes written as EA16 writes them (probe 5, D6, D9, D10, D12; R3, R5).

Each test takes the records to insert from the reader's view of EA's "after" export, inserts them into a copy of
its "before" export and compares the result with EA's text. EA invents the DUIDs of objects made through its API on
every export (R2): where an existing object is compared, DUIDs are masked. Diagram ``fresh`` shows a Note and its
NoteLink, which a Note insert (not in this test module) would create: they are shown here as Zeta and the
association ``owns`` (Alpha -> Zeta), EA's text compared with those ids put in. eacore tests do not import eaedit:
the change sets are built by hand, carrying the diagram rows eaedit emits (R5).
"""

import re
import shutil
import warnings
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
BEFORE = DATA / "nafv4-probe5-before.xmi"
AFTER = DATA / "nafv4-probe5-after.xmi"

CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"
SCRAP = "{B806974D-1B41-40ca-9062-33DA48269399}"
OWNER_DIAG = "{93B26D54-30A5-4bc9-8E74-DD168B66810D}"
DDOOMED_DIAG = "{37A03E5E-9E56-4df7-A64E-8667D24DCE54}"
FRESH = "{F4FD362E-A070-4f95-921D-21947A6247B6}"
ALPHA_OWNED = "{091CB7E7-83A3-4414-B803-83E496516CBF}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
MID = "{06207E99-C2A1-4789-B474-745918A41194}"
REQ1 = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"
OWNER = "{C087BDCE-0F76-4480-91A6-86193BF57ECA}"
TARGET = "{9C5D33CB-BE08-4b54-835F-039879E88170}"
NOTE = "{C6B855CE-BCE9-40b2-ABFF-96286AE87703}"  # EA's new Note on fresh: shown here as Zeta
NOTE_LINK = "{66BC87EA-4215-433c-936F-E4C84EE2BE0E}"  # its NoteLink to Alpha: shown here as owns
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # association Alpha -> Zeta
DEP = "{02798484-F527-4a81-85D0-06A185EB58DD}"  # dependency Mid -> Zeta
GENERALIZATION = "{B3E37374-6E8E-43d6-8D44-6A90FDAE2FFE}"  # Mid -> Alpha

_DUID = re.compile(r"DUID=[0-9A-F]{8}")
_LOCAL_ID = re.compile(r'localID="\d+"')


def _id(guid):
    return "EAID_" + guid.strip("{}").replace("-", "_")


@pytest.fixture(scope="module")
def ea_after():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return read_records(open_xmi(AFTER))[0]


@pytest.fixture
def backend(tmp_path):
    path = tmp_path / "edit.xmi"
    shutil.copyfile(BEFORE, path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        backend.load()
    return backend


def _apply(backend, changes):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert backend.check(changes) == []
        backend.apply(changes)
        return backend.load()


def _refused(backend, changes):
    before = backend.path.read_bytes()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        reasons = backend.check(changes)
        with pytest.raises(XmiPatchError):
            backend.apply(changes)
    assert backend.path.read_bytes() == before
    return reasons


def _diagram(path, guid):
    """The lines of the ``diagram`` element ``guid``, or None."""
    text = Path(path).read_text(encoding="cp1252")
    head = f'<diagram xmi:id="{_id(guid)}">'
    if head not in text:
        return None
    start = text.rfind("\n", 0, text.index(head)) + 1
    end = text.index("</diagram>", start) + len("</diagram>")
    return text[start:end].split("\n")


def _diagram_ids(path):
    return re.findall(r'<diagram xmi:id="([^"]+)">', Path(path).read_text(encoding="cp1252"))


def _as_fresh(lines):
    """EA's fresh with its Note and NoteLink shown as Zeta and owns."""
    return [line.replace(_id(NOTE), _id(ZETA)).replace(_id(NOTE_LINK), _id(OWNS)) for line in lines]


def _fresh_rows(ea_after):
    """fresh's t_diagram row, its objects and its link from EA's after export, the Note shown as Zeta and its NoteLink
    as owns."""
    diagram = ea_after.get("t_diagram", FRESH)
    objects, links = [], []
    for row in ea_after.records("t_diagramobjects"):
        if row.values["attr_diagram_id"] == Ref("t_diagram", FRESH):
            values = dict(row.values)
            if values["attr_object_id"] == Ref("t_object", NOTE):
                values["attr_object_id"] = Ref("t_object", ZETA)
            objects.append(Record(row.table, row.key, values))
    for row in ea_after.records("t_diagramlinks"):
        if row.values["attr_diagramid"] == Ref("t_diagram", FRESH):
            values = {**row.values, "attr_connectorid": Ref("t_connector", OWNS)}
            links.append(Record(row.table, (values["attr_diagramid"], values["attr_connectorid"]), values))
    assert len(objects) == 2 and len(links) == 1
    return diagram, objects, links


def _rows(records, table, column, diagram):
    return [r for r in records.records(table) if r.values.get(column) == Ref("t_diagram", diagram)]


def _object(records, diagram, element):
    (row,) = [
        r
        for r in _rows(records, "t_diagramobjects", "attr_diagram_id", diagram)
        if r.values["attr_object_id"] == Ref("t_object", element)
    ]
    return row


def _lines(path):
    return Counter(Path(path).read_text(encoding="cp1252").split("\n"))


def _subjects(lines):
    """(subject, seqno) of each object line, in order."""
    return re.findall(r'subject="([^"]+)" seqno="(\d+)"', "\n".join(lines))


# D6: new diagrams


def test_new_diagram_like_ea(backend, ea_after):
    diagram, objects, links = _fresh_rows(ea_after)
    reread = _apply(backend, ChangeSet(inserts=[Insert(r) for r in [diagram, *objects, *links]]))
    assert _diagram(backend.path, FRESH) == _as_fresh(_diagram(AFTER, FRESH))
    # after the last diagram of its package's group (probe: canvas, scrap, ownerDiag)
    ids = _diagram_ids(backend.path)
    assert ids[ids.index(_id(OWNER_DIAG)) + 1] == _id(FRESH)
    assert ids[ids.index(_id(FRESH)) + 1] == _id(DDOOMED_DIAG)
    assert reread.get("t_diagram", FRESH).values == diagram.values
    assert reread.get("t_diagram", FRESH).rid == 19  # max localID + 1 (R2)
    # only the new diagram's lines are added
    added = _lines(backend.path) - _lines(BEFORE)
    assert added == Counter(_as_fresh(_diagram(AFTER, FRESH))) and not _lines(BEFORE) - _lines(backend.path)


def test_element_owned_diagram_like_ea(backend, ea_after):
    """alphaOwned: ``parent`` names Alpha, ``owner`` its package; no ``elements``. EA numbered it 20, after fresh;
    alone it is 19 (EA renumbers on import)."""
    reread = _apply(backend, ChangeSet(inserts=[Insert(ea_after.get("t_diagram", ALPHA_OWNED))]))
    expected = [_LOCAL_ID.sub('localID="19"', line) for line in _diagram(AFTER, ALPHA_OWNED)]
    assert _diagram(backend.path, ALPHA_OWNED) == expected
    assert 'parent="EAID_E56D4E40_2434_4220_9F64_EB3D947560B1"' in expected[1]
    assert not any("<elements" in line for line in expected)
    assert reread.get("t_diagram", ALPHA_OWNED).values == ea_after.get("t_diagram", ALPHA_OWNED).values


def test_new_diagrams_keep_change_set_order(backend, ea_after):
    diagram, objects, links = _fresh_rows(ea_after)
    owned = ea_after.get("t_diagram", ALPHA_OWNED)
    _apply(backend, ChangeSet(inserts=[Insert(r) for r in [diagram, owned, *objects, *links]]))
    assert _diagram(backend.path, ALPHA_OWNED) == _diagram(AFTER, ALPHA_OWNED)  # localID 20, as EA's
    ids = _diagram_ids(backend.path)
    assert ids[ids.index(_id(OWNER_DIAG)) + 1 :][:3] == [_id(FRESH), _id(ALPHA_OWNED), _id(DDOOMED_DIAG)]


def test_new_diagram_swimlanes_get_ea_font(backend, ea_after):
    """eaedit's new diagram has the .qea's Swimlanes (no ``SwimlaneFont``); EA's export adds the font."""
    values = dict(ea_after.get("t_diagram", ALPHA_OWNED).values)
    assert "SwimlaneFont" not in values["attr_swimlanes"]
    _apply(backend, ChangeSet(inserts=[Insert(Record("t_diagram", ALPHA_OWNED, values))]))
    (line,) = [line for line in _diagram(backend.path, ALPHA_OWNED) if "<swimlanes " in line]
    assert line == next(line for line in _diagram(AFTER, ALPHA_OWNED) if "<swimlanes " in line)


def test_new_diagram_object_on_missing_element_refused(backend, ea_after):
    diagram, objects, links = _fresh_rows(ea_after)
    stray = Record(objects[0].table, objects[0].key, {**objects[0].values, "attr_object_id": Ref("t_object", NOTE)})
    reasons = _refused(backend, ChangeSet(inserts=[Insert(r) for r in [diagram, stray, objects[1]]]))
    assert any("t_diagramobjects" in r and NOTE in r for r in reasons), reasons


# D12: delete a diagram


def test_delete_diagram(backend):
    records = backend.load()
    (row,) = _rows(records, "t_diagramobjects", "attr_diagram_id", SCRAP)
    reread = _apply(backend, ChangeSet(deletes=[Delete("t_diagram", SCRAP), Delete(row.table, row.key)]))
    assert _diagram(backend.path, SCRAP) is None and _diagram(AFTER, SCRAP) is None
    assert _lines(BEFORE) - _lines(backend.path) == Counter(_diagram(BEFORE, SCRAP))
    assert not _lines(backend.path) - _lines(BEFORE)
    assert reread.get("t_diagram", SCRAP) is None


def test_delete_diagram_keeping_its_objects_refused(backend):
    reasons = _refused(backend, ChangeSet(deletes=[Delete("t_diagram", SCRAP)]))
    assert any(f"t_diagram {SCRAP}" in r and "t_diagramobjects" in r and "deleted with it" in r for r in reasons)


# D9, R3: place and remove objects


def test_place_and_remove_object(backend, ea_after):
    """fresh made with Alpha only; then the Note (shown as Zeta) placed on it in front (Sequence 1), and REQ-1 removed
    from canvas in the same change set: fresh is EA's, canvas has EA's order and seqnos."""
    diagram, objects, links = _fresh_rows(ea_after)
    note, alpha = sorted(objects, key=lambda r: r.values["attr_sequence"])
    _apply(backend, ChangeSet(inserts=[Insert(diagram), Insert(alpha)]))
    assert _subjects(_diagram(backend.path, FRESH)) == [(_id(ALPHA), "1")]
    records = backend.load()
    req = _object(records, CANVAS, REQ1)
    reread = _apply(
        backend, ChangeSet(inserts=[Insert(note), *(Insert(r) for r in links)], deletes=[Delete(req.table, req.key)])
    )
    assert _diagram(backend.path, FRESH) == _as_fresh(_diagram(AFTER, FRESH))
    assert _subjects(_diagram(backend.path, CANVAS)) == _subjects(_diagram(AFTER, CANVAS))
    assert reread.get(req.table, req.key) is None
    assert reread.get(alpha.table, alpha.key).values["attr_sequence"] == 2
    # the canvas objects are the before lines less REQ-1's, renumbered: nothing else moved
    before = [line for line in _diagram(BEFORE, CANVAS) if _id(REQ1) not in line]
    got = _diagram(backend.path, CANVAS)
    assert [re.sub(r'seqno="\d+"', "", line) for line in got] == [re.sub(r'seqno="\d+"', "", line) for line in before]


def test_remove_last_object_removes_elements(backend):
    """scrap shows only Zeta: removing it leaves no ``elements`` (EA writes none for an empty diagram, D1)."""
    row = _object(backend.load(), SCRAP, ZETA)
    _apply(backend, ChangeSet(deletes=[Delete(row.table, row.key)]))
    lines = _diagram(backend.path, SCRAP)
    assert not any("elements" in line for line in lines)
    assert lines == [line for line in _diagram(BEFORE, SCRAP) if "<element" not in line and "elements>" not in line]


def test_place_restack_and_remove_compose(backend):
    """R3 over one diagram: REQ-1 removed, Owner placed with Sequence 1, Alpha restacked to Sequence 1. Ties go by
    Instance_ID descending, and the new object's is the largest: Owner, Alpha, Mid, Zeta, numbered 1..4."""
    records = backend.load()
    req, alpha = _object(records, CANVAS, REQ1), _object(records, CANVAS, ALPHA)
    new = Record(
        "t_diagramobjects",
        (Ref("t_diagram", CANVAS), "1234ABCD"),
        {
            "attr_diagram_id": Ref("t_diagram", CANVAS),
            "attr_object_id": Ref("t_object", OWNER),
            "attr_objectstyle": "DUID=1234ABCD;",
            "attr_rectleft": 50,
            "attr_recttop": -200,
            "attr_rectright": 170,
            "attr_rectbottom": -270,
            "attr_sequence": 1,
        },
    )
    restack = Update(alpha.table, alpha.key, {"attr_sequence": (alpha.values["attr_sequence"], 1)})
    reread = _apply(backend, ChangeSet(inserts=[Insert(new)], deletes=[Delete(req.table, req.key)], updates=[restack]))
    got = _diagram(backend.path, CANVAS)
    assert _subjects(got) == [(_id(OWNER), "1"), (_id(ALPHA), "2"), (_id(MID), "3"), (_id(ZETA), "4")]
    assert (
        '<element geometry="Left=50;Top=200;Right=170;Bottom=270;" subject="EAID_C087BDCE_0F76_4480_91A6_86193BF57ECA"'
        ' seqno="1" style="DUID=1234ABCD;"/>' in [line.strip() for line in got]
    )
    assert [reread.get(new.table, new.key).values["attr_sequence"]] == [1]
    assert _object(reread, CANVAS, MID).values["attr_sequence"] == 3


def test_object_without_duid_refused(backend):
    record = Record(
        "t_diagramobjects",
        (Ref("t_diagram", CANVAS), Ref("t_object", OWNER), "#no-duid"),
        {
            "attr_diagram_id": Ref("t_diagram", CANVAS),
            "attr_object_id": Ref("t_object", OWNER),
            "attr_rectleft": 50,
            "attr_recttop": -200,
            "attr_rectright": 170,
            "attr_rectbottom": -270,
            "attr_sequence": 1,
        },
    )
    reasons = _refused(backend, ChangeSet(inserts=[Insert(record)]))
    assert any("DUID" in r for r in reasons), reasons


# D10: show a link


def test_show_link_like_ea(backend, ea_after):
    """The Mid -> Alpha generalization on canvas: EA's before export already shows it (its export adds it, Task 1),
    so it is taken off first; shown again it is EA's line, after the existing links."""
    key = (Ref("t_diagram", CANVAS), Ref("t_connector", GENERALIZATION))
    _apply(backend, ChangeSet(deletes=[Delete("t_diagramlinks", key)]))
    assert not any(_id(GENERALIZATION) in line for line in _diagram(backend.path, CANVAS))
    reread = _apply(backend, ChangeSet(inserts=[Insert(ea_after.get("t_diagramlinks", key))]))
    assert backend.path.read_bytes() == BEFORE.read_bytes()
    (line,) = [line for line in _diagram(AFTER, CANVAS) if _id(GENERALIZATION) in line]
    assert _diagram(backend.path, CANVAS)[-3] == line  # the last element, before </elements> and </diagram>
    assert reread.get("t_diagramlinks", key).values == ea_after.get("t_diagramlinks", key).values


def test_show_link_with_end_not_on_diagram_refused(backend):
    """EA leaves a link out of its export when an end is not on the diagram (F4): Target is not on canvas."""
    records = backend.load()
    (connector,) = [
        r for r in records.records("t_connector") if r.values.get("attr_end_object_id") == Ref("t_object", TARGET)
    ]
    key = (Ref("t_diagram", CANVAS), Ref("t_connector", connector.key))
    values = {
        "attr_diagramid": key[0],
        "attr_connectorid": key[1],
        "attr_geometry": "SX=0;SY=0;EX=0;EY=0;",
        "attr_hidden": 0,
    }
    reasons = _refused(backend, ChangeSet(inserts=[Insert(Record("t_diagramlinks", key, values))]))
    assert any("not on the diagram" in r for r in reasons), reasons


# R5: an element deleted with the diagram rows eaedit deletes


def _mid_deletes(records):
    """What eaedit's delete_element(Mid) deletes: Mid, its connectors dep and the generalization, their xrefs and
    tags, its object on canvas and their links there."""
    me = Ref("t_object", MID)
    connectors = [
        r.key
        for r in records.records("t_connector")
        if me in (r.values.get("attr_start_object_id"), r.values.get("attr_end_object_id"))
    ]
    assert sorted(connectors) == sorted([DEP, GENERALIZATION])
    guids = {MID, *connectors}
    deletes = [Delete("t_object", MID), *(Delete("t_connector", k) for k in connectors)]
    deletes += [Delete("t_xref", r.key) for r in records.records("t_xref") if r.values.get("attr_client") in guids]
    deletes += [
        Delete(r.table, r.key) for r in records.records("t_objectproperties") if r.values.get("attr_object_id") == me
    ]
    deletes += [
        Delete(r.table, r.key)
        for r in records.records("t_connectortag")
        if r.values.get("attr_elementid") in {Ref("t_connector", k) for k in connectors}
    ]
    objects = [r for r in records.records("t_diagramobjects") if r.values.get("attr_object_id") == me]
    links = [
        r
        for r in records.records("t_diagramlinks")
        if r.values.get("attr_connectorid") in {Ref("t_connector", k) for k in connectors}
    ]
    assert len(objects) == 1 and len(links) == 2
    return deletes, [Delete(r.table, r.key) for r in [*objects, *links]]


def test_delete_element_with_its_diagram_rows(backend):
    records = backend.load()
    deletes, rows = _mid_deletes(records)
    reread = _apply(backend, ChangeSet(deletes=deletes + rows))
    got = _diagram(backend.path, CANVAS)
    for gone in (MID, DEP, GENERALIZATION):
        assert not any(_id(gone) in line for line in got)
    assert _subjects(got) == [(_id(REQ1), "1"), (_id(ZETA), "2"), (_id(ALPHA), "3")]
    removed = _lines(BEFORE) - _lines(backend.path)
    for line in _diagram(BEFORE, CANVAS):
        if any(_id(g) in line for g in (MID, DEP, GENERALIZATION)):
            assert removed[line] == 1  # each once
    for d in rows:
        assert reread.get(d.table, d.key) is None
    text = backend.path.read_text(encoding="cp1252")
    assert f'subject="{_id(MID)}"' not in text and f'subject="{_id(DEP)}"' not in text


def test_delete_element_keeping_its_diagram_object_refused(backend):
    """R5: the rows are the source of truth; an object kept for a deleted element is refused, naming it."""
    records = backend.load()
    deletes, rows = _mid_deletes(records)
    kept = [d for d in rows if d.table == "t_diagramobjects"]
    reasons = _refused(backend, ChangeSet(deletes=deletes + [d for d in rows if d not in kept]))
    assert any(f"t_object {MID}" in r and "t_diagramobjects" in r and "deleted with it" in r for r in reasons), reasons


# Task 5: Notes, owners of diagrams and sequence messages (D11-D13, S4; R4, R6, R7)

PROBE = "{6C2D8279-3CBE-4ff4-9E5E-211D1FE8EF25}"
DATA_PKG = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}"
DDOOMED = "{D99D3470-6307-437f-B9BF-BBCA5B960579}"
GONE = "{0E4C46BD-C88A-44b4-A4ED-F26AF401ED67}"
DPKG = "{44EFCE29-2B19-427c-9116-4A3B561F1095}"
DPKG_DIAG = "{B73D0DD1-3D90-4a83-8E14-883D35C08BA7}"
DATA_NOTE = "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}"  # Note in data, on diagram measurement
MEASUREMENT = "{360F4F18-9BCE-4efe-A337-2958FE3DCA3C}"
DATA_NOTE_LINK = "{925CE61D-8292-402a-BA5D-1E0A23255954}"  # Measurement -> the Note
MEASUREMENT_DIAG = "{DF6FF28D-89B1-4165-AD65-040096D438B0}"
P6 = DATA / "nafv4-probe5-p6.xmi"
MESSAGE = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"  # a message of p6's sequence diagram, not in the export


def _stripped(path, value, *, attr="xmi:id", tag=None):
    """The stripped lines of the one element with ``attr`` = ``value`` (and name ``tag``), or None."""
    doc = open_xmi(path)
    found = []
    for t in doc.tags:
        span = t.attrs.get(attr)
        if span is not None and doc.text[span.start : span.end] == value and (tag is None or t.name == tag):
            found.append("\n".join(line.strip() for line in doc.text[t.start : t.close_end].splitlines()))
    assert len(found) <= 1, value
    return found[0] if found else None


def _localids(text):
    return re.sub(r'ea_localid="\d+"', 'ea_localid="#"', text)


def _cascade(records, objects, diagrams=()):
    """What eaedit's cascade_delete deletes with ``objects`` and ``diagrams``: the elements nested under them, their
    attributes, tags, ``t_xref`` rows and connectors (with the connectors' tags), the diagrams the elements own, and
    the diagram objects and links of all of them (R4, R5)."""
    objects = set(objects)
    objects |= {
        r.key
        for r in records.records("t_object")
        if r.values.get("attr_parentid") in {Ref("t_object", k) for k in objects}
    }
    refs = {Ref("t_object", k) for k in objects}
    deletes = [Delete("t_object", k) for k in sorted(objects)]
    attributes = [r.key for r in records.records("t_attribute") if r.values.get("attr_object_id") in refs]
    connectors = [
        r.key
        for r in records.records("t_connector")
        if refs & {r.values.get("attr_start_object_id"), r.values.get("attr_end_object_id")}
    ]
    deletes += [Delete("t_attribute", k) for k in attributes] + [Delete("t_connector", k) for k in connectors]
    owners = refs | {Ref("t_attribute", k) for k in attributes} | {Ref("t_connector", k) for k in connectors}
    for table, column in (
        ("t_objectproperties", "attr_object_id"),
        ("t_attributetag", "attr_elementid"),
        ("t_connectortag", "attr_elementid"),
    ):
        deletes += [Delete(table, r.key) for r in records.records(table) if r.values.get(column) in owners]
    diagrams = set(diagrams) | {r.key for r in records.records("t_diagram") if r.values.get("attr_parentid") in refs}
    deletes += [Delete("t_diagram", k) for k in sorted(diagrams)]
    gone = {Ref("t_diagram", k) for k in diagrams}
    links = {Ref("t_connector", k) for k in connectors}
    deletes += [
        Delete(r.table, r.key)
        for r in records.records("t_diagramobjects")
        if r.values.get("attr_object_id") in refs or r.values.get("attr_diagram_id") in gone
    ]
    deletes += [
        Delete(r.table, r.key)
        for r in records.records("t_diagramlinks")
        if r.values.get("attr_connectorid") in links or r.values.get("attr_diagramid") in gone
    ]
    guids = objects | set(attributes) | set(connectors) | diagrams
    deletes += [Delete("t_xref", r.key) for r in records.records("t_xref") if r.values.get("attr_client") in guids]
    return deletes


def _note_inserts(ea_after):
    """EA's Note on fresh, its NoteLink to Alpha, fresh with the Note and Alpha on it and the NoteLink shown."""
    rows = [ea_after.get("t_object", NOTE), ea_after.get("t_connector", NOTE_LINK), ea_after.get("t_diagram", FRESH)]
    rows += _rows(ea_after, "t_diagramobjects", "attr_diagram_id", FRESH)
    rows += _rows(ea_after, "t_diagramlinks", "attr_diagramid", FRESH)
    assert len(rows) == 6
    return ChangeSet(inserts=[Insert(r) for r in rows])


def test_new_note_on_diagram_like_ea(backend, ea_after):
    """D11: the Note's UML ``ownedComment`` (first in probe, with an ``annotatedElement`` for its NoteLink), its EXT
    ``uml:Note`` element, the NoteLink's EXT connector, the ``links`` entries on the Note and Alpha, and fresh with
    the Note's object and the NoteLink's link: each as EA wrote it."""
    reread = _apply(backend, _note_inserts(ea_after))
    out = backend.path
    note = _id(NOTE)
    assert _stripped(out, note, tag="ownedComment") == _stripped(AFTER, note, tag="ownedComment")
    lines = out.read_text(encoding="cp1252").split("\n")
    at = next(i for i, line in enumerate(lines) if f'xmi:id="{_id(PROBE).replace("EAID", "EAPK")}"' in line)
    assert f'xmi:id="{note}"' in lines[at + 1]  # the first child of probe
    ext = _stripped(out, note, attr="xmi:idref", tag="element")
    assert _localids(ext) == _localids(_stripped(AFTER, note, attr="xmi:idref", tag="element"))
    link = _id(NOTE_LINK)
    connector = _stripped(out, link, attr="xmi:idref", tag="connector")
    assert _localids(connector) == _localids(_stripped(AFTER, link, attr="xmi:idref", tag="connector"))
    assert out.read_text(encoding="cp1252").count(f'<NoteLink xmi:id="{link}"') == 2  # on the Note and on Alpha
    alpha = _stripped(out, _id(ALPHA), attr="xmi:idref", tag="element")
    assert f'<NoteLink xmi:id="{link}" start="{note}" end="{_id(ALPHA)}"/>' in alpha.split("\n")
    assert _diagram(out, FRESH) == _diagram(AFTER, FRESH)
    for insert in _note_inserts(ea_after).inserts:
        assert reread.get(insert.record.table, insert.record.key).values == insert.record.values


def test_delete_lone_note_like_ea(backend):
    """S4: the data Note goes alone, with its NoteLink, Measurement's ``links`` entry, and its object and link on
    measurement. What goes is what EA's after export lacks."""
    records = backend.load()
    deletes = _cascade(records, [DATA_NOTE])
    assert {(d.table, d.key) for d in deletes} >= {("t_object", DATA_NOTE), ("t_connector", DATA_NOTE_LINK)}
    reread = _apply(backend, ChangeSet(deletes=deletes))
    out = backend.path
    note, link = _id(DATA_NOTE), _id(DATA_NOTE_LINK)
    for gone in (note, link):
        assert gone not in out.read_text(encoding="cp1252")
        assert gone not in AFTER.read_text(encoding="cp1252")
    # measurement less the Note's object and link, the others renumbered: as EA wrote it
    assert _diagram(out, MEASUREMENT_DIAG) == _diagram(AFTER, MEASUREMENT_DIAG)
    # elsewhere exactly: the ownedComment, the EXT element (with its links entry), the EXT connector and
    # Measurement's links entry
    expected = Counter(_raw(BEFORE, note, tag="ownedComment"))
    expected += Counter(_raw(BEFORE, note, attr="xmi:idref", tag="element"))
    expected += Counter(_raw(BEFORE, link, attr="xmi:idref", tag="connector"))
    expected += Counter(
        line for line in _raw(BEFORE, _id(MEASUREMENT), attr="xmi:idref", tag="element") if link in line
    )
    measurement_before, measurement_out = (
        Counter(_diagram(BEFORE, MEASUREMENT_DIAG)),
        Counter(_diagram(out, MEASUREMENT_DIAG)),
    )
    assert (_lines(BEFORE) - measurement_before) - (_lines(out) - measurement_out) == expected
    assert not (_lines(out) - measurement_out) - (_lines(BEFORE) - measurement_before)
    for d in deletes:
        assert reread.get(d.table, d.key) is None


def _raw(path, value, *, attr="xmi:id", tag=None):
    """The lines (as in the file) of the one element with ``attr`` = ``value`` (and name ``tag``)."""
    doc = open_xmi(path)
    found = [
        t
        for t in doc.tags
        if (span := t.attrs.get(attr)) is not None
        and doc.text[span.start : span.end] == value
        and (tag is None or t.name == tag)
    ]
    assert len(found) == 1, value
    start = doc.text.rfind("\n", 0, found[0].start) + 1
    return doc.text[start : found[0].close_end].split("\n")


def test_delete_element_owning_diagram(backend):
    """D12, R4: deleting Owner deletes ownerDiag (eaedit's cascade deletes it with its objects)."""
    records = backend.load()
    deletes = _cascade(records, [OWNER])
    assert Delete("t_diagram", OWNER_DIAG) in deletes
    reread = _apply(backend, ChangeSet(deletes=deletes))
    out = backend.path
    assert _diagram(out, OWNER_DIAG) is None and _diagram(AFTER, OWNER_DIAG) is None
    owner = _id(OWNER)
    expected = Counter(_diagram(BEFORE, OWNER_DIAG))
    text = BEFORE.read_text(encoding="cp1252").split("\n")
    expected += Counter(line for line in text if f'xmi:id="{owner}"' in line)  # its UML class, one line
    start = next(i for i, line in enumerate(text) if f'<element xmi:idref="{owner}"' in line)
    end = next(i for i in range(start, len(text)) if text[i].strip() == "</element>")
    expected += Counter(text[start : end + 1])
    assert _lines(BEFORE) - _lines(out) == expected
    assert not _lines(out) - _lines(BEFORE)
    assert reread.get("t_diagram", OWNER_DIAG) is None and reread.get("t_object", OWNER) is None


def test_delete_element_keeping_its_diagram_refused(backend):
    records = backend.load()
    deletes = [d for d in _cascade(records, [OWNER]) if d.table != "t_diagram"]
    reasons = _refused(backend, ChangeSet(deletes=deletes))
    assert any(f"t_object {OWNER}" in r and f"t_diagram {OWNER_DIAG}" in r for r in reasons), reasons
    # the element owns its diagrams: the text says so rather than that EA writes them inside it or links them
    assert any(f"t_diagram {OWNER_DIAG}" in r and "the element owns its diagrams" in r for r in reasons), reasons


def test_delete_package_owning_diagram(backend):
    """D12: deleting ddoomed (recursive, as eaedit's delete_package) removes ddoomedDiag, which also showed Alpha."""
    records = backend.load()
    diagrams = [r.key for r in records.records("t_diagram") if r.values["attr_package_id"] == Ref("t_package", DDOOMED)]
    assert diagrams == [DDOOMED_DIAG]
    deletes = [Delete("t_package", DDOOMED), *_cascade(records, [DDOOMED, GONE], diagrams)]
    reread = _apply(backend, ChangeSet(deletes=deletes))
    out = backend.path
    assert _diagram(out, DDOOMED_DIAG) is None and _diagram(AFTER, DDOOMED_DIAG) is None
    assert not _lines(out) - _lines(BEFORE)
    removed = _lines(BEFORE) - _lines(out)
    assert Counter(_diagram(BEFORE, DDOOMED_DIAG)) - removed == Counter()
    text = out.read_text(encoding="cp1252")
    for gone in (_id(GONE), _id(DDOOMED).replace("EAID", "EAPK"), _id(DDOOMED_DIAG)):
        assert gone not in text
    assert reread.get("t_diagram", DDOOMED_DIAG) is None and reread.get("t_package", DDOOMED) is None


def test_delete_package_keeping_its_diagram_refused(backend):
    records = backend.load()
    deletes = [Delete("t_package", DDOOMED), *_cascade(records, [DDOOMED, GONE])]
    reasons = _refused(backend, ChangeSet(deletes=deletes))
    assert any(f"t_package {DDOOMED}" in r and f"t_diagram {DDOOMED_DIAG}" in r for r in reasons), reasons


def _move(records, key, package, *, table="t_object", column="attr_package_id"):
    values = records.get(table, key).values
    return Update(table, key, {column: (values[column], Ref("t_package", package))})


def test_move_package_owning_diagram(backend):
    """D13: dpkg moved under data: dpkgDiag moves into data's group (after data's diagrams, before message's), its
    text unchanged; the diagrams are in EA's order."""
    records = backend.load()
    changes = ChangeSet(
        updates=[
            _move(records, DPKG, DATA_PKG),
            _move(records, DPKG, DATA_PKG, table="t_package", column="attr_parent_id"),
        ]
    )
    _apply(backend, changes)
    out = backend.path
    assert _diagram(out, DPKG_DIAG) == _diagram(BEFORE, DPKG_DIAG)
    ours, eas = _diagram_ids(out), _diagram_ids(AFTER)
    assert [i for i in ours if i in eas] == [i for i in eas if i in ours]
    assert ours.index(_id(DPKG_DIAG)) == ours.index(_id(MEASUREMENT_DIAG)) + 4  # after data's four
    # nothing else changes: the UML package and the diagram move whole; the EXT element names data
    added, removed = _lines(out) - _lines(BEFORE), _lines(BEFORE) - _lines(out)
    assert sum(added.values()) == sum(removed.values()) == 2
    assert all("EAPK_B68C47BB" in line or 'package_name="data"' in line for line in added), added
    pkg = _id(DPKG).replace("EAID", "EAPK")
    assert index_document(open_xmi(out)).uml_package_of[pkg] == _id(DATA_PKG).replace("EAID", "EAPK")


def test_new_diagrams_and_package_move_like_ea(backend, ea_after):
    """Probe 5 made fresh and alphaOwned in probe and moved dpkg under data in one pass: the new diagrams go after
    probe's last diagram, dpkgDiag into data's group, in EA's order."""
    records = backend.load()
    diagram, objects, links = _fresh_rows(ea_after)
    owned = ea_after.get("t_diagram", ALPHA_OWNED)
    changes = ChangeSet(
        inserts=[Insert(r) for r in [diagram, owned, *objects, *links]],
        updates=[
            _move(records, DPKG, DATA_PKG),
            _move(records, DPKG, DATA_PKG, table="t_package", column="attr_parent_id"),
        ],
    )
    _apply(backend, changes)
    ours, eas = _diagram_ids(backend.path), _diagram_ids(AFTER)
    assert [i for i in ours if i in eas] == [i for i in eas if i in ours]
    assert ours.index(_id(DPKG_DIAG)) == ours.index(_id(MEASUREMENT_DIAG)) + 4
    assert ours[ours.index(_id(OWNER_DIAG)) + 1 :][:2] == [_id(FRESH), _id(ALPHA_OWNED)]
    assert _diagram(backend.path, ALPHA_OWNED) == _diagram(AFTER, ALPHA_OWNED)


def test_new_diagram_in_moved_package_refused(backend, ea_after):
    """A new diagram of a package moved in the same change set: not evidenced."""
    records = backend.load()
    values = {**ea_after.get("t_diagram", ALPHA_OWNED).values, "attr_parentid": 0}
    values["attr_package_id"] = Ref("t_package", DPKG)
    changes = ChangeSet(
        inserts=[Insert(Record("t_diagram", ALPHA_OWNED, values))],
        updates=[
            _move(records, DPKG, DATA_PKG),
            _move(records, DPKG, DATA_PKG, table="t_package", column="attr_parent_id"),
        ],
    )
    reasons = _refused(backend, changes)
    assert any("a new diagram of a package moved in the same change set" in r for r in reasons), reasons


def test_move_element_owning_diagram_refused(backend):
    """R4: moving an element that owns diagrams is not observed; eaedit moves the diagram's Package_ID with it."""
    records = backend.load()
    changes = ChangeSet(
        updates=[
            _move(records, OWNER, DATA_PKG),
            _move(records, OWNER_DIAG, DATA_PKG, table="t_diagram"),
        ]
    )
    reasons = _refused(backend, changes)
    assert any(f"t_object {OWNER}" in r and "owns diagrams" in r and "not observed" in r for r in reasons), reasons


def test_message_edit_refused(tmp_path):
    """R6: a package export holds its sequence diagram's message links but not the messages (D5)."""
    path = tmp_path / "p6.xmi"
    shutil.copyfile(P6, path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        backend.load()
    changes = ChangeSet(updates=[Update("t_connector", MESSAGE, {"attr_seqno": (1, 2)})])
    reasons = _refused(backend, changes)
    assert reasons == [f"cannot change t_connector {MESSAGE} in XMI: message {MESSAGE} is not in this export (D5)"]


def test_message_edit_in_whole_model_export_refused(tmp_path):
    """R6: a whole-model export holds the messages, but EA was not seen writing a message edit."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        records = backend.load()
    (message, *_) = [r for r in records.records("t_connector") if r.values.get("attr_connector_type") == "Sequence"]
    seqno = message.values.get("attr_seqno")
    changes = ChangeSet(updates=[Update("t_connector", message.key, {"attr_seqno": (seqno, (seqno or 0) + 1)})])
    reasons = _refused(backend, changes)
    assert any(
        f"t_connector {message.key}" in r and "editing a sequence message is not observed in EA" in r for r in reasons
    ), reasons


def test_remove_object_keeping_its_link_refused(backend):
    """F4, D9: EA leaves out a link whose end is not shown, so Mid's object cannot go while dep (Mid -> Zeta) and the
    generalization (Mid -> Alpha) stay shown on canvas."""
    row = _object(backend.load(), CANVAS, MID)
    reasons = _refused(backend, ChangeSet(deletes=[Delete(row.table, row.key)]))
    assert any("t_diagramobjects" in r and f"t_connector:{DEP}" in r and "(F4)" in r for r in reasons), reasons


def test_remove_object_with_its_links(backend):
    records = backend.load()
    row = _object(records, CANVAS, MID)
    links = [
        r
        for r in _rows(records, "t_diagramlinks", "attr_diagramid", CANVAS)
        if r.values["attr_connectorid"] in (Ref("t_connector", DEP), Ref("t_connector", GENERALIZATION))
    ]
    _apply(backend, ChangeSet(deletes=[Delete(r.table, r.key) for r in [row, *links]]))
    assert _subjects(_diagram(backend.path, CANVAS)) == [(_id(REQ1), "1"), (_id(ZETA), "2"), (_id(ALPHA), "3")]


def test_delete_diagram_still_named_refused(tmp_path):
    """A whole-model export's sequence diagram p6 is named by its messages' attr_diagramid and an InteractionFragment's
    attr_pdata1: deleting it with its rows but leaving those names is refused, naming them."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        records = backend.load()
    p6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
    deletes = [Delete("t_diagram", p6)]
    deletes += [Delete(r.table, r.key) for r in _rows(records, "t_diagramobjects", "attr_diagram_id", p6)]
    deletes += [Delete(r.table, r.key) for r in _rows(records, "t_diagramlinks", "attr_diagramid", p6)]
    reasons = _refused(backend, ChangeSet(deletes=deletes))
    (reason,) = [r for r in reasons if f"t_diagram {p6}" in r]
    assert "t_connector {CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39} attr_diagramid" in reason, reason
    assert "t_object {1D767722-FAF4-4264-A66D-A8AED18CC004} attr_pdata1" in reason, reason


#: eaedit's PDATA of a new diagram (``eaedit.defaults``), with the paper size changed
_PDATA = (
    "HideRel=0;ShowTags=0;ShowReqs=0;ShowCons=0;OpParams=1;ShowSN=0;ScalePI=0;PPgs.cx=0;PPgs.cy=0;PSize=1;ShowIcons=1;"
    "SuppCN=0;HideProps=0;HideParents=0;UseAlias=0;HideAtts=0;HideOps=0;HideStereo=0;HideEStereo=0;ShowRec=1;ShowRes=0;"
    "ShowShape=1;FormName=;"
)


def test_new_diagram_pdata_goes_to_style1(backend, ea_after):
    """eaedit writes a new diagram's PDATA, which the XMI does not hold as such: its keys that style1 holds are written
    there (PSize as PaperSize); the rest must be what EA writes for a new diagram. The column is not read back."""
    values = {**ea_after.get("t_diagram", ALPHA_OWNED).values, "attr_pdata": _PDATA}
    reread = _apply(backend, ChangeSet(inserts=[Insert(Record("t_diagram", ALPHA_OWNED, values))]))
    (line,) = [line for line in _diagram(backend.path, ALPHA_OWNED) if "<style1 " in line]
    (ea,) = [line for line in _diagram(AFTER, ALPHA_OWNED) if "<style1 " in line]
    assert "PaperSize=1;" in line and line == ea.replace("PaperSize=9;", "PaperSize=1;")
    assert "attr_pdata" not in reread.get("t_diagram", ALPHA_OWNED).values


def test_new_diagram_pdata_key_without_place_refused(backend, ea_after):
    values = {**ea_after.get("t_diagram", ALPHA_OWNED).values, "attr_pdata": _PDATA.replace("ShowRec=1;", "ShowRec=0;")}
    reasons = _refused(backend, ChangeSet(inserts=[Insert(Record("t_diagram", ALPHA_OWNED, values))]))
    assert any(f"t_diagram {ALPHA_OWNED}" in r and "ShowRec" in r for r in reasons), reasons


@pytest.mark.parametrize(
    "old, new, word",
    [
        ("HideAtts=0;", "HideAtts=1;", "HideAtts"),
        ("OpParams=1;", "OpParams=0;", "OpParams"),
        ("PSize=1;", "PSize=A4;", "PSize"),
    ],
)
def test_new_diagram_pdata_unconfirmed_value_refused(backend, ea_after, old, new, word):
    """A PDATA key held by style1 takes only its fixture value (PSize: any integer), else the key is named."""
    values = {**ea_after.get("t_diagram", ALPHA_OWNED).values, "attr_pdata": _PDATA.replace(old, new)}
    reasons = _refused(backend, ChangeSet(inserts=[Insert(Record("t_diagram", ALPHA_OWNED, values))]))
    assert any(f"t_diagram {ALPHA_OWNED}" in r and word in r for r in reasons), reasons


def test_diagram_properties_xref_not_written(backend, ea_after):
    """eaedit gives a new diagram a "diagram properties" t_xref row, which an XMI export does not hold: it is accepted
    and not written, with a warning naming it."""
    diagram = ea_after.get("t_diagram", ALPHA_OWNED)
    key = "{A1B2C3D4-0000-4000-8000-0000000000D1}"
    xref = Record(
        "t_xref",
        key,
        {
            "attr_xrefid": key,
            "attr_name": "CustomProperties",
            "attr_type": "diagram properties",
            "attr_description": "DGS=On=0:CNT=8:W=120:H=40:SG=0:SGH=0:AEB=0:;AR=0;DCL=0;",
            "attr_client": ALPHA_OWNED,
        },
    )
    changes = ChangeSet(inserts=[Insert(diagram), Insert(xref)])
    assert backend.not_written(changes) == [
        f't_xref {key} is not written: an XMI export holds no diagram\'s "diagram properties" t_xref row'
    ]
    reread = _apply(backend, changes)
    assert reread.get("t_xref", key) is None and reread.get("t_diagram", ALPHA_OWNED) is not None


def test_remove_one_of_two_objects_of_an_element(tmp_path):
    """An element shown twice on a diagram: removing one of its objects keeps the other (and renumbers seqno)."""
    measurement = "{DF6FF28D-89B1-4165-AD65-040096D438B0}"
    data_note = "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}"
    text = (DATA / "nafv4-probe-core.xmi").read_bytes()
    shown_twice = text.replace(
        b'subject="EAID_36EEA3C1_759D_4fa0_8719_20CE3C0B2E7B" seqno="2"',
        f'subject="{_id(data_note)}" seqno="2"'.encode(),
        1,
    )
    assert shown_twice != text
    path = tmp_path / "twice.xmi"
    path.write_bytes(shown_twice)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        records = backend.load()
    rows = _rows(records, "t_diagramobjects", "attr_diagram_id", measurement)
    twins = [r for r in rows if r.values["attr_object_id"] == Ref("t_object", data_note)]
    assert len(twins) == 2
    second = max(twins, key=lambda r: r.values["attr_sequence"])
    got = _apply(backend, ChangeSet(deletes=[Delete(second.table, second.key)]))
    after = _rows(got, "t_diagramobjects", "attr_diagram_id", measurement)
    assert {r.key for r in after} == {r.key for r in rows} - {second.key}
    assert sorted(r.values["attr_sequence"] for r in after) == [1, 2, 3]
    assert _subjects(_diagram(path, measurement))[0] == (_id(data_note), "1")


def test_remove_lifeline_names_r6(tmp_path):
    """In a whole-model export a lifeline's object cannot go while its sequence message links stay: they go only with
    the messages, which are not edited (R6), so the refusal names R6 rather than F4."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        records = backend.load()
    p6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
    messages = [r for r in records.records("t_connector") if r.values.get("attr_connector_type") == "Sequence"]
    lifeline = messages[0].values["attr_start_object_id"]
    (row,) = [
        r for r in _rows(records, "t_diagramobjects", "attr_diagram_id", p6) if r.values["attr_object_id"] == lifeline
    ]
    reasons = _refused(backend, ChangeSet(deletes=[Delete(row.table, row.key)]))
    (reason,) = [r for r in reasons if "t_diagramobjects" in r]
    assert "sequence message" in reason and "(R6)" in reason and "(F4)" not in reason, reason
