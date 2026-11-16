"""add_attribute_for: the attribute an association stands for, created explicitly (one op, one undo)."""

from datetime import datetime

import pytest

from eacore.records import Ref
from eaedit import InvalidOperationError, NotFoundError, Session
from eaedit.ops import query
from eaedit.resolve import find, guid_of

FIXED = datetime(2026, 1, 2, 3, 4, 5)
STORE = "Model::core::data::Store"
IDENTIFIER = "Model::core::common::types::Identifier"


def _open(path):
    return Session.open(path, clock=lambda: FIXED, author="tester", policy="off")


def _get(session, identifier):
    return session.working.resolve(find(session.working, identifier))


def test_attribute_for_a_new_association_is_named_after_the_target(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    conn = session.connect(STORE, IDENTIFIER, type="Association").guid
    attr = session.add_attribute_for(conn).guid
    record = _get(session, attr)
    assert record.values["attr_name"] == "identifier"
    assert record.values["attr_type"] == "Identifier"
    assert record.values["attr_classifier"] == Ref("t_object", _get(session, IDENTIFIER).key)
    assert record.values["attr_object_id"] == Ref("t_object", _get(session, STORE).key)
    # the association's target role is the attribute's name: the two are linked
    assert _get(session, conn).values["attr_destrole"] == "identifier"
    assert guid_of(query.linked_association(session, record)) == conn
    assert len(session.log) == 2 and session.log[1].name == "add_attribute_for"
    session.undo()
    assert _get(session, conn).values["attr_destrole"] in (None, "")
    with pytest.raises(NotFoundError):
        _get(session, attr)


def test_attribute_for_uses_the_role_and_the_multiplicity(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    conn = session.connect(STORE, IDENTIFIER, type="Association", target_role="keys", target_card="0..*").guid
    record = _get(session, session.add_attribute_for(conn).guid)
    assert record.values["attr_name"] == "keys"
    assert (record.values["attr_lowerbound"], record.values["attr_upperbound"]) == ("0", "*")


def test_attribute_for_named_otherwise_renames_the_role_with_a_warning(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    conn = session.connect(STORE, IDENTIFIER, type="Association", target_role="keys").guid
    result = session.add_attribute_for(conn, name="ids")
    assert _get(session, conn).values["attr_destrole"] == "ids"
    [warning] = [w for w in result.warnings if w.code == "role-renamed"]
    assert "'keys'" in warning.message and "'ids'" in warning.message and warning.target == conn
    # no role, or the same one: nothing to warn about
    other = session.connect(STORE, IDENTIFIER, type="Association").guid
    assert not [w for w in session.add_attribute_for(other, name="more").warnings if w.code == "role-renamed"]


def test_attribute_for_refuses_a_taken_name(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    conn = session.connect(STORE, IDENTIFIER, type="Association").guid
    session.add_attribute(STORE, name="identifier", type="string")
    with pytest.raises(InvalidOperationError, match="already has an attribute"):
        session.add_attribute_for(conn)


def test_attribute_for_refuses_other_connector_types(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    conn = session.connect(STORE, IDENTIFIER, type="Generalization").guid
    with pytest.raises(InvalidOperationError, match="Association"):
        session.add_attribute_for(conn)


def test_attribute_for_refuses_when_already_linked(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    conn = session.connect(STORE, IDENTIFIER, type="Association").guid
    session.add_attribute_for(conn)
    with pytest.raises(InvalidOperationError, match="already"):
        session.add_attribute_for(conn)
