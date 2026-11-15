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
