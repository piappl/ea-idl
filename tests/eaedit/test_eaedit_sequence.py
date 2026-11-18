import re
import sqlite3
from datetime import datetime

import pytest

from eaedit import InvalidOperationError, Session

FIXED = datetime(2026, 1, 2, 3, 4, 5)
P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
L7 = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}"
MSG1 = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"  # Message1 on p6, SeqNo 1
MSG2 = "{CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39}"
MSG3 = "{D0DF914E-4850-404c-98F5-D518EDDF0EFF}"
NOTELINK = "{1A8E6850-BEC6-4e48-A4F6-4FBF3309A4B4}"  # the p6 NoteLink
ASSET1 = "{787820BD-43DC-424c-81C3-BA7A076C417C}"  # the two lifelines of p6
ASSET2 = "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}"
MESSAGE = "{B2CA2761-3F36-4cf0-BACA-64B20F260AA0}"  # on L7, not on p6


def _open(path):
    return Session.open(path, policy="off", clock=lambda: FIXED, author="tester")


def _conn(session, guid):
    return session.working.resolve(session.find(guid, kinds=("connector",)))


def test_show_and_order_messages(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    new = session.connect(ASSET1, ASSET2, type="Message", name="New").guid
    before = {r.key: dict(r.values) for r in session.working.records("t_connector")}
    session.show_message(P6, new)
    row = _conn(session, new)
    assert session.working.resolve(row.values["attr_diagramid"]).values["attr_ea_guid"] == P6
    assert row.values["attr_seqno"] == 4
    changed = {
        c
        for r in session.working.records("t_connector")
        for c in r.values
        if r.key in before and r.values[c] != before[r.key][c]
    }
    assert changed <= {"attr_diagramid", "attr_seqno", "attr_pdata5"}
    session.set_message_order(P6, [new, MSG3, MSG2, MSG1])
    assert [_conn(session, g).values["attr_seqno"] for g in (new, MSG3, MSG2, MSG1)] == [1, 2, 3, 4]
    assert not [r for r in session.working.records("t_diagramlinks") if r.values["attr_connectorid"].key == row.key]


def test_offset_keeps_other_pdata5_keys(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    before = _conn(session, MSG1).values["attr_pdata5"]
    session.show_message(P6, MSG1, offset=-100)
    after = _conn(session, MSG1).values["attr_pdata5"]
    assert after == before.replace("SY=-39", "SY=-100")


def test_show_message_rejects_non_lifelines(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    with pytest.raises(InvalidOperationError):
        session.show_message(L7, MSG1)  # not a Sequence diagram
    with pytest.raises(InvalidOperationError):
        session.show_message(P6, NOTELINK)  # not a message
    other = session.connect(MESSAGE, ASSET2, type="Message").guid
    with pytest.raises(InvalidOperationError):
        session.show_message(P6, other)  # one end not on the diagram


def test_show_message_refuses_rehoming(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    other = session.create_diagram("Model::p6", "Another", "Sequence").guid
    session.place(other, ASSET1)
    session.place(other, ASSET2)
    with pytest.raises(InvalidOperationError, match=P6):
        session.show_message(other, MSG1)
    assert session.working.resolve(_conn(session, MSG1).values["attr_diagramid"]).values["attr_ea_guid"] == P6
    session.show_message(P6, MSG1, offset=-50)  # its own diagram: allowed
    new = session.connect(ASSET1, ASSET2, type="Message", name="New").guid
    session.show_message(other, new)  # no diagram yet: allowed


def test_show_message_explicit_order_shifts_later_messages(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, MSG2, MSG3)] == [1, 2, 3]
    others = {
        r.key: r.values.get("attr_seqno")
        for r in session.working.records("t_connector")
        if r.values.get("attr_ea_guid") not in (MSG1, MSG2, MSG3)
    }
    new = session.connect(ASSET1, ASSET2, type="Message", name="New").guid
    session.show_message(P6, new, order=2)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, new, MSG2, MSG3)] == [1, 2, 3, 4]
    # only messages on the diagram renumber
    assert {k: session.working.get("t_connector", k).values.get("attr_seqno") for k in others} == others
    # last+1, not taken, shifts nothing
    last = session.connect(ASSET1, ASSET2, type="Message", name="Last").guid
    session.show_message(P6, last, order=5)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, new, MSG2, MSG3, last)] == [1, 2, 3, 4, 5]


def test_show_message_again_with_new_order_keeps_numbers_contiguous(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    session.show_message(P6, MSG1, order=3)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG2, MSG3, MSG1)] == [1, 2, 3]
    session.show_message(P6, MSG1, order=1)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, MSG2, MSG3)] == [1, 2, 3]
    # without an order, showing it again keeps its number
    session.show_message(P6, MSG2, offset=-70)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, MSG2, MSG3)] == [1, 2, 3]


def test_set_message_order_partial_list_keeps_numbers_unique(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    session.set_message_order(P6, [MSG3, MSG2])
    # the listed ones take 1..k; the one left out follows in its stored order
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG3, MSG2, MSG1)] == [1, 2, 3]


def _rect_on(session, diagram, guid):
    from eacore.records import Ref
    from eaedit.diagrams.geometry import from_ea

    this = session.working.resolve(Ref("t_diagram", diagram)).key
    target = Ref("t_object", guid)
    rows = [
        r
        for r in session.working.records("t_diagramobjects")
        if r.values["attr_diagram_id"] == Ref("t_diagram", this) and r.values["attr_object_id"] == target
    ]
    return from_ea(rows[0].values)


def test_sequence_diagram_has_no_owner_rules(nafv4_path, qea_copy):
    """EA does not embed lifelines: a Part's owner on a sequence diagram neither drags nor holds the Part."""
    session = _open(qea_copy(nafv4_path))
    owner = session.working.resolve(session.working.get("t_object", ASSET1).values["attr_parentid"])
    owner_guid = owner.values["attr_ea_guid"]
    before = _rect_on(session, P6, ASSET1)
    placed = session.place(P6, owner_guid, rect=[500, 50, 600, 400])
    assert placed.warnings == []
    session.set_bounds(P6, owner_guid, [700, 50, 800, 400])
    assert _rect_on(session, P6, ASSET1) == before
    left, top, right, bottom = before
    nudged = (left + 9, top, right + 9, bottom)
    result = session.set_bounds(P6, ASSET1, list(nudged))
    assert result.warnings == []
    assert _rect_on(session, P6, ASSET1) == nudged


def test_sequence_place_without_rect_ignores_owner_slot(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    owner = session.working.resolve(session.working.get("t_object", ASSET1).values["attr_parentid"])
    session.place(P6, owner.values["attr_ea_guid"], rect=[500, 50, 900, 600])
    session.remove_from_diagram(P6, ASSET1)
    session.place(P6, ASSET1)
    left, top, right, bottom = _rect_on(session, P6, ASSET1)
    assert left > 900  # right of the drawing, not in a free slot inside the owner


#: The t_connector row EA 16's GUI wrote for an unnamed message drawn between two lifelines (a sequence probe):
#: every column but the IDs, GUID, object ids, DiagramID, SeqNo, the geometry cache (Start_Edge, End_Edge, PtStart*,
#: PtEnd*) and PDATA5's SY. The three kinds differ only in PDATA1 and PDATA4.
EA_MESSAGE_ROW = {
    "Name": None,
    "Direction": "Source -> Destination",
    "Notes": None,
    "Connector_Type": "Sequence",
    "SubType": None,
    "SourceCard": None,
    "SourceAccess": "Public",
    "SourceElement": None,
    "DestCard": None,
    "DestAccess": "Public",
    "DestElement": None,
    "SourceRole": None,
    "SourceRoleType": None,
    "SourceRoleNote": None,
    "SourceContainment": "Unspecified",
    "SourceIsAggregate": 0,
    "SourceIsOrdered": 0,
    "SourceQualifier": None,
    "DestRole": None,
    "DestRoleType": None,
    "DestRoleNote": None,
    "DestContainment": "Unspecified",
    "DestIsAggregate": 0,
    "DestIsOrdered": 0,
    "DestQualifier": None,
    "Top_Start_Label": None,
    "Top_Mid_Label": None,
    "Top_End_Label": None,
    "Btm_Start_Label": None,
    "Btm_Mid_Label": None,
    "Btm_End_Label": None,
    "HeadStyle": 0,
    "LineStyle": 0,
    "RouteStyle": 1,
    "IsBold": 0,
    "LineColor": -1,
    "Stereotype": None,
    "VirtualInheritance": "0",
    "LinkAccess": None,
    "PDATA2": "retval=void;",
    "PDATA3": "Call",
    "PDATA5": "SX=0;SY=*;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
    "SourceConstraint": None,
    "DestConstraint": None,
    "SourceIsNavigable": 0,
    "DestIsNavigable": 1,
    "IsRoot": 0,
    "IsLeaf": 0,
    "IsSpec": None,
    "SourceChangeable": "none",
    "DestChangeable": "none",
    "SourceTS": "instance",
    "DestTS": "instance",
    "StateFlags": "Activation=0;",
    "ActionFlags": None,
    "IsSignal": None,
    "IsStimulus": None,
    "DispatchAction": None,
    "Target2": 0,
    "StyleEx": None,
    "SourceStereotype": None,
    "DestStereotype": None,
    "SourceStyle": "Union=0;Derived=0;AllowDuplicates=0;Owned=0;Navigable=Non-Navigable;",
    "DestStyle": "Union=0;Derived=0;AllowDuplicates=0;Owned=0;Navigable=Navigable;",
    "EventFlags": None,
}
EA_MESSAGE_KINDS = {
    "sync": {"PDATA1": "Synchronous", "PDATA4": "0"},  # connector 69
    "async": {"PDATA1": "Asynchronous", "PDATA4": "0"},  # connector 70
    "reply": {"PDATA1": "Synchronous", "PDATA4": "1"},  # connector 71
}
#: Not compared with EA's row: identity, the ends, where it is shown, and the geometry cache EA rewrites on save.
NOT_COMPARED = {"Connector_ID", "ea_guid", "Start_Object_ID", "End_Object_ID", "DiagramID", "SeqNo"}
GEOMETRY = {"Start_Edge", "End_Edge", "PtStartX", "PtStartY", "PtEndX", "PtEndY"}


def _sql_row(path, guid):
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM t_connector WHERE ea_guid = ?", (guid,)).fetchone()
    return dict(row)


@pytest.mark.parametrize("kind", ["sync", "async", "reply"])
def test_create_message_writes_ea_gui_row(nafv4_path, qea_copy, kind):
    path = qea_copy(nafv4_path)
    session = _open(path)
    result = session.create_message(P6, ASSET1, ASSET2, kind=kind)
    assert result.warnings == []
    session.commit()
    row = _sql_row(path, result.guid)
    expected = {**EA_MESSAGE_ROW, **EA_MESSAGE_KINDS[kind]}
    assert set(row) == set(expected) | NOT_COMPARED | GEOMETRY  # every column is compared or named here
    got = {c: v for c, v in row.items() if c in expected}
    got["PDATA5"] = re.sub(r"(?<![A-Za-z$])SY=-?\d+", "SY=*", got["PDATA5"])
    assert got == expected
    assert row["PDATA5"].startswith("SX=0;SY=0;")
    assert {c: row[c] for c in GEOMETRY} == dict.fromkeys(GEOMETRY, 0)  # a cache EA rewrites; API rows leave it 0
    with sqlite3.connect(path) as db:
        ids = dict(db.execute("SELECT ea_guid, Object_ID FROM t_object WHERE ea_guid IN (?, ?)", (ASSET1, ASSET2)))
        p6 = db.execute("SELECT Diagram_ID FROM t_diagram WHERE ea_guid = ?", (P6,)).fetchone()[0]
        links = db.execute("SELECT COUNT(*) FROM t_diagramlinks WHERE ConnectorID = ?", (row["Connector_ID"],))
        assert links.fetchone()[0] == 0  # no link row: a message is shown through DiagramID
    assert (row["Start_Object_ID"], row["End_Object_ID"]) == (ids[ASSET1], ids[ASSET2])
    assert row["DiagramID"] == p6 and row["SeqNo"] == 4


def test_create_message_name_and_self_message(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.create_message(P6, ASSET1, ASSET1, name="selfCall").guid
    row = _conn(session, guid)
    assert row.values["attr_name"] == "selfCall"
    assert row.values["attr_start_object_id"] == row.values["attr_end_object_id"]
    with pytest.raises(InvalidOperationError):
        session.create_message(P6, ASSET1, ASSET2, kind="found")


def test_create_message_refusals(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    count = len(list(session.working.records("t_connector")))
    with pytest.raises(InvalidOperationError, match="messages are shown on Sequence diagrams only"):
        session.create_message(L7, ASSET1, ASSET2)
    with pytest.raises(InvalidOperationError, match="both ends of the message must be lifelines on the diagram"):
        session.create_message(P6, ASSET1, MESSAGE)  # MESSAGE's element is not on p6
    assert len(list(session.working.records("t_connector"))) == count
    assert session.log == []


def test_create_message_numbering(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    last = session.create_message(P6, ASSET2, ASSET1, kind="reply").guid
    assert _conn(session, last).values["attr_seqno"] == 4
    first = session.create_message(P6, ASSET1, ASSET2, order=1).guid
    assert [_conn(session, g).values["attr_seqno"] for g in (first, MSG1, MSG2, MSG3, last)] == [1, 2, 3, 4, 5]


def test_create_message_undo_removes_the_row(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    guid = session.create_message(P6, ASSET1, ASSET2, order=1).guid
    assert [_conn(session, g).values["attr_seqno"] for g in (guid, MSG1, MSG2, MSG3)] == [1, 2, 3, 4]
    session.undo()
    assert session.working.get("t_connector", guid) is None
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, MSG2, MSG3)] == [1, 2, 3]


NOTE = "{584EF1AB-2B04-4715-A214-2EA03BA1F719}"  # a note on p6
FRAGMENT = "{1D767722-FAF4-4264-A66D-A8AED18CC004}"  # InteractionFragment1 on p6


def test_deleting_a_message_closes_the_numbering_gap(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    session.delete_connector(MSG1)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG2, MSG3)] == [1, 2]


def test_deleting_a_lifeline_renumbers_the_messages_left(nafv4_path, qea_copy):
    """A deleted lifeline takes its messages with it; the rest close up to 1..n in their order; undo puts every row
    back as it was."""
    session = _open(qea_copy(nafv4_path))
    lifeline = session.create_and_place(P6, "Model::p6", name="L3", type="Sequence").guid
    session.create_message(P6, ASSET1, lifeline, order=1)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, MSG2, MSG3)] == [2, 3, 4]
    before = {
        r.key: dict(r.values)
        for table in ("t_connector", "t_object", "t_diagramobjects")
        for r in session.working.records(table)
    }
    session.delete_element(lifeline)
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, MSG2, MSG3)] == [1, 2, 3]
    session.undo()
    after = {
        r.key: dict(r.values)
        for table in ("t_connector", "t_object", "t_diagramobjects")
        for r in session.working.records(table)
    }
    assert after == before


def test_creating_then_deleting_a_message_folds_to_nothing(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    made = session.run("create_message", actor="ui", join=True, diagram=P6, source=ASSET1, target=ASSET2, order=1)
    session.run("delete_connector", actor="ui", join=True, conn=made.guid)
    assert session.log == []
    assert session.changes().is_empty()
    assert [_conn(session, g).values["attr_seqno"] for g in (MSG1, MSG2, MSG3)] == [1, 2, 3]


@pytest.mark.parametrize("order", [0, -1, 5])
def test_message_order_must_be_in_range(nafv4_path, qea_copy, order):
    session = _open(qea_copy(nafv4_path))
    with pytest.raises(InvalidOperationError, match="order must be 1..4"):
        session.create_message(P6, ASSET1, ASSET2, order=order)
    new = session.connect(ASSET1, ASSET2, type="Message", name="New").guid
    with pytest.raises(InvalidOperationError, match="order must be 1..4"):
        session.show_message(P6, new, order=order)
    with pytest.raises(InvalidOperationError, match="order must be 1..3"):
        session.show_message(P6, MSG1, order=order - 1 if order == 5 else order)  # shown again: 1..n
    assert session.create_message(P6, ASSET1, ASSET2, order=4).guid  # last+1 is in range


@pytest.mark.parametrize("end", [NOTE, FRAGMENT])
def test_message_ends_must_be_lifelines(nafv4_path, qea_copy, end):
    session = _open(qea_copy(nafv4_path))
    with pytest.raises(InvalidOperationError, match="both ends of the message must be lifelines on the diagram"):
        session.create_message(P6, ASSET1, end)
    with pytest.raises(InvalidOperationError, match="both ends of the message must be lifelines on the diagram"):
        session.create_message(P6, end, ASSET1)
    other = session.connect(end, ASSET2, type="Message").guid
    with pytest.raises(InvalidOperationError, match="both ends of the message must be lifelines on the diagram"):
        session.show_message(P6, other)


def _message_paths(svg):
    """data-seq -> (x1, y1, x2, y2) of each message's arrow in a server SVG."""
    found = {}
    for match in re.finditer(
        r'<g class="seq-message" data-seq="(\d+)">\s*<path d="M ([-\d.]+),([-\d.]+)[^"]* L ([-\d.]+),([-\d.]+)"', svg
    ):
        found[int(match.group(1))] = tuple(float(v) for v in match.groups()[1:])
    return found


def test_created_message_renders_below_the_last(nafv4_path, qea_copy):
    from eaedit.diagrams.render import render_working

    session = _open(qea_copy(nafv4_path))
    before = _message_paths(render_working(session, [P6])[P6].svg)
    session.create_message(P6, ASSET1, ASSET2)
    after = _message_paths(render_working(session, [P6])[P6].svg)
    assert {n: after[n] for n in before} == before  # the stored ones stay where EA put them
    x1, y1, x2, y2 = after[4]
    assert y1 == y2 == max(p[1] for p in before.values()) + 40
    assert x1 != x2 and 0 not in (x1, x2)  # from lifeline to lifeline
