"""Diagram property edits written as EA16 writes them (probe 5, D7, D8, D10).

Each test applies an ``Update`` change set to a copy of EA's "before" export and compares the edited diagram
(``canvas``) with EA's "after" export. EA's edit pass also removed REQ-1 from the diagram (an object delete, not a
property edit), so the expected text is the "before" diagram with the lines or attributes this edit changes taken
from the "after" one. The objects on canvas were made through EA's API, so EA invents their DUIDs on every export
(R2): DUIDs are compared masked.
"""

import re
import shutil
import warnings
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet, Update
from eacore.records import Ref

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe5-before.xmi"
AFTER = DATA / "nafv4-probe5-after.xmi"

CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"
CANVAS_ID = "EAID_58886B34_799E_451f_9B7E_AEC68EB947B8"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
MID = "{06207E99-C2A1-4789-B474-745918A41194}"
REQ1 = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"
DEP = "{02798484-F527-4a81-85D0-06A185EB58DD}"

_DUID = re.compile(r"DUID=[0-9A-F]{8}")
_SEQNO = re.compile(r'seqno="\d+"')


def _id(guid):
    return "EAID_" + guid.strip("{}").replace("-", "_")


def _canvas(path):
    """The lines of canvas's ``diagram`` element."""
    text = Path(path).read_text(encoding="cp1252")
    start = text.index(f'<diagram xmi:id="{CANVAS_ID}">')
    end = text.index("</diagram>", start) + len("</diagram>")
    return text[start:end].split("\n")


def _mask(lines, *, seqno=False):
    lines = [_DUID.sub("DUID=?", line) for line in lines]
    return [_SEQNO.sub('seqno="?"', line) for line in lines] if seqno else lines


def _line(lines, subject):
    (found,) = [line for line in lines if f'subject="{_id(subject)}"' in line]
    return found


def _attr(line, name):
    return re.search(rf' {name}="([^"]*)"', line).group(1)


def _with_attr(line, name, value):
    return re.sub(rf' {name}="[^"]*"', f' {name}="{value}"', line)


def _backend(tmp_path):
    path = tmp_path / "edit.xmi"
    shutil.copyfile(BEFORE, path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        backend.load()
    return backend


def _object(backend, element):
    diagram = Ref("t_diagram", CANVAS)
    (record,) = [
        r
        for r in backend.load().records("t_diagramobjects")
        if r.values["attr_diagram_id"] == diagram and r.values["attr_object_id"] == Ref("t_object", element)
    ]
    return record


def _link(backend, connector):
    return backend.load().get("t_diagramlinks", (Ref("t_diagram", CANVAS), Ref("t_connector", connector)))


def _update(record, **new):
    return Update(record.table, record.key, {c: (record.values.get(c), v) for c, v in new.items()})


def _apply(backend, *updates):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend.apply(ChangeSet(updates=list(updates)))
        return _canvas(backend.path)


# D7: rename and notes


def test_rename_and_notes_like_ea(tmp_path):
    backend = _backend(tmp_path)
    diagram = backend.load().get("t_diagram", CANVAS)
    got = _apply(backend, _update(diagram, attr_name="canvas2", attr_notes="diagram note"))
    before, after = _canvas(BEFORE), _canvas(AFTER)
    expected = [after[2] if i == 2 else line for i, line in enumerate(before)]
    assert '<properties name="canvas2" type="Logical" documentation="diagram note"/>' in expected[2]
    assert got == expected


def test_modified_date_written_at_project(tmp_path):
    """eaedit stamps a renamed diagram's ModifiedDate, as it does an element's: ``project/@modified``, in the date
    form every diagram (and element) of the export has."""
    backend = _backend(tmp_path)
    diagram = backend.load().get("t_diagram", CANVAS)
    stamp = "2026-11-15 10:11:12"
    got = _apply(backend, _update(diagram, attr_name="canvas2", attr_modifieddate=stamp))
    before = _canvas(BEFORE)
    (project,) = [i for i, line in enumerate(before) if "<project " in line]
    assert got[project] == _with_attr(before[project], "modified", stamp)
    assert backend.load().get("t_diagram", CANVAS).values["attr_modifieddate"] == stamp


# D8: move, resize, restack


def test_move_and_resize_like_ea(tmp_path):
    backend = _backend(tmp_path)
    alpha, zeta = _object(backend, ALPHA), _object(backend, ZETA)
    got = _apply(
        backend,
        _update(alpha, attr_rectleft=80, attr_rectright=230),
        _update(zeta, attr_recttop=-90, attr_rectbottom=-160),
    )
    before, after = _canvas(BEFORE), _canvas(AFTER)
    moved = {_line(before, s): _attr(_line(after, s), "geometry") for s in (ALPHA, ZETA)}
    expected = [_with_attr(line, "geometry", moved[line]) if line in moved else line for line in before]
    assert got == expected
    records = XmiBackend(backend.path).load()
    assert records.get("t_diagramobjects", zeta.key).values["attr_recttop"] == -90
    assert records.get("t_diagramobjects", zeta.key).values["attr_rectbottom"] == -160


def _objects(lines):
    return [line for line in lines if "seqno=" in line]


def test_restack_like_ea(tmp_path):
    backend = _backend(tmp_path)
    mid = _object(backend, MID)
    assert mid.values["attr_sequence"] == 2
    got = _apply(backend, _update(mid, attr_sequence=1))
    before, after = _canvas(BEFORE), _canvas(AFTER)
    objects = _objects(got)
    # Mid first, in EA's order; REQ-1 (which EA's pass also removed) after it
    subjects = [_attr(line, "subject") for line in objects]
    assert subjects == [_id(s) for s in (MID, REQ1, ZETA, ALPHA)]
    assert [s for s in subjects if s != _id(REQ1)] == [_attr(line, "subject") for line in _objects(after)]
    assert [_attr(line, "seqno") for line in objects] == ["1", "2", "3", "4"]
    # each object line is as before apart from its seqno; the rest of the diagram is unchanged
    assert sorted(_mask(objects, seqno=True)) == sorted(_mask(_objects(before), seqno=True))
    rest = [line for line in got if "seqno=" not in line]
    assert rest == [line for line in before if "seqno=" not in line]
    records = XmiBackend(backend.path).load()
    sequence = {
        r.values["attr_object_id"].key: r.values["attr_sequence"]
        for r in records.records("t_diagramobjects")
        if r.values["attr_diagram_id"] == Ref("t_diagram", CANVAS)
    }
    assert sequence == {MID: 1, REQ1: 2, ZETA: 3, ALPHA: 4}


def test_restack_down(tmp_path):
    backend = _backend(tmp_path)
    got = _apply(backend, _update(_object(backend, MID), attr_sequence=3))
    assert [_attr(line, "subject") for line in _objects(got)] == [_id(s) for s in (REQ1, ZETA, MID, ALPHA)]
    assert [_attr(line, "seqno") for line in _objects(got)] == ["1", "2", "3", "4"]


def test_restack_beyond_the_end_is_renumbered(tmp_path):
    """EA's API-made objects hold Sequence 999999 in the .qea: a Sequence beyond the order reads back dense (R2)."""
    backend = _backend(tmp_path)
    got = _apply(backend, _update(_object(backend, REQ1), attr_sequence=999999))
    assert [_attr(line, "subject") for line in _objects(got)] == [_id(s) for s in (MID, ZETA, ALPHA, REQ1)]
    assert [_attr(line, "seqno") for line in _objects(got)] == ["1", "2", "3", "4"]


def test_restack_and_move_together(tmp_path):
    backend = _backend(tmp_path)
    alpha = _object(backend, ALPHA)
    got = _apply(backend, _update(alpha, attr_sequence=1, attr_rectleft=80, attr_rectright=230))
    first = _objects(got)[0]
    assert _attr(first, "subject") == _id(ALPHA)
    assert _attr(first, "seqno") == "1"
    assert _attr(first, "geometry") == _attr(_line(_canvas(AFTER), ALPHA), "geometry")


def test_unchanged_order_writes_nothing_but_the_value(tmp_path):
    backend = _backend(tmp_path)
    got = _apply(backend, _update(_object(backend, MID), attr_sequence=2))
    assert got == _canvas(BEFORE)


# D10: hide


def test_hide_link_like_ea(tmp_path):
    backend = _backend(tmp_path)
    got = _apply(backend, _update(_link(backend, DEP), attr_hidden=1))
    before, after = _canvas(BEFORE), _canvas(AFTER)
    line = _line(before, DEP)
    expected = [_with_attr(x, "style", _attr(_line(after, DEP), "style")) if x == line else x for x in before]
    assert _attr(_line(after, DEP), "style") == ";Hidden=1;"
    assert got == expected


def test_all_property_edits_like_ea(tmp_path):
    """Every property edit of EA's pass in one change set: the diagram is EA's, apart from REQ-1 (removed by EA)."""
    backend = _backend(tmp_path)
    alpha, zeta, mid = (_object(backend, e) for e in (ALPHA, ZETA, MID))
    got = _apply(
        backend,
        _update(backend.load().get("t_diagram", CANVAS), attr_name="canvas2", attr_notes="diagram note"),
        _update(alpha, attr_rectleft=80, attr_rectright=230),
        _update(zeta, attr_recttop=-90, attr_rectbottom=-160),
        _update(mid, attr_sequence=1),
        _update(_link(backend, DEP), attr_hidden=1),
    )
    without_req = [line for line in got if f'subject="{_id(REQ1)}"' not in line]
    assert _mask(without_req, seqno=True) == _mask(_canvas(AFTER), seqno=True)


# refusals


def _reasons(backend, *updates):
    return backend.check(ChangeSet(updates=list(updates)))


def test_unmapped_diagram_column_refused(tmp_path):
    backend = _backend(tmp_path)
    diagram = backend.load().get("t_diagram", CANVAS)
    (reason,) = _reasons(backend, Update("t_diagram", CANVAS, {"attr_htmlpath": (None, "x.html")}))
    assert "attr_htmlpath" in reason and CANVAS in reason
    assert diagram is not None


@pytest.mark.parametrize("column", ["attr_object_id", "attr_diagram_id"])
def test_object_identity_columns_refused(tmp_path, column):
    backend = _backend(tmp_path)
    alpha = _object(backend, ALPHA)
    (reason,) = _reasons(backend, _update(alpha, **{column: Ref("t_object", ZETA)}))
    assert column in reason


def test_object_style_keeps_its_duid(tmp_path):
    backend = _backend(tmp_path)
    alpha = _object(backend, ALPHA)
    style = alpha.values["attr_objectstyle"]
    (reason,) = _reasons(backend, _update(alpha, attr_objectstyle="DUID=12345678;"))
    assert "attr_objectstyle" in reason and "DUID" in reason
    (reason,) = _reasons(backend, _update(alpha, attr_objectstyle="NSL=0;"))
    assert "attr_objectstyle" in reason and "DUID" in reason
    got = _apply(backend, _update(alpha, attr_objectstyle=style + "NSL=0;"))
    assert _attr(_line(got, ALPHA), "style") == style + "NSL=0;"


def test_link_style_must_end_with_semicolon(tmp_path):
    backend = _backend(tmp_path)
    (reason,) = _reasons(backend, _update(_link(backend, DEP), attr_style="Mode=3"))
    assert "attr_style" in reason and "';'" in reason


def test_link_geometry_without_path(tmp_path):
    backend = _backend(tmp_path)
    link = _link(backend, DEP)
    (reason,) = _reasons(backend, _update(link, attr_geometry="SX=0;SY=0;EX=0;EY=0;Path=1:2$;"))
    assert "attr_geometry" in reason and "Path=" in reason
    got = _apply(backend, _update(link, attr_geometry="SX=1;SY=0;EX=0;EY=0;"))
    assert _attr(_line(got, DEP), "geometry") == "SX=1;SY=0;EX=0;EY=0;Path=;"


def test_link_style_edit(tmp_path):
    backend = _backend(tmp_path)
    got = _apply(backend, _update(_link(backend, DEP), attr_style="Mode=3;", attr_hidden=1))
    assert _attr(_line(got, DEP), "style") == "Mode=3;Hidden=1;"


def test_style1_column_edit(tmp_path):
    backend = _backend(tmp_path)
    diagram = backend.load().get("t_diagram", CANVAS)
    got = _apply(backend, _update(diagram, attr_scale=150, attr_orientation="L"))
    before = _canvas(BEFORE)
    style1 = _attr(before[4], "value").replace("Zoom=100;", "Zoom=150;").replace("Orientation=P;", "Orientation=L;")
    assert got == [_with_attr(line, "value", style1) if i == 4 else line for i, line in enumerate(before)]


def test_restack_needs_a_whole_number(tmp_path):
    backend = _backend(tmp_path)
    mid = _object(backend, MID)
    with pytest.raises(XmiPatchError, match="attr_sequence"):
        backend.apply(ChangeSet(updates=[Update(mid.table, mid.key, {"attr_sequence": (2, "first")})]))


def _reordered_style1(tmp_path):
    """A copy of the before export whose canvas has its style1 keys in reverse order (not EA's usual order)."""
    text = BEFORE.read_bytes()
    match = re.compile(rb'<style1 value="([^"]*)"').search(text, text.index(f'<diagram xmi:id="{CANVAS_ID}">'.encode()))
    items = [item for item in match.group(1).split(b";") if item]
    reordered = b";".join(reversed(items)) + b";"
    path = tmp_path / "edit.xmi"
    path.write_bytes(text[: match.start(1)] + reordered + text[match.end(1) :])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        backend.load()
    return backend, reordered.decode("cp1252")


def test_style1_out_of_order_kept_by_unrelated_edit(tmp_path):
    backend, style1 = _reordered_style1(tmp_path)
    diagram = backend.load().get("t_diagram", CANVAS)
    got = _apply(backend, _update(diagram, attr_name="renamed"))
    (line,) = [line for line in got if "<style1 " in line]
    assert _attr(line, "value") == style1


def test_style1_out_of_order_key_edit_in_place(tmp_path):
    backend, style1 = _reordered_style1(tmp_path)
    diagram = backend.load().get("t_diagram", CANVAS)
    got = _apply(backend, _update(diagram, attr_scale=150, attr_orientation="L"))
    (line,) = [line for line in got if "<style1 " in line]
    assert _attr(line, "value") == style1.replace("Zoom=100;", "Zoom=150;").replace("Orientation=P;", "Orientation=L;")


def test_style1_text_key_cannot_be_empty(tmp_path):
    backend = _backend(tmp_path)
    diagram = backend.load().get("t_diagram", CANVAS)
    before = backend.path.read_bytes()
    with pytest.raises(XmiPatchError, match="attr_orientation"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            backend.apply(ChangeSet(updates=[_update(diagram, attr_orientation="")]))
    assert backend.path.read_bytes() == before
