"""Revert of any single logged operation: as if it had never run, or refused naming the change that depends on it."""

from datetime import datetime, timedelta

import pytest

from eacore.report import to_json
from eaedit import InvalidOperationError, NotFoundError, Session
from eaedit.changefile import load, replay
from eaedit.mcp.workspace import Config, Workspace
from eaedit.resolve import find, guid_of

DATA = "Model::core::data"
STORE = "Model::core::data::Store"
MESSAGE = "Model::core::message::Message"


def _ticking():
    """A clock that moves a minute per call, so each operation's rows carry a time of their own."""
    now = [datetime(2026, 1, 2, 3, 4, 5)]

    def clock():
        now[0] += timedelta(minutes=1)
        return now[0]

    return clock


def _open(path, **extra):
    return Session.open(path, clock=_ticking(), author="tester", policy=extra.pop("policy", "off"), **extra)


def _name(session, guid):
    return session.working.resolve(find(session.working, guid)).values["attr_name"]


def _state(session):
    return (to_json(session.changes()), list(session.log), session.version, list(session.warnings))


@pytest.fixture
def path(nafv4_path, qea_copy):
    return qea_copy(nafv4_path)


def test_revert_middle_rename_equals_never_run(path, nafv4_path, qea_copy):
    session = _open(path)
    store = guid_of(session.working.resolve(session.find(STORE)))
    session.update_element(el=STORE, notes="first")
    session.update_element(el=STORE, name="Shop")
    session.update_element(el=store, notes="third")
    version = session.version
    first, _, third = session.log
    reverted = session.revert(1)
    assert reverted.name == "update_element" and reverted.args["name"] == "Shop"
    assert [op.args for op in session.log] == [{"el": STORE, "notes": "first"}, {"el": store, "notes": "third"}]
    assert _name(session, store) == "Store"
    assert session.version > version
    # the same as a session that ran only the first and third, at the times they ran
    other = _open(qea_copy(nafv4_path, "other.qea"))
    replay(other, [first, third])
    assert to_json(session.changes()) == to_json(other.changes())
    assert first.at != third.at  # the times are each operation's own, so the comparison covers them


def test_revert_create_a_later_rename_needs_is_refused(path):
    session = _open(path)
    guid = session.create_element(package=DATA, name="Fresh", type="Class").guid
    session.update_element(el=STORE, notes="unrelated")
    session.update_element(el=guid, name="Renamed")
    working, before = session.working, _state(session)
    with pytest.raises(InvalidOperationError, match=r"change 3 \(update_element\) depends on it: ") as exc:
        session.revert(0)
    assert guid in str(exc.value)
    assert session.working is working
    assert _state(session) == before
    assert _name(session, guid) == "Renamed"
    # the session still runs and undoes as before
    session.undo()
    assert _name(session, guid) == "Fresh"


def test_revert_keeps_guids_of_later_creates(path):
    session = _open(path)
    session.update_element(el=STORE, notes="gone soon")
    first = session.create_element(package=DATA, name="One", type="Class").guid
    attr = session.add_attribute(el=first, name="a", type="long").guid
    session.revert(0)
    assert [op.name for op in session.log] == ["create_element", "add_attribute"]
    assert _name(session, first) == "One"
    assert session.working.resolve(find(session.working, attr)).values["attr_name"] == "a"
    # replay passes each create's GUID as its argument (so it is not minted again)
    assert session.log[0].args["guid"] == first and session.log[1].args["guid"] == attr


def test_revert_keeps_the_logged_default_name(path):
    session = _open(path)
    diagram = next(
        guid_of(d) for d in session.working.records("t_diagram") if d.values.get("attr_package_id") is not None
    )
    package = session.working.resolve(session.working.get("t_diagram", diagram).values["attr_package_id"])
    session.update_element(el=STORE, notes="gone soon")
    guid = session.create_and_place(package=guid_of(package), diagram=diagram, type="Class").guid
    name = _name(session, guid)
    session.revert(0)
    assert _name(session, guid) == name
    assert session.log[0].args["name"] == name


def test_revert_agent_op(path):
    session = _open(path)
    session.run("update_element", actor="ui", el=STORE, notes="by the browser")
    session.run("update_element", actor="mcp:agent", el=STORE, name="Shop")
    session.run("update_element", actor="ui", el=MESSAGE, notes="later")
    session.revert(1)
    assert [op.actor for op in session.log] == ["ui", "ui"]
    store = guid_of(session.working.resolve(session.find(STORE)))
    assert _name(session, store) == "Store"


def test_revert_op_with_follow_ons(path):
    session = _open(path)
    session.update_element(el=MESSAGE, notes="kept")
    session.update_attribute(attr=f"{STORE}.one", name="uno")  # renames the linked association's role too
    session.update_element(el=STORE, notes="kept too")
    session.revert(1)
    assert [op.name for op in session.log] == ["update_element", "update_element"]
    assert session.working.resolve(find(session.working, f"{STORE}.one")) is not None
    roles = {c.values.get("attr_destrole") for c in session.working.records("t_connector")}
    assert "uno" not in roles


def test_revert_under_a_narrow_focus_replays_with_the_same_scope(path):
    session = _open(path, focus=[DATA], policy="package")
    store = guid_of(session.working.resolve(session.find(STORE)))
    session.update_element(el=STORE, notes="one")
    session.update_element(el=store, name="Shop")
    session.revert(0)
    assert _name(session, store) == "Shop" and len(session.log) == 1
    assert session.scope.policy == "package" and session.scope.focus


def test_revert_last_op_is_like_undo(path):
    session = _open(path)
    session.update_element(el=STORE, name="Shop")
    session.revert(0)
    assert session.log == [] and session.working.same_records(session.original)


@pytest.mark.parametrize("index", [-1, 2, 5])
def test_revert_index_out_of_range(path, index):
    session = _open(path)
    session.update_element(el=STORE, notes="a")
    session.update_element(el=STORE, notes="b")
    before = _state(session)
    with pytest.raises(NotFoundError, match="no change"):
        session.revert(index)
    assert _state(session) == before


def test_workspace_revert_saves_working_file(path, tmp_path):
    workspace = Workspace(Config(model=path, out_dir=tmp_path / "out"))
    workspace.open_session()
    workspace.run("update_element", {"el": STORE, "notes": "a"}, actor="ui")
    workspace.run("update_element", {"el": STORE, "name": "Shop"}, actor="mcp:x")
    assert workspace.revert(0).name == "update_element"
    saved = load(workspace.working_file)
    assert [(op.args, op.actor) for op in saved] == [({"el": STORE, "name": "Shop"}, "mcp:x")]
    workspace.discard()
