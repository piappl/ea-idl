"""Attribute <-> association link operations. A link is the Association ``query.linked_association`` finds."""

from __future__ import annotations

from eacore.records import Record, Ref
from eaedit.errors import InvalidOperationError
from eaedit.ops import operation
from eaedit.ops.attributes import _attribute, card_text
from eaedit.ops.connectors import connect, delete_connector
from eaedit.ops.query import PRIMITIVES, _type_element, linked_association
from eaedit.resolve import guid_of, is_package_twin

#: EA's direction text for an association drawn from the owner to the attribute's type.
DIRECTION = "Source -> Destination"


def _owner(session, attribute: Record) -> Record | None:
    ref = attribute.values.get("attr_object_id")
    return session.working.resolve(ref) if isinstance(ref, Ref) else None


def _refuse_unlinkable(session, attribute: Record, label: str) -> Record:
    """The type element an attribute can link to; raises when the type is primitive, unknown or ambiguous."""
    name = attribute.values.get("attr_type")
    target = _type_element(session, attribute, _owner(session, attribute))
    if target is not None:
        return target
    if not name or not str(name).strip() or name in PRIMITIVES:
        raise InvalidOperationError(f"{label}: type {name!r} is primitive, there is no element to link to")
    named = [
        o for o in session.working.records("t_object") if o.values.get("attr_name") == name and not is_package_twin(o)
    ]
    if len(named) > 1:
        raise InvalidOperationError(f"{label}: type {name!r} is ambiguous ({len(named)} elements of that name)")
    raise InvalidOperationError(f"{label}: type {name!r} is unknown, no element has that name")


@operation("link_attribute")
def link_attribute(session, attr: str, guid: str | None = None) -> str:
    attribute = _attribute(session, attr)
    if linked_association(session, attribute) is not None:
        raise InvalidOperationError(f"{attr!r} is already linked")
    target = _refuse_unlinkable(session, attribute, attr)
    owner = _owner(session, attribute)
    values = attribute.values
    return connect(
        session,
        guid_of(owner),
        guid_of(target),
        type="Association",
        direction=DIRECTION,
        guid=guid,
        target_role=values.get("attr_name"),
        target_card=card_text(values.get("attr_lowerbound"), values.get("attr_upperbound")),
    )


@operation("unlink_attribute")
def unlink_attribute(session, attr: str) -> str:
    connector = linked_association(session, _attribute(session, attr))
    if connector is None:
        raise InvalidOperationError(f"{attr!r} is not linked")
    return delete_connector(session, guid_of(connector))
