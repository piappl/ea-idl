import sqlite3
from datetime import datetime

import pytest
import yaml

from eacore.records import Ref
from eacore.report import to_json
from eaedit import InvalidOperationError, ScopeError, Session
from eaedit import changefile
from eaedit.changefile import replay, save
from eaedit.mcp.workspace import Config, Workspace
from eaedit.ops import query
from eaedit.resolve import find, guid_of

FIXED = datetime(2026, 1, 2, 3, 4, 5)
STORE = "Model::core::data::Store"
IDENTIFIER = "Model::core::common::types::Identifier"
MESSAGE = "Model::core::message::Message"


def _open(path):
    return Session.open(path, clock=lambda: FIXED, author="tester", policy="off")


def _attr(session, owner, name):
    return session.working.resolve(find(session.working, f"{owner}.{name}"))


def _link(session, owner, name):
    return query.attribute_link(session, _attr(session, owner, name))


def _linked(session, owner, name):
    return query.linked_association(session, _attr(session, owner, name))


def _conn(session, guid):
    return session.working.resolve(find(session.working, guid)).values


def _gone(session, guid):
    return all(guid_of(c) != guid for c in session.working.records("t_connector"))


def _connectors(session):
    return {c.key: c.values for c in session.working.records("t_connector")}


def _attr_names(session):
    return sorted(
        (str(a.values["attr_object_id"]), a.values["attr_name"]) for a in session.working.records("t_attribute")
    )


def _codes(result, code):
    return [w for w in result.warnings if w.code == code]


def _key(session, identifier):
    return Ref("t_object", find(session.working, identifier).key)


@pytest.fixture
def session(nafv4_path, qea_copy):
    return _open(qea_copy(nafv4_path))


def test_link_creates_association(session):
    session.add_attribute(el=MESSAGE, name="ref", type=IDENTIFIER)
    assert _link(session, MESSAGE, "ref") == "unlinked"
    guid = session.link_attribute(attr=f"{MESSAGE}.ref").guid
    assert _link(session, MESSAGE, "ref") == "linked"
    conn = _conn(session, guid)
    assert conn["attr_connector_type"] == "Association"
    assert (conn["attr_destrole"], conn["attr_destcard"]) == ("ref", None)
    assert conn["attr_start_object_id"] == _key(session, MESSAGE)
    assert conn["attr_end_object_id"] == _key(session, IDENTIFIER)
    assert guid_of(_linked(session, MESSAGE, "ref")) == guid


def test_link_refuses_primitive_and_linked(session):
    session.add_attribute(el=MESSAGE, name="count", type="long")
    with pytest.raises(InvalidOperationError, match="primitive"):
        session.link_attribute(attr=f"{MESSAGE}.count")
    session.add_attribute(el=MESSAGE, name="mystery", type="NoSuchThing")
    with pytest.raises(InvalidOperationError, match="not a model element"):
        session.link_attribute(attr=f"{MESSAGE}.mystery")
    with pytest.raises(InvalidOperationError, match="already linked"):
        session.link_attribute(attr=f"{STORE}.one")
    assert not [
        c for c in session.working.records("t_connector") if c.values.get("attr_destrole") in ("count", "mystery")
    ]


def test_link_refuses_ambiguous(session):
    session.create_element(package="Model::core::data", name="Identifier", type="Class")
    session.add_attribute(el=MESSAGE, name="y", type="Identifier")
    assert _link(session, MESSAGE, "y") == "unknown"
    with pytest.raises(InvalidOperationError, match="ambiguous"):
        session.link_attribute(attr=f"{MESSAGE}.y")


def test_unlink_keeps_attribute(session):
    before = _attr_names(session)
    session.unlink_attribute(attr=f"{STORE}.one")
    assert _link(session, STORE, "one") == "unlinked"
    assert _attr_names(session) == before
    with pytest.raises(InvalidOperationError, match="not linked"):
        session.unlink_attribute(attr=f"{STORE}.one")


def test_rename_follows(session):
    conn = guid_of(_linked(session, STORE, "one"))
    result = session.update_attribute(attr=f"{STORE}.one", name="uno")
    assert _link(session, STORE, "uno") == "linked"
    assert _conn(session, conn)["attr_destrole"] == "uno"
    [warning] = _codes(result, "link-followed")
    assert warning.target == conn


def test_retype_retargets_and_drops(session):
    conn = guid_of(_linked(session, STORE, "one"))
    result = session.update_attribute(attr=f"{STORE}.one", type=MESSAGE)
    assert _conn(session, conn)["attr_end_object_id"] == _key(session, MESSAGE)
    assert _link(session, STORE, "one") == "linked"
    assert len(_codes(result, "link-followed")) == 1

    result = session.update_attribute(attr=f"{STORE}.one", type="long")
    assert _gone(session, conn)
    assert _link(session, STORE, "one") == "primitive"
    assert len(_codes(result, "link-deleted")) == 1


def test_retype_by_bare_unique_name_retargets(session):
    conn = guid_of(_linked(session, STORE, "one"))
    result = session.update_attribute(attr=f"{STORE}.one", type="MessageHeader")
    header = Ref("t_object", find(session.working, "Model::core::message::MessageHeader").key)
    assert _conn(session, conn)["attr_end_object_id"] == header
    assert _link(session, STORE, "one") == "linked"
    [warning] = _codes(result, "link-followed")
    assert "retargeted" in warning.message


def test_retype_by_ambiguous_bare_name_deletes(session):
    conn = guid_of(_linked(session, STORE, "one"))
    result = session.update_attribute(attr=f"{STORE}.one", type="Message")
    assert _gone(session, conn)
    [warning] = _codes(result, "link-deleted")
    assert "ambiguous" in warning.message and "elements named 'Message'" in warning.message


def test_retype_to_unknown_name_says_so(session):
    result = session.update_attribute(attr=f"{STORE}.one", type="NoSuchThing")
    [warning] = _codes(result, "link-deleted")
    assert "not a model element" in warning.message


def test_follow_on_under_connected_policy(nafv4_path, qea_copy):
    session = Session.open(
        qea_copy(nafv4_path), clock=lambda: FIXED, author="tester", focus=["Model::core::data"], policy="connected"
    )
    conn = guid_of(_linked(session, STORE, "one"))
    session.update_attribute(attr=f"{STORE}.one", name="uno")
    assert _conn(session, conn)["attr_destrole"] == "uno"
    session.update_attribute(attr=f"{STORE}.uno", type=MESSAGE)
    assert _conn(session, conn)["attr_end_object_id"] == _key(session, MESSAGE)


def test_follow_on_refused_under_package_policy(nafv4_path, qea_copy):
    session = Session.open(
        qea_copy(nafv4_path), clock=lambda: FIXED, author="tester", focus=["Model::core::data"], policy="package"
    )
    with pytest.raises(ScopeError, match="t_connector"):
        session.update_attribute(attr=f"{STORE}.one", name="uno")


def test_mult_follows(session):
    conn = guid_of(_linked(session, STORE, "one"))
    session.update_connector(conn=conn, target_card="1")
    result = session.update_attribute(attr=f"{STORE}.one", lower="0", upper="*")
    assert _conn(session, conn)["attr_destcard"] == "0..*"
    assert len(_codes(result, "link-followed")) == 1
    session.update_attribute(attr=f"{STORE}.one", upper="1")
    assert _conn(session, conn)["attr_destcard"] == "0..1"
    session.update_attribute(attr=f"{STORE}.one", lower="1", upper="5")
    assert _conn(session, conn)["attr_destcard"] == "1..5"


def test_mult_leaves_null_card_null(session):
    conn = guid_of(_linked(session, STORE, "one"))
    assert _conn(session, conn)["attr_destcard"] is None
    result = session.update_attribute(attr=f"{STORE}.one", lower="0", upper="*")
    assert _conn(session, conn)["attr_destcard"] is None
    assert not _codes(result, "link-followed")


def test_rename_and_retype_together(session):
    conn = guid_of(_linked(session, STORE, "one"))
    session.update_attribute(attr=f"{STORE}.one", name="uno", type=MESSAGE)
    values = _conn(session, conn)
    assert values["attr_destrole"] == "uno"
    assert values["attr_end_object_id"] == _key(session, MESSAGE)
    assert _link(session, STORE, "uno") == "linked"


def test_delete_removes_link_unless_kept(session):
    conn = guid_of(_linked(session, STORE, "one"))
    other = guid_of(_linked(session, STORE, "optional_one"))
    result = session.delete_attribute(attr=f"{STORE}.one")
    assert _gone(session, conn)
    assert len(_codes(result, "link-deleted")) == 1
    assert not _codes(result, "link-followed")  # a deletion has its own code
    session.delete_attribute(attr=f"{STORE}.optional_one", keep_association=True)
    assert not _gone(session, other)


def test_unlinked_untouched(session):
    session.add_attribute(el=MESSAGE, name="ref", type=IDENTIFIER)
    before = _connectors(session)
    result = session.update_attribute(attr=f"{MESSAGE}.ref", name="ref2", lower="0", upper="*")
    assert _connectors(session) == before
    assert not _codes(result, "link-followed")
    session.update_attribute(attr=f"{MESSAGE}.ref2", type=STORE)
    session.delete_attribute(attr=f"{MESSAGE}.ref2")
    assert _connectors(session) == before


def test_no_attribute_created(session):
    session.add_attribute(el=MESSAGE, name="ref", type=IDENTIFIER)
    expected = _attr_names(session)
    session.link_attribute(attr=f"{MESSAGE}.ref")
    session.connect(source=MESSAGE, target=STORE, type="Association", target_role="made_up")
    session.unlink_attribute(attr=f"{MESSAGE}.ref")
    assert _attr_names(session) == expected


def test_follow_on_is_one_logged_operation(session):
    session.update_attribute(attr=f"{STORE}.one", name="uno", lower="0", upper="*")
    assert [op.name for op in session.log] == ["update_attribute"]
    session.undo()
    assert _link(session, STORE, "one") == "linked"
    assert len(session.log) == 0


def test_ops_replay(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    first.add_attribute(el=MESSAGE, name="ref", type=IDENTIFIER, lower="0", upper="*")
    first.link_attribute(attr=f"{MESSAGE}.ref")
    first.update_attribute(attr=f"{STORE}.one", name="uno", type=MESSAGE)
    first.unlink_attribute(attr=f"{STORE}.optional_one")
    first.delete_attribute(attr=f"{STORE}.sequence_bound")
    changes = tmp_path / "changes.yaml"
    save(first, changes)
    second = _open(qea_copy(nafv4_path, "b.qea"))
    replay(second, changes)
    assert to_json(second.changes()) == to_json(first.changes())
    assert [op.name for op in second.log] == [op.name for op in first.log]


def _old_file(path, conn):
    """A change file as written before follow-ons existed: no ``follow_ons`` key."""
    ops = [
        {"op": "delete_attribute", "at": "2026-01-02 03:04:05", "args": {"attr": f"{STORE}.one"}, "created": []},
        {"op": "delete_connector", "at": "2026-01-02 03:04:05", "args": {"conn": conn}, "created": []},
    ]
    path.write_text(yaml.safe_dump({"eaedit": 1, "source": "x.qea", "author": "tester", "ops": ops}), encoding="utf-8")


def test_old_file_without_flag_replays_as_recorded(nafv4_path, qea_copy, tmp_path):
    probe = _open(qea_copy(nafv4_path, "probe.qea"))
    conn = guid_of(_linked(probe, STORE, "one"))
    # as recorded: the manual fix-up deleted the Association itself
    recorded = _open(qea_copy(nafv4_path, "rec.qea"))
    recorded.delete_attribute(attr=f"{STORE}.one", keep_association=True)
    recorded.delete_connector(conn=conn)
    old = tmp_path / "old.yaml"
    _old_file(old, conn)
    assert not changefile.follow_on_level(old)
    target = _open(qea_copy(nafv4_path, "target.qea"))
    replay(target, old)
    assert [op.name for op in target.log] == ["delete_attribute", "delete_connector"]
    assert to_json(target.changes()) == to_json(recorded.changes())
    assert not target.follow_ons
    # the session keeps recording in the old way: its file stays unflagged
    save(target, tmp_path / "again.yaml")
    assert not changefile.follow_on_level(tmp_path / "again.yaml")


def test_old_file_cannot_replay_into_a_session_with_operations(nafv4_path, qea_copy, tmp_path):
    old = tmp_path / "old.yaml"
    _old_file(old, "{00000000-0000-0000-0000-000000000000}")
    target = _open(qea_copy(nafv4_path))
    target.add_attribute(el=MESSAGE, name="ref", type=IDENTIFIER)
    with pytest.raises(InvalidOperationError, match="already has operations"):
        replay(target, old)
    assert target.follow_ons


def test_new_file_carries_flag_and_replays_with_follow_ons(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    conn = guid_of(_linked(first, STORE, "one"))
    first.update_attribute(attr=f"{STORE}.one", name="uno")
    first.delete_attribute(attr=f"{STORE}.optional_one")
    path = tmp_path / "new.yaml"
    save(first, path)
    assert changefile.follow_on_level(path)
    second = _open(qea_copy(nafv4_path, "b.qea"))
    replay(second, path)
    assert second.follow_ons
    assert _conn(second, conn)["attr_destrole"] == "uno"
    assert to_json(second.changes()) == to_json(first.changes())


def test_mcp_working_file_without_flag_resumes_with_old_behaviour(nafv4_path, qea_copy, tmp_path):
    path = qea_copy(nafv4_path)
    probe = _open(qea_copy(nafv4_path, "probe.qea"))
    conn = guid_of(_linked(probe, STORE, "one"))
    out = tmp_path / "out"
    out.mkdir()
    _old_file(out / "working.yaml", conn)
    ws = Workspace(Config(path, focus=["Model::core"], out_dir=out))
    result = ws.open_session(resume=True)
    assert (result.resumed, result.total) == (2, 2)
    assert not ws.session.follow_ons
    assert _gone(ws.session, conn)
    assert not changefile.follow_on_level(ws.working_file)  # re-saved without the flag
    ws.discard()
    # a new session writes the flag
    ws.open_session()
    ws.run("update_attribute", {"attr": f"{STORE}.optional_one", "name": "opt"})
    assert changefile.follow_on_level(ws.working_file)


def test_link_attribute_without_owner_is_refused(session):
    session.add_attribute(el=MESSAGE, name="ref", type=IDENTIFIER)
    record = _attr(session, MESSAGE, "ref")
    guid = guid_of(record)
    record.values["attr_object_id"] = None  # an orphan, as a damaged model may hold
    with pytest.raises(InvalidOperationError, match="no owner"):
        session.link_attribute(attr=guid)


def test_same_name_rename_does_not_follow(session):
    conn = guid_of(_linked(session, STORE, "one"))
    before = dict(_conn(session, conn))
    result = session.update_attribute(attr=f"{STORE}.one", name="one")
    assert not _codes(result, "link-followed")
    assert _conn(session, conn) == before


def test_flagged_file_cannot_replay_into_a_session_without_follow_ons(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    first.update_attribute(attr=f"{STORE}.one", name="uno")
    path = tmp_path / "new.yaml"
    save(first, path)
    target = _open(qea_copy(nafv4_path, "b.qea"))
    target.follow_ons = 0
    target.add_attribute(el=MESSAGE, name="ref", type=IDENTIFIER)
    with pytest.raises(InvalidOperationError, match="already has operations at level 0"):
        replay(target, path)
    assert not target.follow_ons and len(target.log) == 1


def test_flagged_file_into_an_empty_session_without_follow_ons_turns_them_on(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    conn = guid_of(_linked(first, STORE, "one"))
    first.update_attribute(attr=f"{STORE}.one", name="uno")
    path = tmp_path / "new.yaml"
    save(first, path)
    target = _open(qea_copy(nafv4_path, "b.qea"))
    target.follow_ons = 0
    replay(target, path)
    assert target.follow_ons
    assert _conn(target, conn)["attr_destrole"] == "uno"


FLEX = "Model::core::data::FlexibleName"
DATA_MESSAGE = "Model::core::message::DataMessage"


def test_element_rename_follows_attribute_type_text(session):
    assert _attr(session, DATA_MESSAGE, "values").values["attr_type"] == "FlexibleName"
    result = session.update_element(el=FLEX, name="Flex")
    [warning] = _codes(result, "type-followed")
    assert "1 attribute" in warning.message
    assert _attr(session, DATA_MESSAGE, "values").values["attr_type"] == "Flex"
    session.undo()
    assert _attr(session, DATA_MESSAGE, "values").values["attr_type"] == "FlexibleName"


def test_element_rename_follow_on_replays(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    first.update_element(el=FLEX, name="Flex")
    path = tmp_path / "rename.yaml"
    save(first, path)
    target = _open(qea_copy(nafv4_path, "b.qea"))
    replay(target, path)
    assert _attr(target, DATA_MESSAGE, "values").values["attr_type"] == "Flex"


@pytest.mark.parametrize("level", [0, 1])
def test_element_rename_below_level_2_keeps_type_text(session, level):
    session.follow_ons = level
    result = session.update_element(el=FLEX, name="Flex")
    assert not _codes(result, "type-followed")
    assert _attr(session, DATA_MESSAGE, "values").values["attr_type"] == "FlexibleName"


def _with_level(path, level):
    """``path`` rewritten as a change file of follow-on ``level`` (None: no flag)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.pop("follow_ons", None)
    if level is not None:
        data["follow_ons"] = level
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def test_new_file_is_level_3(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    first.update_element(el=FLEX, name="Flex")
    path = tmp_path / "rename.yaml"
    save(first, path)
    assert changefile.follow_on_level(path) == 3 == changefile.FOLLOW_ONS_LEVEL


@pytest.mark.parametrize(("level", "followed"), [(None, False), (1, False), (2, True)])
def test_rename_follow_on_replays_only_from_level_2(nafv4_path, qea_copy, tmp_path, level, followed):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    first.update_element(el=FLEX, name="Flex")
    path = tmp_path / "rename.yaml"
    save(first, path)
    _with_level(path, level)
    target = _open(qea_copy(nafv4_path, "b.qea"))
    results = replay(target, path)
    assert target.follow_ons == (level or 0)
    assert bool(_codes(results[0], "type-followed")) is followed
    expected = "Flex" if followed else "FlexibleName"
    assert _attr(target, DATA_MESSAGE, "values").values["attr_type"] == expected
    # the session keeps recording at the file's level
    save(target, tmp_path / "again.yaml")
    assert changefile.follow_on_level(tmp_path / "again.yaml") == (level or 0)


#: Operations built into a nafv4 copy (nafv4 has none): DataMessage.get(p, q) returns FlexibleName by classifier,
#: p is typed by it, q and DataMessage.text_only() name it as text only.
OP_GET = "{0A000000-0000-4000-8000-000000000001}"
OP_TEXT = "{0A000000-0000-4000-8000-000000000002}"
PARAM_P = "{0A000000-0000-4000-8000-000000000003}"
PARAM_Q = "{0A000000-0000-4000-8000-000000000004}"


def _with_operations(path):
    db = sqlite3.connect(path)
    try:
        [(owner,)] = db.execute("SELECT Object_ID FROM t_object WHERE Name = 'DataMessage'").fetchall()
        [(flex,)] = db.execute("SELECT Object_ID FROM t_object WHERE Name = 'FlexibleName'").fetchall()
        operation = "INSERT INTO t_operation (Object_ID, Name, Scope, Type, Classifier, ea_guid) VALUES (?,?,?,?,?,?)"
        db.execute(operation, (owner, "get", "Public", "FlexibleName", str(flex), OP_GET))
        db.execute(operation, (owner, "text_only", "Public", "FlexibleName", None, OP_TEXT))
        [(get,)] = db.execute("SELECT OperationID FROM t_operation WHERE ea_guid = ?", (OP_GET,)).fetchall()
        param = (
            "INSERT INTO t_operationparams (OperationID, Name, Type, Kind, Classifier, ea_guid) VALUES (?,?,?,?,?,?)"
        )
        db.execute(param, (get, "p", "FlexibleName", "in", str(flex), PARAM_P))
        db.execute(param, (get, "q", "FlexibleName", "in", "0", PARAM_Q))
        db.commit()
    finally:
        db.close()
    return path


def _op_types(session):
    return [
        session.working.get(table, key).values["attr_type"]
        for table, key in (
            ("t_operation", OP_GET),
            ("t_operation", OP_TEXT),
            ("t_operationparams", PARAM_P),
            ("t_operationparams", PARAM_Q),
        )
    ]


def test_element_rename_follows_operation_types(nafv4_path, qea_copy):
    session = _open(_with_operations(qea_copy(nafv4_path)))
    assert _op_types(session) == ["FlexibleName"] * 4
    result = session.update_element(el=FLEX, name="Flex")
    [warning] = _codes(result, "type-followed")
    assert "1 attribute(s)" in warning.message and "1 operation(s)" in warning.message
    assert "1 parameter(s)" in warning.message
    assert _op_types(session) == ["Flex", "FlexibleName", "Flex", "FlexibleName"]  # text-only ones stay
    session.undo()
    assert _op_types(session) == ["FlexibleName"] * 4


def test_element_rename_at_level_2_keeps_operation_types(nafv4_path, qea_copy):
    session = _open(_with_operations(qea_copy(nafv4_path)))
    session.follow_ons = 2
    result = session.update_element(el=FLEX, name="Flex")
    [warning] = _codes(result, "type-followed")
    assert "operation" not in warning.message and "parameter" not in warning.message
    assert _attr(session, DATA_MESSAGE, "values").values["attr_type"] == "Flex"
    assert _op_types(session) == ["FlexibleName"] * 4


@pytest.mark.parametrize(("level", "followed"), [(2, False), (3, True)])
def test_operation_follow_on_replays_only_from_level_3(nafv4_path, qea_copy, tmp_path, level, followed):
    first = _open(_with_operations(qea_copy(nafv4_path, "a.qea")))
    first.update_element(el=FLEX, name="Flex")
    path = tmp_path / "rename.yaml"
    save(first, path)
    _with_level(path, level)
    target = _open(_with_operations(qea_copy(nafv4_path, "b.qea")))
    replay(target, path)
    assert target.follow_ons == level
    assert _attr(target, DATA_MESSAGE, "values").values["attr_type"] == "Flex"
    assert _op_types(target)[0] == ("Flex" if followed else "FlexibleName")


def test_level_1_file_keeps_link_follow_ons(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    conn = guid_of(_linked(first, STORE, "one"))
    first.update_attribute(attr=f"{STORE}.one", name="uno")
    path = tmp_path / "new.yaml"
    save(first, path)
    _with_level(path, 1)
    target = _open(qea_copy(nafv4_path, "b.qea"))
    replay(target, path)
    assert target.follow_ons == 1
    assert _conn(target, conn)["attr_destrole"] == "uno"


def test_level_1_file_cannot_replay_into_a_session_with_operations_at_the_current_level(nafv4_path, qea_copy, tmp_path):
    first = _open(qea_copy(nafv4_path, "a.qea"))
    first.update_element(el=FLEX, name="Flex")
    path = tmp_path / "rename.yaml"
    save(first, path)
    _with_level(path, 1)
    target = _open(qea_copy(nafv4_path, "b.qea"))
    target.update_element(el=MESSAGE, notes="x")
    with pytest.raises(InvalidOperationError, match="already has operations"):
        replay(target, path)
    assert target.follow_ons == changefile.FOLLOW_ONS_LEVEL


def test_mcp_level_1_working_file_resumes_at_level_1(nafv4_path, qea_copy, tmp_path):
    path = qea_copy(nafv4_path)
    out = tmp_path / "out"
    out.mkdir()
    ws = Workspace(Config(path, focus=["Model::core"], out_dir=out))
    ws.open_session()
    ws.run("update_element", {"el": FLEX, "name": "Flex"})
    _with_level(ws.working_file, 1)
    ws._close(keep_working_file=True)
    ws.open_session(resume=True)
    assert ws.session.follow_ons == 1
    assert _attr(ws.session, DATA_MESSAGE, "values").values["attr_type"] == "FlexibleName"
    assert changefile.follow_on_level(ws.working_file) == 1


def test_retype_drops_the_moved_ends_feature_link(session):
    conn = guid_of(_linked(session, STORE, "one"))
    store_attr = guid_of(_attr(session, STORE, "one"))
    target = session.working.resolve(Ref("t_object", _conn(session, conn)["attr_end_object_id"].key))
    feature = session.add_attribute(el=guid_of(target), name="feature").guid
    session.link_feature_end(connector=conn, end="source", attribute=store_attr)
    session.link_feature_end(connector=conn, end="target", attribute=feature)
    session.update_attribute(attr=f"{STORE}.one", type=MESSAGE)
    assert _conn(session, conn)["attr_end_object_id"] == _key(session, MESSAGE)
    # The target's attribute belongs to the element the end left; the source end did not move.
    assert _conn(session, conn)["attr_styleex"] == f"LFSP={store_attr}R;"
