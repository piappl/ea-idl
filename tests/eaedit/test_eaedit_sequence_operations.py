"""Sequence messages bound to operations, as EA 16's GUI writes them (values copied from its rows as literals)."""

import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from eaedit import InvalidOperationError, Session

DATA = Path(__file__).resolve().parents[1] / "data"
FIXED = datetime(2026, 1, 2, 3, 4, 5)
# nafv4-probe.qea: p6 (two Part lifelines, three messages) and class Alpha with operation compute
P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
ASSET1 = "{787820BD-43DC-424c-81C3-BA7A076C417C}"
ASSET2 = "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}"
MSG1 = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"  # Asset1 -> Asset2
MSG2 = "{CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39}"  # Asset2 -> Asset1
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
MID = "{06207E99-C2A1-4789-B474-745918A41194}"
COMPUTE = "{9CDDE8AC-8F54-4563-920E-DB709038AB1F}"

#: EA's GUI row for a message bound to operation doIt() (connector 72 of the probe), beyond the identity, ends,
#: diagram, number and geometry cache; PDATA5's label cache (LMT=CX=23:...) is not written by eaedit (a font metric).
EA_BOUND_ROW = {
    "Name": "compute()",  # EA: 'doIt()', the operation's name and brackets
    "Direction": "Source -> Destination",
    "Connector_Type": "Sequence",
    "SourceAccess": "Public",
    "DestAccess": "Public",
    "SourceContainment": "Unspecified",
    "SourceIsAggregate": 0,
    "SourceIsOrdered": 0,
    "DestContainment": "Unspecified",
    "DestIsAggregate": 0,
    "DestIsOrdered": 0,
    "HeadStyle": 0,
    "LineStyle": 0,
    "RouteStyle": 1,
    "IsBold": 0,
    "LineColor": -1,
    "VirtualInheritance": "0",
    "PDATA1": "Synchronous",
    "PDATA2": "retval=void;",
    "PDATA3": "Call",
    "PDATA4": "0",
    "SourceIsNavigable": 0,
    "DestIsNavigable": 1,
    "IsRoot": 0,
    "IsLeaf": 0,
    "SourceChangeable": "none",
    "DestChangeable": "none",
    "SourceTS": "instance",
    "DestTS": "instance",
    "StateFlags": "Activation=0;ExtendActivationUp=0;",
    "Target2": 0,
    "StyleEx": None,
    "SourceStyle": "Union=0;Derived=0;AllowDuplicates=0;Owned=0;Navigable=Non-Navigable;",
    "DestStyle": "Union=0;Derived=0;AllowDuplicates=0;Owned=0;Navigable=Navigable;",
}


@pytest.fixture
def path(tmp_path) -> Path:
    dest = tmp_path / "probe.qea"
    shutil.copyfile(DATA / "nafv4-probe.qea", dest)
    return dest


def _open(path):
    return Session.open(path, policy="off", clock=lambda: FIXED, author="tester")


def _classified(path):
    """A session where p6's Asset2 is classified by Alpha (which owns compute)."""
    session = _open(path)
    session.set_classifier(ASSET2, ALPHA)
    return session


def _conn(session, guid):
    return session.working.resolve(session.find(guid, kinds=("connector",)))


def _tags(session, table, owner_key):
    return [
        r for r in session.working.records(table) if getattr(r.values.get("attr_elementid"), "key", None) == owner_key
    ]


def test_bound_create_message_writes_ea_gui_rows(path):
    session = _classified(path)
    result = session.create_message(P6, ASSET1, ASSET2, operation=COMPUTE)
    assert result.warnings == []
    session.commit()
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        row = dict(db.execute("SELECT * FROM t_connector WHERE ea_guid = ?", (result.guid,)).fetchone())
        tags = [dict(t) for t in db.execute("SELECT * FROM t_connectortag WHERE ElementID = ?", (row["Connector_ID"],))]
        op_id = db.execute("SELECT OperationID FROM t_operation WHERE ea_guid = ?", (COMPUTE,)).fetchone()[0]
        op_tags = [dict(t) for t in db.execute("SELECT * FROM t_operationtag WHERE ElementID = ?", (op_id,))]
    assert {c: row[c] for c in EA_BOUND_ROW} == EA_BOUND_ROW
    assert row["PDATA5"] == "SX=0;SY=0;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;"
    # EA: Property operation_guid, VALUE the operation's ea_guid, no notes
    assert [(t["Property"], t["VALUE"], t["NOTES"]) for t in tags] == [("operation_guid", COMPUTE, None)]
    # EA: the operation gets an ea_guid tag naming itself, the first time it is bound
    assert [(t["Property"], t["VALUE"], t["NOTES"]) for t in op_tags] == [("ea_guid", COMPUTE, None)]


def test_second_binding_adds_no_operation_tag_and_rebinding_updates_the_tag(path):
    session = _classified(path)
    session.create_message(P6, ASSET1, ASSET2, operation=COMPUTE)
    second = session.create_message(P6, ASSET1, ASSET2, operation="compute").guid  # by name
    assert len(_tags(session, "t_operationtag", COMPUTE)) == 1
    assert [t.values["attr_value"] for t in _tags(session, "t_connectortag", second)] == [COMPUTE]
    # an unbound message bound afterwards: the same rows, StateFlags left as they were
    plain = session.create_message(P6, ASSET1, ASSET2).guid
    session.set_message_operation(plain, COMPUTE)
    row = _conn(session, plain)
    assert row.values["attr_name"] == "compute()" and row.values["attr_stateflags"] == "Activation=0;"
    assert [t.values["attr_value"] for t in _tags(session, "t_connectortag", plain)] == [COMPUTE]
    session.set_message_operation(plain, COMPUTE)  # again: still one tag
    assert len(_tags(session, "t_connectortag", plain)) == 1


def test_arguments_and_assign_to(path):
    session = _classified(path)
    guid = session.create_message(P6, ASSET1, ASSET2, operation=COMPUTE).guid
    session.set_message_arguments(guid, arguments="42", assign_to="r")
    row = _conn(session, guid)
    # EA: StyleEx NULL -> 'paramvalues=42;', PDATA2 'retval=void;' -> 'retval=void;retatt=r;'
    assert row.values["attr_styleex"] == "paramvalues=42;"
    assert row.values["attr_pdata2"] == "retval=void;retatt=r;"
    session.set_message_arguments(guid, arguments="1, 2")  # assign-to left alone
    row = _conn(session, guid)
    assert row.values["attr_styleex"] == "paramvalues=1, 2;" and row.values["attr_pdata2"] == "retval=void;retatt=r;"
    session.set_message_arguments(guid, arguments="", assign_to="")
    row = _conn(session, guid)
    assert row.values["attr_styleex"] is None and row.values["attr_pdata2"] == "retval=void;"


def test_inherited_operation_binds(path):
    session = _open(path)
    session.connect(MID, ALPHA, type="Generalization")
    session.set_classifier(ASSET2, MID)
    guid = session.create_message(P6, ASSET1, ASSET2, operation=COMPUTE).guid
    assert _conn(session, guid).values["attr_name"] == "compute()"


def test_binding_refusals(path):
    session = _open(path)
    with pytest.raises(InvalidOperationError, match="has no classifier"):
        session.create_message(P6, ASSET1, ASSET2, operation=COMPUTE)
    session.set_classifier(ASSET2, ZETA)
    with pytest.raises(InvalidOperationError, match="not an operation of 'Zeta'"):
        session.create_message(P6, ASSET1, ASSET2, operation=COMPUTE)
    with pytest.raises(InvalidOperationError, match="no operation 'compute'"):
        session.create_message(P6, ASSET1, ASSET2, operation="compute")
    session.set_classifier(ASSET2, ALPHA)
    with pytest.raises(InvalidOperationError, match="name or operation, not both"):
        session.create_message(P6, ASSET1, ASSET2, name="x", operation=COMPUTE)
    with pytest.raises(InvalidOperationError, match="not bound to an operation"):
        session.set_message_arguments(MSG1, arguments="1")
    count = len(list(session.working.records("t_connector")))
    assert len(list(session.working.records("t_connectortag"))) == 3  # the probe's URI tags only
    assert count == len(list(session.working.records("t_connector")))


def test_undo_removes_the_message_and_tags(path):
    session = _classified(path)
    tags = len(list(session.working.records("t_connectortag")))
    guid = session.create_message(P6, ASSET1, ASSET2, operation=COMPUTE).guid
    session.undo()
    assert session.working.get("t_connector", guid) is None
    assert len(list(session.working.records("t_connectortag"))) == tags
    assert list(session.working.records("t_operationtag")) == []
    plain = session.create_message(P6, ASSET1, ASSET2).guid
    session.set_message_operation(plain, COMPUTE)
    session.undo()
    assert _conn(session, plain).values["attr_name"] is None
    assert _tags(session, "t_connectortag", plain) == []


def test_message_operations_lists_the_target_classifier_and_parents(path):
    from eaedit.ops.diagrams import message_operations

    session = _open(path)
    session.connect(MID, ALPHA, type="Generalization")
    session.set_classifier(ASSET2, MID)
    plain = session.create_message(P6, ASSET1, ASSET2).guid
    assert message_operations(session, plain) == [(COMPUTE, "compute()", "Alpha")]
    assert message_operations(session, MSG2) == []  # to Asset1, which has no classifier


# --- classes as lifelines (EA's "paste as instance / as link" when a class is dropped on a sequence diagram) ---

L7 = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}"  # a class diagram
P6_PACKAGE = "{2C45CBAF-87B9-46b2-B01C-8A04E5964CD4}"
#: EA's GUI row for a class dropped as an instance (object 93 of the probe), beyond identity, author, dates, package
#: and the classifier's ids.
EA_INSTANCE_ROW = {
    "Object_Type": "Object",
    "Diagram_ID": 0,
    "Name": None,
    "Alias": None,
    "Version": "1.0",
    "Note": None,
    "Stereotype": None,
    "NType": 0,
    "Complexity": "1",
    "Effort": 0,
    "Style": None,
    "Backcolor": -1,
    "BorderStyle": 0,
    "BorderWidth": -1,
    "Fontcolor": -1,
    "Bordercolor": -1,
    "Status": "Proposed",
    "Abstract": "0",
    "Tagged": 0,
    "PDATA1": None,
    "PDATA2": None,
    "PDATA3": None,
    "PDATA4": None,
    "PDATA5": None,
    "Concurrency": None,
    "Visibility": None,
    "Persistence": None,
    "Cardinality": None,
    "GenType": "Java",
    "GenFile": None,
    "Header1": None,
    "Header2": None,
    "Phase": "1.0",
    "Scope": "Public",
    "GenOption": None,
    "GenLinks": None,
    "ParentID": 0,
    "RunState": None,
    "TPos": None,
    "IsRoot": 0,
    "IsLeaf": 0,
    "IsSpec": 0,
    "IsActive": 0,
    "StateFlags": None,
    "PackageFlags": None,
    "Multiplicity": None,
    "StyleEx": None,
    "ActionFlags": None,
    "EventFlags": None,
}
NOT_COMPARED_OBJECT = {
    "Object_ID", "ea_guid", "Author", "CreatedDate", "ModifiedDate", "Package_ID", "Classifier", "Classifier_guid"
}  # fmt: skip
#: EA's diagram object style for a class placed as a lifeline (after the DUID).
EA_LINK_STYLE = "NSL=0;BCol=-1;BFol=-1;LCol=-1;LWth=-1;fontsz=0;bold=0;black=0;italic=0;ul=0;charset=0;pitch=0;"


def _p6_objects(path):
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        p6 = db.execute("SELECT Diagram_ID FROM t_diagram WHERE ea_guid = ?", (P6,)).fetchone()[0]
        rows = db.execute("SELECT o.ea_guid AS guid, d.* FROM t_diagramobjects d JOIN t_object o USING (Object_ID)"
                          " WHERE d.Diagram_ID = ?", (p6,))  # fmt: skip
        return {r["guid"]: dict(r) for r in rows}


def _new_object_rows(path, before):
    after = _p6_objects(path)
    (new,) = set(after) - set(before)
    # EA: the new object is in front (Sequence 1) and every other one moves back one
    assert {g: after[g]["Sequence"] for g in before} == {g: r["Sequence"] + 1 for g, r in before.items()}
    return new, after[new]


def test_create_instance_lifeline_writes_ea_gui_rows(path):
    before = _p6_objects(path)
    session = _open(path)
    result = session.create_instance_lifeline(P6, ALPHA)
    assert result.warnings == []
    session.commit()
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        row = dict(db.execute("SELECT * FROM t_object WHERE ea_guid = ?", (result.guid,)).fetchone())
        alpha_id = db.execute("SELECT Object_ID FROM t_object WHERE ea_guid = ?", (ALPHA,)).fetchone()[0]
        package = db.execute("SELECT Package_ID FROM t_package WHERE ea_guid = ?", (P6_PACKAGE,)).fetchone()[0]
    assert set(row) == set(EA_INSTANCE_ROW) | NOT_COMPARED_OBJECT
    assert {c: row[c] for c in EA_INSTANCE_ROW} == EA_INSTANCE_ROW
    assert (row["Classifier"], row["Classifier_guid"], row["Package_ID"]) == (alpha_id, ALPHA, package)
    guid, obj = _new_object_rows(path, before)
    assert guid == result.guid
    # laid out as a lifeline: 90 wide, at the top margin, down to the others' bottom, right of the rightmost
    assert (obj["RectTop"], obj["RectBottom"], obj["RectRight"] - obj["RectLeft"]) == (-50, -405, 90)
    assert obj["RectLeft"] == 646 + 30  # right of the rightmost lifeline or note (a note ends at 646)
    assert obj["Sequence"] == 1 and re.fullmatch(r"DUID=[0-9A-F]{8};", obj["ObjectStyle"])


def test_place_lifeline_writes_ea_gui_row(path):
    before = _p6_objects(path)
    session = _open(path)
    duid = session.place_lifeline(P6, ALPHA, at=[250, 300]).guid
    session.commit()
    guid, obj = _new_object_rows(path, before)
    assert guid == ALPHA
    assert obj["ObjectStyle"] == f"DUID={duid};{EA_LINK_STYLE}"
    # at gives the left only: every lifeline starts at the margin
    assert (obj["RectLeft"], obj["RectTop"], obj["RectRight"], obj["RectBottom"]) == (250, -50, 340, -405)
    assert obj["Sequence"] == 1


def test_class_lifeline_refusals_and_undo(path):
    session = _open(path)
    with pytest.raises(InvalidOperationError, match="Sequence diagrams only"):
        session.place_lifeline(L7, ALPHA)
    with pytest.raises(InvalidOperationError, match="Sequence diagrams only"):
        session.create_instance_lifeline(L7, ALPHA)
    with pytest.raises(InvalidOperationError, match="only a class"):
        session.place_lifeline(P6, ASSET1)
    with pytest.raises(InvalidOperationError, match="only a class"):
        session.create_instance_lifeline(P6, ASSET1)
    assert session.log == []
    objects = {r.key: r.values["attr_sequence"] for r in session.working.records("t_diagramobjects")}
    count = len(list(session.working.records("t_object")))
    session.create_instance_lifeline(P6, ALPHA)
    session.place_lifeline(P6, ALPHA)
    session.undo()
    session.undo()
    assert {r.key: r.values["attr_sequence"] for r in session.working.records("t_diagramobjects")} == objects
    assert len(list(session.working.records("t_object"))) == count


def test_instance_lifeline_takes_a_message_bound_to_its_classifier(path):
    session = _open(path)
    instance = session.create_instance_lifeline(P6, ALPHA).guid
    guid = session.create_message(P6, ASSET1, instance, operation=COMPUTE).guid
    assert _conn(session, guid).values["attr_name"] == "compute()"
    session.place_lifeline(P6, ALPHA)  # the class itself: its own operations
    guid = session.create_message(P6, ASSET1, ALPHA, operation="compute").guid
    assert _conn(session, guid).values["attr_name"] == "compute()"


def test_set_classifier_on_a_lifeline(path):
    session = _open(path)
    lifeline = session.create_and_place(P6, P6_PACKAGE, name="Life", type="Sequence").guid
    result = session.set_classifier(lifeline, ALPHA)
    assert result.warnings == []  # EA's GUI classifies a Sequence lifeline (Ctrl+L)
    row = session.working.resolve(session.find(lifeline, kinds=("element",)))
    assert row.values["attr_classifier"].key == ALPHA and row.values["attr_classifier_guid"] == ALPHA
