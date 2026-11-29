"""Combined fragment operands, as EA 16's GUI edits them (values copied from its rows as literals).

EA keeps a fragment's operands in a ``t_xref`` row ``Partitions``, one ``@PAR;Name=..;Size=..;GUID=..;@ENDPAR;`` each,
the bottom operand first."""

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from eaedit import InvalidOperationError, Session
from eaedit.ops.diagrams import fragment_operands

DATA = Path(__file__).resolve().parents[1] / "data"
FIXED = datetime(2026, 1, 2, 3, 4, 5)
FRAGMENT = "{1D767722-FAF4-4264-A66D-A8AED18CC004}"  # InteractionFragment1 on p6 (nafv4.qea), no operands
ASSET1 = "{787820BD-43DC-424c-81C3-BA7A076C417C}"

#: The probe fragment's operands before the GUI edits (two, made through EA's API), then after each step.
START = (
    "@PAR;Name=[else];Size=70;GUID={6168B61A-96FF-4a5a-9966-869BEE23088B};@ENDPAR;"
    "@PAR;Name=[x > 0];Size=75;GUID={60DBC081-D7A8-4e4e-A9BC-30B28CE71D7F};@ENDPAR;"
)
ADDED = (  # step 6: "x > 2" added; EA minted {1447FF9B-4939-4e41-84DE-ECE4E698B966}
    "@PAR;Name=x > 2;Size=40;GUID={NEW};@ENDPAR;"
    "@PAR;Name=[else];Size=70;GUID={6168B61A-96FF-4a5a-9966-869BEE23088B};@ENDPAR;"
    "@PAR;Name=[x > 0];Size=75;GUID={60DBC081-D7A8-4e4e-A9BC-30B28CE71D7F};@ENDPAR;"
)
GUARDED = (  # step 7: the guard [x > 0] edited to "ready"
    "@PAR;Name=x > 2;Size=40;GUID={1447FF9B-4939-4e41-84DE-ECE4E698B966};@ENDPAR;"
    "@PAR;Name=[else];Size=70;GUID={6168B61A-96FF-4a5a-9966-869BEE23088B};@ENDPAR;"
    "@PAR;Name=ready;Size=75;GUID={60DBC081-D7A8-4e4e-A9BC-30B28CE71D7F};@ENDPAR;"
)
MOVED = (  # step 8 (a divider dragged: EA re-laid the diagram out; not offered)
    "@PAR;Name=x > 2;Size=40;GUID={1447FF9B-4939-4e41-84DE-ECE4E698B966};@ENDPAR;"
    "@PAR;Name=[else];Size=70;GUID={6168B61A-96FF-4a5a-9966-869BEE23088B};@ENDPAR;"
    "@PAR;Name=ready;Size=110;GUID={60DBC081-D7A8-4e4e-A9BC-30B28CE71D7F};@ENDPAR;"
)
DELETED = (  # step 9: "x > 2" deleted, its 40 px go to [else]
    "@PAR;Name=[else];Size=110;GUID={6168B61A-96FF-4a5a-9966-869BEE23088B};@ENDPAR;"
    "@PAR;Name=ready;Size=110;GUID={60DBC081-D7A8-4e4e-A9BC-30B28CE71D7F};@ENDPAR;"
)
X_GT_2 = "{1447FF9B-4939-4e41-84DE-ECE4E698B966}"
X_GT_0 = "{60DBC081-D7A8-4e4e-A9BC-30B28CE71D7F}"
ELSE = "{6168B61A-96FF-4a5a-9966-869BEE23088B}"


def _model(tmp_path, description: str | None) -> Path:
    """nafv4.qea with p6's fragment given a Partitions row holding ``description`` (EA's columns), when not None."""
    path = tmp_path / "model.qea"
    shutil.copyfile(DATA / "nafv4.qea", path)
    if description is not None:
        with sqlite3.connect(path) as db:
            db.execute(
                "INSERT INTO t_xref (XrefID, Name, Type, Visibility, Partition, Description, Client, Supplier)"
                " VALUES (?, 'Partitions', 'element property', 'Public', '0', ?, ?, '<none>')",
                ("{DA132644-30AA-403f-B26F-D5AEC5061397}", description, FRAGMENT),
            )
    return path


def _open(path):
    return Session.open(path, policy="off", clock=lambda: FIXED, author="tester")


def _stored(path):
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        xrefs = [
            dict(r) for r in db.execute("SELECT * FROM t_xref WHERE Name = 'Partitions' AND Client = ?", (FRAGMENT,))
        ]
        bottom = db.execute(
            "SELECT d.RectBottom FROM t_diagramobjects d JOIN t_object o USING (Object_ID) WHERE o.ea_guid = ?",
            (FRAGMENT,),
        ).fetchone()[0]
    return xrefs, bottom


def test_add_operand_as_ea_gui(tmp_path):
    path = _model(tmp_path, START)
    session = _open(path)
    result = session.add_operand(FRAGMENT, "x > 2")
    assert result.warnings == []
    session.commit()
    (xref,), bottom = _stored(path)
    assert xref["Description"] == ADDED.replace("{NEW}", result.guid)
    assert bottom == -475 - 40  # EA: the fragment grows by the new operand's 40 px
    # top to bottom: the new operand is drawn last
    assert [g for _, g, _ in fragment_operands(_open(path), FRAGMENT)] == ["[x > 0]", "[else]", "x > 2"]


def test_update_operand_guard_as_ea_gui(tmp_path):
    path = _model(tmp_path, ADDED.replace("{NEW}", X_GT_2))
    session = _open(path)
    session.update_operand(FRAGMENT, X_GT_0, "ready")
    session.commit()
    (xref,), bottom = _stored(path)
    assert xref["Description"] == GUARDED and bottom == -475


def test_delete_operand_as_ea_gui(tmp_path):
    path = _model(tmp_path, MOVED)
    session = _open(path)
    result = session.delete_operand(FRAGMENT, X_GT_2)
    assert result.warnings == []
    session.commit()
    (xref,), bottom = _stored(path)
    assert xref["Description"] == DELETED and bottom == -475  # the fragment keeps its height


def test_first_operand_creates_the_partitions_row(tmp_path):
    path = _model(tmp_path, None)
    session = _open(path)
    result = session.add_operand(FRAGMENT, "ok")
    assert [w.code for w in result.warnings] == ["unverified-default"]
    session.commit()
    (xref,), bottom = _stored(path)
    assert {k: xref[k] for k in ("Name", "Type", "Visibility", "Partition", "Client", "Supplier")} == {
        "Name": "Partitions",
        "Type": "element property",
        "Visibility": "Public",
        "Partition": "0",
        "Client": FRAGMENT,
        "Supplier": "<none>",
    }
    assert xref["Description"] == f"@PAR;Name=ok;Size=40;GUID={result.guid};@ENDPAR;" and bottom == -515


def test_unobserved_deletes_warn(tmp_path):
    session = _open(_model(tmp_path, START))
    # the topmost operand ([x > 0], last stored) gives its height to the one below it
    result = session.delete_operand(FRAGMENT, X_GT_0)
    assert [w.code for w in result.warnings] == ["unverified-default"]
    assert fragment_operands(session, FRAGMENT) == [(ELSE, "[else]", 145)]
    # the only one left: the Partitions row goes
    result = session.delete_operand(FRAGMENT, ELSE)
    assert [w.code for w in result.warnings] == ["unverified-default"]
    assert fragment_operands(session, FRAGMENT) == []
    assert not [x for x in session.working.records("t_xref") if x.values.get("attr_name") == "Partitions"]


def test_operand_refusals_and_undo(tmp_path):
    session = _open(_model(tmp_path, START))
    with pytest.raises(InvalidOperationError, match="not a combined fragment"):
        session.add_operand(ASSET1, "x")
    with pytest.raises(InvalidOperationError, match="no operand"):
        session.update_operand(FRAGMENT, X_GT_2, "x")
    with pytest.raises(InvalidOperationError, match="no operand"):
        session.delete_operand(FRAGMENT, X_GT_2)
    with pytest.raises(InvalidOperationError, match="';'"):
        session.add_operand(FRAGMENT, "a;b")
    assert session.log == []
    session.add_operand(FRAGMENT, "x > 2")
    session.undo()
    assert fragment_operands(session, FRAGMENT) == [(X_GT_0, "[x > 0]", 75), (ELSE, "[else]", 70)]
    obj = next(o for o in session.working.records("t_diagramobjects") if o.values["attr_object_id"].key == FRAGMENT)
    assert obj.values["attr_rectbottom"] == -475


def test_operands_are_refused_on_xmi(tmp_path):
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    session = Session.open(path, policy="off")
    with pytest.raises(InvalidOperationError, match="not offered in an XMI export"):
        session.add_operand(FRAGMENT, "x")
    assert session.log == []
