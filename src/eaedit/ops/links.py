"""Attribute <-> association link operations. A link is the Association ``query.linked_association`` finds."""

from __future__ import annotations

from eacore.records import Record, Ref
from eaedit.errors import InvalidOperationError
from eaedit.ops import operation
from eaedit.ops.attributes import _attribute
from eaedit.ops.connectors import connect, delete_connector
from eaedit.ops.query import linked_association, type_target
from eaedit.resolve import guid_of

#: EA's direction text for an association drawn from the owner to the attribute's type.
DIRECTION = "Source -> Destination"


def _owner(session, attribute: Record) -> Record | None:
    ref = attribute.values.get("attr_object_id")
    return session.working.resolve(ref) if isinstance(ref, Ref) else None


@operation("link_attribute")
def link_attribute(session, attr: str, guid: str | None = None) -> str:
    attribute = _attribute(session, attr)
    owner = _owner(session, attribute)
    if owner is None:
        raise InvalidOperationError(f"{attr}: the attribute has no owner element to link from")
    if linked_association(session, attribute) is not None:
        raise InvalidOperationError(f"{attr!r} is already linked")
    target, problem = type_target(session, attribute)
    if target is None:
        raise InvalidOperationError(f"{attr}: {problem}")
    return connect(
        session,
        guid_of(owner),
        guid_of(target),
        type="Association",
        direction=DIRECTION,
        guid=guid,
        target_role=attribute.values.get("attr_name"),
    )


@operation("unlink_attribute")
def unlink_attribute(session, attr: str) -> str:
    connector = linked_association(session, _attribute(session, attr))
    if connector is None:
        raise InvalidOperationError(f"{attr!r} is not linked")
    return delete_connector(session, guid_of(connector))
