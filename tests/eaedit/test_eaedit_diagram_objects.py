import re
from datetime import datetime, timedelta

import pytest

from eacore.changes import Insert, Update
from eacore.embedded import duid, link_ends
from eacore.records import Ref
from eaedit import InvalidOperationError, Session
from eaedit.diagrams.geometry import from_ea, to_ea
from eaedit.diagrams.svg import export_svg, import_svg

FIXED = datetime(2026, 1, 2, 3, 4, 5)
L7 = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}"
MESSAGE = "{308FD88F-3514-4a20-942B-5CF2F35B042F}"  # Model::core::message::Message, on L7
DATA_MESSAGE = "{9F3D867F-2B36-4ab7-9F95-7EB442443042}"  # generalizes Message
DIAGRAM_TABLES = {"t_diagram", "t_diagramobjects", "t_diagramlinks", "t_xref"}


def _open(path):
    return Session.open(path, policy="off", clock=lambda: FIXED, author="tester")


def _objects(session, diagram):
    ref = Ref("t_diagram", diagram)
    return [r for r in session.working.records("t_diagramobjects") if r.values["attr_diagram_id"] == ref]


def _links(session, diagram):
    ref = Ref("t_diagram", diagram)
    return [r for r in session.working.records("t_diagramlinks") if r.values["attr_diagramid"] == ref]


def _on(session, diagram, element_guid):
    target = Ref("t_object", element_guid)
    return [r for r in _objects(session, diagram) if r.values["attr_object_id"] == target]


def test_rect_round_trip_and_validation():
    values = to_ea([10, 20, 100, 90])
    assert values == {"attr_rectleft": 10, "attr_recttop": -20, "attr_rectright": 100, "attr_rectbottom": -90}
    assert from_ea(values) == (10, 20, 100, 90)
    with pytest.raises(InvalidOperationError):
        to_ea((10, 20, 5, 90))


def test_place_writes_ea_rows(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    diagram = session.create_diagram("Model::p2", "D").guid
    first = session.place(diagram, MESSAGE, rect=(10, 20, 100, 90)).guid
    second = session.place(diagram, DATA_MESSAGE, rect=[200, 20, 290, 90]).guid
    rows = {duid(r.values["attr_objectstyle"]): r.values for r in _objects(session, diagram)}
    assert set(rows) == {first, second}
    values = rows[first]
    assert (values["attr_rectleft"], values["attr_recttop"], values["attr_rectright"], values["attr_rectbottom"]) == (
        10,
        -20,
        100,
        -90,
    )
    for value in rows.values():
        assert re.fullmatch(r"DUID=[0-9A-F]{8};HideIcon=0;", value["attr_objectstyle"])
        assert value["attr_sequence"] == 1


def test_place_adds_links_for_shown_connectors(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    diagram = session.create_diagram("Model::p2", "D").guid
    message = session.place(diagram, MESSAGE, rect=(300, 20, 390, 90)).guid
    assert _links(session, diagram) == []
    data = session.place(diagram, DATA_MESSAGE, rect=(10, 20, 100, 90)).guid
    links = _links(session, diagram)
    assert len(links) == 1
    values = links[0].values
    assert link_ends(values["attr_style"]) == (data, message)  # generalization: DataMessage is the source
    assert values["attr_geometry"].startswith("SX=0;SY=0;EX=0;EY=0;EDGE=2;")  # the target lies to the right
    assert values["attr_hidden"] == 0


def test_place_again_warns_and_adds_a_second_object(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    diagram = session.create_diagram("Model::p2", "D").guid
    session.place(diagram, MESSAGE, rect=(10, 20, 100, 90))
    result = session.place(diagram, MESSAGE, rect=(10, 120, 100, 190))
    assert [w.code for w in result.warnings] == ["already-on-diagram"]
    assert len(_on(session, diagram, MESSAGE)) == 2


def test_place_without_rect_goes_right_of_existing(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    diagram = session.create_diagram("Model::p2", "D").guid
    session.place(diagram, MESSAGE)
    session.place(diagram, DATA_MESSAGE)
    a, b = (from_ea(r.values) for r in sorted(_objects(session, diagram), key=lambda r: r.values["attr_rectleft"]))
    assert (a[2] - a[0], a[3] - a[1]) == (90, 70)
    assert b[0] > a[2] and b[1] == a[1]


def test_part_kept_inside_owner(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    owner, part = _owner_and_part(session)
    diagram = session.create_diagram("Model::p2", "D").guid
    session.place(diagram, owner, rect=(100, 100, 400, 400))
    result = session.place(diagram, part, rect=(500, 500, 570, 554))
    assert "moved-inside-owner" in [w.code for w in result.warnings]
    inside = from_ea(_on(session, diagram, part)[0].values)
    assert (inside[2] - inside[0], inside[3] - inside[1]) == (70, 54)
    assert 100 <= inside[0] and inside[2] <= 400 and 100 <= inside[1] and inside[3] <= 400
    assert (
        _on(session, diagram, owner)[0].values["attr_sequence"] > _on(session, diagram, part)[0].values["attr_sequence"]
    )


P2 = "{E140E9F6-5A96-4f95-8B54-191D9EECD399}"  # Model::p2::p2: ResourceArchitecture holding Parts Asset1, Asset2


def _p2_rects(session):
    """Per element name, its rect on p2."""
    diagram = session.working.resolve(Ref("t_diagram", P2))
    out = {}
    for r in _objects(session, diagram.key):
        el = session.working.resolve(r.values["attr_object_id"])
        out[el.values["attr_name"]] = from_ea(r.values)
    return out


def test_moving_an_owner_moves_its_parts(nafv4_path, qea_copy):
    """As EA moves embedded elements with their owner: one set_bounds, every Part by the same delta."""
    session = _open(qea_copy(nafv4_path))
    before = _p2_rects(session)
    owner = before["ResourceArchitecture"]
    result = session.set_bounds(
        P2, "Model::p2::ResourceArchitecture", [owner[0] + 300, owner[1] + 40, owner[2] + 300, owner[3] + 40]
    )
    after = _p2_rects(session)
    for name in ("Asset1", "Asset2"):
        left, t, r, b = before[name]
        assert after[name] == (left + 300, t + 40, r + 300, b + 40), name
    assert "moved-inside-owner" not in [w.code for w in result.warnings]
    assert len(session.log) == 1


def test_resizing_an_owner_leaves_its_parts(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    before = _p2_rects(session)
    left, t, r, b = before["ResourceArchitecture"]
    session.set_bounds(P2, "Model::p2::ResourceArchitecture", [left - 20, t, r + 40, b + 20])
    after = _p2_rects(session)
    assert after["Asset1"] == before["Asset1"] and after["Asset2"] == before["Asset2"]


def _owner_and_part(session):
    part = next(r for r in session.working.records("t_object") if r.values["attr_object_type"] == "Part")
    return session.working.resolve(part.values["attr_parentid"]).key, part.key


def test_set_bounds_keeps_link_geometry(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    before = {r.key: r.values["attr_geometry"] for r in _links(session, L7)}
    assert len(before) == 4
    old = from_ea(_on(session, L7, MESSAGE)[0].values)
    session.set_bounds(L7, MESSAGE, rect=(old[0] + 50, old[1] + 40, old[2] + 80, old[3] + 40))
    assert from_ea(_on(session, L7, MESSAGE)[0].values) == (old[0] + 50, old[1] + 40, old[2] + 80, old[3] + 40)
    assert {r.key: r.values["attr_geometry"] for r in _links(session, L7)} == before


def test_set_bounds_needs_duid_for_duplicates(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    diagram = session.create_diagram("Model::p2", "D").guid
    first = session.place(diagram, MESSAGE, rect=(10, 20, 100, 90)).guid
    session.place(diagram, MESSAGE, rect=(10, 120, 100, 190))
    with pytest.raises(InvalidOperationError):
        session.set_bounds(diagram, MESSAGE, rect=(0, 0, 50, 50))
    session.set_bounds(diagram, first, rect=(0, 0, 50, 50))
    rects = {duid(r.values["attr_objectstyle"]): from_ea(r.values) for r in _on(session, diagram, MESSAGE)}
    assert rects[first] == (0, 0, 50, 50)
    assert [r for d, r in rects.items() if d != first] == [(10, 120, 100, 190)]


def test_set_stacking(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    row = _on(session, L7, MESSAGE)[0]
    assert session.set_stacking(L7, MESSAGE, 9).guid == duid(row.values["attr_objectstyle"])
    after = session.working.get("t_diagramobjects", row.key)
    assert after.values == {**row.values, "attr_sequence": 9}
    session.set_stacking(L7, duid(row.values["attr_objectstyle"]), 2)
    assert session.working.get("t_diagramobjects", row.key).values["attr_sequence"] == 2
    for bad in (0, -1, "x", 1.5):
        with pytest.raises(InvalidOperationError):
            session.set_stacking(L7, MESSAGE, bad)


def test_remove_and_hide(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    gone = duid(_on(session, L7, MESSAGE)[0].values["attr_objectstyle"])
    session.remove_from_diagram(L7, MESSAGE)
    assert _on(session, L7, MESSAGE) == []
    remaining = _links(session, L7)
    assert len(remaining) == 2  # the two links at Message went; DataMessage -> other class and the note link stay
    assert gone not in {e for r in remaining for e in link_ends(r.values["attr_style"])}

    connector = remaining[0].key[1]
    session.hide_connector(L7, connector.key)
    hidden = lambda: session.working.get("t_diagramlinks", remaining[0].key).values["attr_hidden"]  # noqa: E731
    assert hidden() == 1
    session.show_connector(L7, connector.key)
    assert hidden() == 0


def test_remove_object_without_duid_leaves_dangling_link_row(nafv4_path, qea_copy):
    import sqlite3

    model = qea_copy(nafv4_path)
    with sqlite3.connect(model) as conn:
        diagram_id, object_id = conn.execute(
            "SELECT d.Diagram_ID, o.Object_ID FROM t_diagram d, t_object o WHERE d.ea_guid = ? AND o.ea_guid = ?",
            (L7, MESSAGE),
        ).fetchone()
        # Message's object loses its DUID, and a link row not at Message names a connector that is gone.
        conn.execute(
            "UPDATE t_diagramobjects SET ObjectStyle = 'NSL=0;' WHERE Diagram_ID = ? AND Object_ID = ?",
            (diagram_id, object_id),
        )
        conn.execute(
            "UPDATE t_diagramlinks SET ConnectorID = 999999 WHERE Instance_ID = (SELECT min(l.Instance_ID)"
            " FROM t_diagramlinks l JOIN t_connector c ON c.Connector_ID = l.ConnectorID WHERE l.DiagramID = ?"
            " AND ? NOT IN (c.Start_Object_ID, c.End_Object_ID))",
            (diagram_id, object_id),
        )
    session = _open(model)
    dangling = [r for r in _links(session, L7) if not isinstance(r.values["attr_connectorid"], Ref)]
    assert len(dangling) == 1
    session.remove_from_diagram(L7, MESSAGE)
    assert _on(session, L7, MESSAGE) == []
    remaining = _links(session, L7)
    assert len(remaining) == 2  # the two links at Message went; the dangling row and the other one stay
    assert session.working.get("t_diagramlinks", dangling[0].key) == dangling[0]


def test_show_connector_writes_missing_row(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    link = _links(session, L7)[0]
    session.working.remove("t_diagramlinks", link.key)
    assert len(_links(session, L7)) == 3
    session.show_connector(L7, link.key[1].key)
    assert len(_links(session, L7)) == 4


def test_lifeline_style_on_sequence_diagram(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    _, part = _owner_and_part(session)
    diagram = session.create_diagram("Model::p2", "Seq", "Sequence").guid
    session.place(diagram, part)
    style = _on(session, diagram, part)[0].values["attr_objectstyle"]
    assert re.fullmatch(r"DUID=[0-9A-F]{8};NSL=0;BCol=-1;.*HideIcon=0;", style)


def _allowed(session, changes) -> list:
    """Changes outside what diagram operations may write: diagram tables, Note objects, NoteLink connectors, the
    diagram's own t_xref properties, and on a sequence message DiagramID/SeqNo/PDATA5."""
    message_columns = {"attr_diagramid", "attr_seqno", "attr_pdata5"}

    def row(table, key):
        return session.working.get(table, key) or session.original.get(table, key)

    bad = []
    for change in [*changes.inserts, *changes.updates, *changes.deletes]:
        table, key = (
            (change.record.table, change.record.key) if isinstance(change, Insert) else (change.table, change.key)
        )
        values = row(table, key).values
        if table in ("t_diagram", "t_diagramobjects", "t_diagramlinks"):
            continue
        if table == "t_object" and values.get("attr_object_type") == "Note":
            continue
        if table == "t_connector" and values.get("attr_connector_type") == "NoteLink":
            continue
        if table == "t_connector" and values.get("attr_connector_type") == "Sequence" and isinstance(change, Update):
            if set(change.changes) <= message_columns:
                continue
        if table == "t_xref" and values.get("attr_type") == "diagram properties":
            continue
        bad.append((type(change).__name__, table, key))
    return bad


def test_diagram_ops_change_no_model_rows(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    owner, part = _owner_and_part(session)
    session.remove_from_diagram(L7, DATA_MESSAGE)
    session.place(L7, DATA_MESSAGE)
    session.set_bounds(L7, MESSAGE, rect=(0, 0, 60, 60))
    link = _links(session, L7)[0].key[1].key
    session.hide_connector(L7, link)
    session.place(L7, part)
    session.remove_from_diagram(L7, part)
    note = session.add_note(L7, "about it").guid
    session.link_note(note, MESSAGE)
    p6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
    message = next(
        r.key
        for r in session.working.records("t_connector")
        if r.values["attr_connector_type"] == "Sequence" and r.values["attr_diagramid"] == Ref("t_diagram", p6)
    )
    on_message = session.add_note(p6, "on a message").guid
    session.link_note(on_message, message)
    session.show_message(p6, message, order=3, offset=-120)
    session.layout(L7, {"pattern": "suggest"})
    svg = export_svg(session, L7)
    first = re.search(r'data-ea-rect="(-?\d+),(-?\d+),(-?\d+),(-?\d+)"', svg)
    left, top, right, bottom = (int(v) for v in first.groups())
    svg = svg.replace(first.group(0), f'data-ea-rect="{left + 7},{top},{right + 7},{bottom}"', 1)
    svg = re.sub(r'data-ea-text="about it"', 'data-ea-text="edited"', svg)
    imported = import_svg(session, svg)
    assert [r for r in imported if r.guid is not None]
    changes = session.changes()
    assert not changes.is_empty()
    touched = {c.record.table for c in changes.inserts} | {c.table for c in changes.deletes}
    touched |= {c.table for c in changes.updates}
    assert {"t_object", "t_connector"} <= touched
    assert _allowed(session, changes) == []


def test_parts_without_rect_do_not_overlap_in_owner(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    owner = _owner_and_part(session)[0]
    parts = [
        r.key
        for r in session.working.records("t_object")
        if r.values["attr_object_type"] == "Part" and r.values["attr_parentid"] == Ref("t_object", owner)
    ][:2]
    assert len(parts) == 2
    diagram = session.create_diagram("Model::p2", "D").guid
    session.place(diagram, owner, rect=(100, 100, 400, 400))
    for part in parts:
        assert session.place(diagram, part).warnings == []
    a, b = (from_ea(_on(session, diagram, p)[0].values) for p in parts)
    assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
    for r in (a, b):
        assert 100 <= r[0] and r[2] <= 400 and 100 <= r[1] and r[3] <= 400


def test_rect_is_logged_as_list(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    diagram = session.create_diagram("Model::p2", "D").guid
    session.place(diagram, MESSAGE, rect=(10, 20, 100, 90))
    assert session.log[-1].args["rect"] == [10, 20, 100, 90]
    session.set_bounds(diagram, MESSAGE, rect=(0, 0, 50, 50))
    assert session.log[-1].args["rect"] == [0, 0, 50, 50]


def test_objects_placed_together_get_instance_ids_in_placing_order(nafv4_path, qea_copy):
    """Objects placed in one commit all get Sequence 1; EA breaks the tie by Instance_ID, so the rows are inserted in
    the order they were placed, whatever their random DUIDs."""
    from eacore.backends import SqlBackend

    path = qea_copy(nafv4_path)
    session = _open(path)
    classes = [r.key for r in session.working.records("t_object") if r.values.get("attr_object_type") == "Class"]
    placed = classes[:6][::-1]
    diagram = session.create_diagram("Model::p2", "D").guid
    for i, element in enumerate(placed):
        session.place(diagram, element, rect=(10 + 150 * i, 20, 100 + 150 * i, 90))
    session.commit()
    ref = Ref("t_diagram", diagram)
    backend = SqlBackend.for_file(path)
    rows = [r for r in backend.load().records("t_diagramobjects") if r.values["attr_diagram_id"] == ref]
    assert [r.values["attr_object_id"].key for r in sorted(rows, key=lambda r: r.rid)] == placed


MESSAGE_DIAGRAM = "{EBF6BA8C-F2D1-4381-9B70-90A2061CABE9}"  # bend points (Path) on 3 of its links
RECURSION = "{33697503-BD7B-481b-AF1C-875B90E3FF48}"  # a self-connector (SCTR.* box)
P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"  # a sequence diagram


def _shifted_path(path, dx, dy):
    return "".join(f"{int(x) + dx}:{int(y) - dy};" for x, y in (p.split(":") for p in path.split(";") if p))


@pytest.mark.parametrize("diagram", [MESSAGE_DIAGRAM, RECURSION])
def test_shift_diagram_moves_shapes_bends_and_self_connector_boxes(nafv4_path, qea_copy, diagram):
    session = _open(qea_copy(nafv4_path))
    rects = {r.key: from_ea(r.values) for r in _objects(session, diagram)}
    links = {r.key: dict(r.values) for r in _links(session, diagram)}
    others = {r.key: r.values for r in session.working.records("t_diagramobjects") if r.key not in rects}
    session.shift_diagram(diagram, dx=40, dy=24)
    assert {r.key: from_ea(r.values) for r in _objects(session, diagram)} == {
        k: (left + 40, top + 24, right + 40, bottom + 24) for k, (left, top, right, bottom) in rects.items()
    }
    for r in _links(session, diagram):
        old = links[r.key]
        assert r.values["attr_path"] == (
            _shifted_path(old["attr_path"], 40, 24) if old["attr_path"] else old["attr_path"]
        )
        geometry = old["attr_geometry"]
        for key, d in (("LEFT", 40), ("RIGHT", 40), ("TOP", -24), ("BOTTOM", -24)):
            geometry = re.sub(
                rf"SCTR\.{key}=(-?\d+)", lambda m, d=d, key=key: f"SCTR.{key}={int(m.group(1)) + d}", geometry
            )
        assert r.values["attr_geometry"] == geometry
    assert any(links[k]["attr_path"] for k in links) or any("SCTR.LEFT" in v["attr_geometry"] for v in links.values())
    # nothing else moves
    assert {r.key: r.values for r in session.working.records("t_diagramobjects") if r.key not in rects} == others


def test_shift_diagram_is_one_undo_and_refuses_what_it_cannot_do(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    before = {r.key: r.values for r in _objects(session, MESSAGE_DIAGRAM)}
    session.shift_diagram(MESSAGE_DIAGRAM, dx=8, dy=0)
    session.undo()
    assert {r.key: r.values for r in _objects(session, MESSAGE_DIAGRAM)} == before
    with pytest.raises(InvalidOperationError, match="must not be negative"):
        session.shift_diagram(MESSAGE_DIAGRAM, dx=-4, dy=0)
    with pytest.raises(InvalidOperationError, match="whole numbers"):
        session.shift_diagram(MESSAGE_DIAGRAM, dx=1.5, dy=0)
    # said for the user dropping a shape past the corner, who never asked for a shift
    with pytest.raises(InvalidOperationError, match="no room .* sequence diagram.*: drop .* inside") as refused:
        session.shift_diagram(P6, dx=8, dy=8)
    assert "shift" not in str(refused.value)


def test_moves_of_one_shape_in_a_row_are_one_change(nafv4_path, qea_copy):
    """Each drag of a shape is a set_bounds; the ones in a row on the same shape by the same actor are one change:
    one log entry (the last rect, the first serial), one undo back to before the first."""
    session = _open(qea_copy(nafv4_path))
    old = from_ea(_on(session, L7, MESSAGE)[0].values)
    rect = lambda d: (old[0] + d, old[1], old[2] + d, old[3])  # noqa: E731
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=rect(8))
    serial = session.log[-1].serial
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=rect(16))
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=rect(24))
    assert [(op.name, op.serial) for op in session.log] == [("set_bounds", serial)]
    assert session.log[-1].args["rect"] == list(rect(24))
    assert from_ea(_on(session, L7, MESSAGE)[0].values) == rect(24)
    session.undo()
    assert from_ea(_on(session, L7, MESSAGE)[0].values) == old and session.log == []


def test_moves_are_not_merged_across_shapes_actors_or_other_changes(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    old = from_ea(_on(session, L7, MESSAGE)[0].values)
    other = from_ea(_on(session, L7, DATA_MESSAGE)[0].values)
    moved = lambda r, d: (r[0] + d, r[1], r[2] + d, r[3])  # noqa: E731
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=moved(old, 8))
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=DATA_MESSAGE, rect=moved(other, 8))
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=moved(old, 16))
    session.run("set_bounds", actor="mcp:agent", join=True, diagram=L7, element=MESSAGE, rect=moved(old, 24))
    session.run("update_element", actor="ui", join=True, el=MESSAGE, notes="n")
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=moved(old, 32))
    assert [op.name for op in session.log] == ["set_bounds"] * 4 + ["update_element", "set_bounds"]


def test_a_change_that_undoes_the_last_one_drops_both(nafv4_path, qea_copy):
    """Placing a shape and taking it off again (or renaming and renaming back) by the same actor leaves no change:
    both drop out of the session, as if undone."""
    session = _open(qea_copy(nafv4_path))
    before = {r.key: r.values for r in _objects(session, L7)}
    session.run("place", actor="ui", join=True, diagram=L7, element=DATA_MESSAGE)
    session.run("update_element", actor="ui", join=True, el=MESSAGE, notes="kept")
    session.run("place", actor="ui", join=True, diagram=L7, element="Model::core::data::Store")
    assert len(session.log) == 3
    session.run("remove_from_diagram", actor="ui", join=True, diagram=L7, element="Model::core::data::Store")
    assert [op.name for op in session.log] == ["place", "update_element"]
    name = session.working.get("t_object", MESSAGE).values["attr_name"]
    session.run("update_element", actor="ui", join=True, el=MESSAGE, name="Renamed")
    session.run("update_element", actor="ui", join=True, el=MESSAGE, name=name)
    assert [op.name for op in session.log] == ["place", "update_element"]
    # moved and moved back: the merged move is no change either
    rect = from_ea(_on(session, L7, MESSAGE)[0].values)
    session.run(
        "set_bounds", actor="ui", diagram=L7, element=MESSAGE, rect=(rect[0] + 8, rect[1], rect[2] + 8, rect[3])
    )
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=rect)
    assert [op.name for op in session.log] == ["place", "update_element"]
    assert {r.key for r in _objects(session, L7)} - set(before) != set()  # DataMessage's place stays


def test_an_inverse_by_someone_else_is_kept(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    session.run("place", actor="ui", join=True, diagram=L7, element="Model::core::data::Store")
    session.run("remove_from_diagram", actor="mcp:agent", join=True, diagram=L7, element="Model::core::data::Store")
    assert [op.name for op in session.log] == ["place", "remove_from_diagram"]


def test_without_join_every_operation_is_logged(nafv4_path, qea_copy):
    """Replays, previews and imports run without ``join``: each operation is its own entry, so their own
    run-then-undo and count-based undo stay exact."""
    session = _open(qea_copy(nafv4_path))
    session.run("place", actor="ui", diagram=L7, element="Model::core::data::Store")
    session.run("remove_from_diagram", actor="ui", diagram=L7, element="Model::core::data::Store")
    rect = from_ea(_on(session, L7, MESSAGE)[0].values)
    session.run(
        "set_bounds", actor="ui", diagram=L7, element=MESSAGE, rect=(rect[0] + 8, rect[1], rect[2] + 8, rect[3])
    )
    session.run("set_bounds", actor="ui", diagram=L7, element=MESSAGE, rect=rect)
    assert [op.name for op in session.log] == ["place", "remove_from_diagram", "set_bounds", "set_bounds"]


def test_owner_placed_twice_holds_the_part_it_contains(nafv4_path, qea_copy):
    """With the owner shown twice, the Part belongs to the placement around it, else the first one."""
    session = _open(qea_copy(nafv4_path))
    owner, part = _owner_and_part(session)
    diagram = session.create_diagram("Model::p2", "D").guid
    first = session.place(diagram, owner, rect=(100, 100, 400, 400)).guid
    second = session.place(diagram, owner, rect=(600, 100, 900, 400)).guid
    result = session.place(diagram, part, rect=(650, 150, 720, 204))
    assert "moved-inside-owner" not in [w.code for w in result.warnings]
    assert from_ea(_on(session, diagram, part)[0].values) == (650, 150, 720, 204)
    rows = {duid(r.values["attr_objectstyle"]): r for r in _on(session, diagram, owner)}
    assert rows[second].values["attr_sequence"] > _on(session, diagram, part)[0].values["attr_sequence"]
    session.set_bounds(diagram, first, [100, 500, 400, 800])  # the other placement: the Part stays
    assert from_ea(_on(session, diagram, part)[0].values) == (650, 150, 720, 204)
    session.set_bounds(diagram, second, [650, 100, 950, 400])
    assert from_ea(_on(session, diagram, part)[0].values) == (700, 150, 770, 204)
    session.set_bounds(diagram, part, [100, 150, 170, 204])  # outside both: clamped into the first
    left, top, right, bottom = from_ea(_on(session, diagram, part)[0].values)
    assert 100 <= left and right <= 400 and 500 <= top and bottom <= 800


def test_move_and_back_cancels_exactly_with_a_ticking_clock(nafv4_path, qea_copy):
    """Moved, then moved back (one merged repositioning): no change, the working copy exactly as opened, though the
    clock ticked between the two."""
    now = [FIXED]

    def clock():
        now[0] += timedelta(seconds=1)
        return now[0]

    session = Session.open(qea_copy(nafv4_path), policy="off", clock=clock, author="tester")
    rect = from_ea(_on(session, L7, MESSAGE)[0].values)
    moved = (rect[0] + 8, rect[1], rect[2] + 8, rect[3])
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=moved)
    session.run("set_bounds", actor="ui", join=True, diagram=L7, element=MESSAGE, rect=rect)
    assert session.log == [] and session.changes().is_empty()
