from datetime import datetime

import pytest

from eacore.records import Ref
from eacore.report import to_json
from eaedit import InvalidOperationError, ScopeError, Session
from eaedit.changefile import replay, save
from eaedit.session import LoggedOp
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
    assert len(_codes(result, "link-followed")) == 1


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
    [warning] = _codes(result, "link-followed")
    assert "ambiguous" in warning.message and "elements named 'Message'" in warning.message


def test_retype_to_unknown_name_says_so(session):
    result = session.update_attribute(attr=f"{STORE}.one", type="NoSuchThing")
    [warning] = _codes(result, "link-followed")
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
    assert len(_codes(result, "link-followed")) == 1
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


def test_replay_of_manual_connector_fixup_after_follow_on_is_refused(nafv4_path, qea_copy):
    """A change file recorded before the follow-on rules deleted a linked attribute and then its Association by
    hand. Replayed now, the first op already deletes the Association, so the second finds nothing to delete: the
    replay stops there, naming the operation, and the model keeps the first op's change."""
    probe = _open(qea_copy(nafv4_path, "probe.qea"))
    conn = guid_of(_linked(probe, STORE, "one"))
    target = _open(qea_copy(nafv4_path, "target.qea"))
    ops = [
        LoggedOp("delete_attribute", {"attr": f"{STORE}.one"}, FIXED, [], None),
        LoggedOp("delete_connector", {"conn": conn}, FIXED, [], None),
    ]
    with pytest.raises(Exception) as caught:
        replay(target, ops)
    print(type(caught.value).__name__, caught.value)
    assert "in operation 2 (delete_connector)" in "".join(caught.value.__notes__)
    assert [op.name for op in target.log] == ["delete_attribute"]
    assert _gone(target, conn)
