"""``batch``: several operations as one log entry, one undo, one revert; and free placement logged for replay."""

from datetime import datetime

import pytest

from eacore.records import Ref
from eacore.report import to_json
from eaedit import EaeditError, InvalidOperationError, Session
from eaedit.changefile import load, replay, save
from eaedit.diagrams.geometry import from_ea
from eaedit.resolve import guid_of

FIXED = datetime(2026, 1, 2, 3, 4, 5)
L7 = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}"
MESSAGE = "{308FD88F-3514-4a20-942B-5CF2F35B042F}"
DATA = "Model::core::data"


def _open(path):
    return Session.open(path, policy="off", clock=lambda: FIXED, author="tester")


def _links(session):
    ref = Ref("t_diagram", L7)
    return [r for r in session.working.records("t_diagramlinks") if r.values["attr_diagramid"] == ref]


def _hide_all(session):
    connectors = [r.key[1] for r in _links(session)]
    return [{"op": "hide_connector", "args": {"diagram": L7, "connector": c.key}} for c in connectors]


def test_batch_is_one_log_entry_and_one_undo(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    steps = _hide_all(session)
    assert len(steps) >= 2
    result = session.batch(ops=steps)
    assert result.guid is None and len(result.results) == len(steps)
    assert [op.name for op in session.log] == ["batch"]
    assert all(r.values["attr_hidden"] == 1 for r in _links(session))
    session.undo()
    assert session.log == [] and not session.changes()
    assert all(not r.values.get("attr_hidden") for r in _links(session))


def test_batch_failure_rolls_back_every_step(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    steps = _hide_all(session)
    steps.insert(
        1, {"op": "hide_connector", "args": {"diagram": L7, "connector": "{00000000-0000-0000-0000-000000000000}"}}
    )
    with pytest.raises(EaeditError, match="nothing matches"):
        session.batch(ops=steps)
    assert session.log == [] and not session.changes()


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ([], "non-empty"),
        ([{"op": "batch", "args": {"ops": []}}], "cannot hold another batch"),
        ([{"op": "no_such_op", "args": {}}], "unknown operation 'no_such_op'"),
        ([{"op": "hide_connector", "args": {"diagram": L7}}], "operation 1 (hide_connector)"),
        ([{"op": "hide_connector", "args": [1]}], "args must be a mapping"),
        (["hide_connector"], "must be {op"),
    ],
)
def test_batch_refuses_bad_steps(nafv4_path, qea_copy, steps, message):
    session = _open(qea_copy(nafv4_path))
    with pytest.raises(InvalidOperationError) as raised:
        session.batch(ops=steps)
    assert message in str(raised.value)
    assert session.log == [] and not session.changes()


def test_batch_replays_identically(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    package = guid_of(first.working.resolve(first.find(DATA, kinds=("package",))))
    first.batch(
        ops=[
            {"op": "create_and_place", "args": {"diagram": L7, "package": package, "type": "Class"}},
            {"op": "create_element", "args": {"package": package, "name": "Plain"}},
            *_hide_all(first),
        ]
    )
    [logged] = first.log
    inner = logged.args["ops"][0]["args"]
    # what the inner create_and_place decided itself is logged in its own arguments
    assert inner["name"] == "NewClass1" and len(inner["rect"]) == 4
    path = tmp_path / "changes.yaml"
    save(first, path)
    second = _open(qea_copy(nafv4_path, "b.qea"))
    replay(second, path)
    assert to_json(second.changes()) == to_json(first.changes())
    assert [op.args for op in second.log] == [op.args for op in load(path)]
    assert second.log[0].created == logged.created


def test_free_placement_is_logged_and_replays(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    package = guid_of(first.working.resolve(first.find(DATA, kinds=("package",))))
    first.place(diagram=L7, element=f"{DATA}::Store")
    guid = first.create_and_place(diagram=L7, package=package, name="Placed", type="Class").guid
    assert len(first.log[0].args["rect"]) == 4
    assert first.log[1].args["rect"] == list(_rect(first, guid))
    path = tmp_path / "changes.yaml"
    save(first, path)
    same = _open(qea_copy(nafv4_path, "b.qea"))
    replay(same, path)
    assert to_json(same.changes()) == to_json(first.changes())
    # on a diagram with another object in the free spot, the logged rect still wins
    other = _open(qea_copy(nafv4_path, "c.qea"))
    obstacle = other.create_element(package=package, name="Obstacle").guid
    other.place(diagram=L7, element=obstacle)
    replay(other, path)
    assert _rect(other, guid) == _rect(first, guid)


def _rect(session, guid):
    [rect] = [
        from_ea(o.values)
        for o in session.working.records("t_diagramobjects")
        if o.values["attr_diagram_id"] == Ref("t_diagram", L7) and o.values["attr_object_id"] == Ref("t_object", guid)
    ]
    return rect


def test_create_and_place_default_name_replays_from_a_file(nafv4_path, qea_copy, tmp_path):
    """The name create_and_place picks itself goes into the change file, so a replay on a base where that name is
    taken still names the element as it was named."""
    first = _open(qea_copy(nafv4_path, "a.qea"))
    package = guid_of(first.working.resolve(first.find(DATA, kinds=("package",))))
    guid = first.create_and_place(diagram=L7, package=package, type="Class").guid
    path = tmp_path / "changes.yaml"
    save(first, path)
    assert load(path)[0].args["name"] == "NewClass1"
    other = _open(qea_copy(nafv4_path, "b.qea"))
    other.create_element(package=package, name="NewClass1")  # deciding again would now pick NewClass2
    replay(other, path)
    assert other.working.resolve(other.find(guid)).values["attr_name"] == "NewClass1"
