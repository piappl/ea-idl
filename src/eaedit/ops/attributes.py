"""Attribute operations and classifier (typing) assignment."""

from __future__ import annotations

from eacore.records import Record, Ref
from eaedit.defaults import apply_fields, new_record, unset_value
from eaedit.errors import InvalidOperationError, NotFoundError
from eaedit.ops import operation
from eaedit.ops.bindings import warns_lost
from eaedit.ops.common import apply_stereotype, primary_guid
from eaedit.ops.connectors import delete_connector, reconnect, update_connector
from eaedit.ops.elements import attribute_details, clear_references
from eaedit.ops.query import linked_association, type_target
from eaedit.resolve import guid_of

#: Element types EA lets you classify (a Sequence lifeline: EA's GUI, Ctrl+L); any other type is accepted with a
#: warning.
_CLASSIFIABLE = ("Part", "Object", "Port", "Sequence")


def _attribute(session, identifier: str) -> Record:
    return session.working.resolve(session.find(identifier, kinds=("attribute",)))


def _classifier_element(session, identifier: str) -> Record | None:
    """The element ``identifier`` names, or None (EA types an attribute by plain text when no element matches)."""
    try:
        record = session.working.resolve(session.find(identifier, kinds=("element",)))
    except NotFoundError:
        return None
    return None if record.values.get("attr_object_type") == "Package" else record


def _typing(session, type_name: str | None) -> dict:
    """Type and Classifier column values for typing an attribute by an element identifier or a primitive name."""
    nothing = unset_value("t_attribute", "attr_classifier", {})[0]
    if type_name is None:
        return {"attr_type": None, "attr_classifier": nothing}
    element = _classifier_element(session, type_name)
    if element is None:
        return {"attr_type": type_name, "attr_classifier": nothing}
    return {"attr_type": element.values.get("attr_name"), "attr_classifier": Ref("t_object", element.key)}


def card_text(lower: str | None, upper: str | None) -> str:
    """A multiplicity in EA's connector-end form: ``1``, ``0..1``, ``0..*``, ``1..5``."""
    lower, upper = (lower or "1"), (upper or "1")
    return lower if lower == upper else f"{lower}..{upper}"


def _follow(session, connector: Record, what: str) -> None:
    session.warn("link-followed", f"linked association {what}", guid_of(connector))


def _deleted(session, connector: Record, what: str) -> None:
    """The linked association went with its attribute's change: a code of its own, so a caller can ask first."""
    session.warn("link-deleted", f"linked association {what}", guid_of(connector))


def _follow_update(session, before: Record, after: Record, fields: dict) -> None:
    """Keep the association linked to ``before`` in step with the attribute's new state ``after``."""
    connector = linked_association(session, before) if session.follow_ons >= 1 else None
    if connector is None:
        return
    guid = guid_of(connector)
    if "type" in fields:
        target, problem = type_target(session, after)
        if target is None:
            delete_connector(session, guid)
            _deleted(session, connector, f"deleted: {problem}")
            return
        if connector.values.get("attr_end_object_id") != Ref("t_object", target.key):
            reconnect(session, guid, target=guid_of(target))
            _follow(session, connector, f"retargeted to {target.values.get('attr_name')!r}")
    if "name" in fields and after.values.get("attr_name") != before.values.get("attr_name"):
        update_connector(session, guid, target_role=after.values.get("attr_name"))
        _follow(session, connector, f"role renamed to {after.values.get('attr_name')!r}")
    # EA leaves a link's DestCard NULL; only a card the connector already has is kept in step.
    if ("lower" in fields or "upper" in fields) and connector.values.get("attr_destcard"):
        card = card_text(after.values.get("attr_lowerbound"), after.values.get("attr_upperbound"))
        update_connector(session, guid, target_card=card)
        _follow(session, connector, f"multiplicity set to {card}")


@operation("add_attribute")
def add_attribute(
    session,
    el: str,
    name: str = "",
    type: str | None = None,
    lower: str = "1",
    upper: str = "1",
    default: str | None = None,
    stereotype: str | None = None,
    notes: str | None = None,
    guid: str | None = None,
) -> str:
    if not name:
        raise InvalidOperationError("an attribute needs a name")
    owner = session.working.resolve(session.find(el, kinds=("element",)))
    if owner.values.get("attr_object_type") == "Package":
        raise InvalidOperationError(f"{el!r} is a package, not an element")
    owner_ref = Ref("t_object", owner.key)
    siblings = [
        r.values.get("attr_pos") or 0
        for r in session.working.records("t_attribute")
        if r.values.get("attr_object_id") == owner_ref
    ]
    guid = primary_guid(session, guid)
    values = {
        "attr_ea_guid": guid,
        "attr_object_id": owner_ref,
        "attr_name": name,
        "attr_pos": max(siblings) + 1 if siblings else 0,
        "attr_lowerbound": lower,
        "attr_upperbound": upper,
        "attr_default": default,
        "attr_notes": notes,
        **_typing(session, type),
    }
    record = new_record(session, "t_attribute", values)
    session.put(record)
    if stereotype:
        apply_stereotype(session, "t_attribute", record, stereotype)
    return guid


@operation("update_attribute")
def update_attribute(session, attr: str, **fields) -> str:
    record = _attribute(session, attr)
    # Typing keeps the classifier and the type text in step, so it goes through the same path as add_attribute.
    typing = _typing(session, fields.pop("type")) if "type" in fields else {}
    values = {**apply_fields("t_attribute", record.values, fields), **typing}
    after = Record("t_attribute", record.key, values, record.rid)
    session.put(after)
    # The follow-on belongs to this one operation: it calls the connector functions directly, never session.run.
    _follow_update(session, record, after, fields | ({"type": None} if typing else {}))
    return guid_of(record)


@operation("move_attribute")
def move_attribute(session, attr: str, position: int) -> str:
    record = _attribute(session, attr)
    owner = record.values.get("attr_object_id")
    group = [r for r in session.working.records("t_attribute") if r.values.get("attr_object_id") == owner]
    group.sort(key=lambda r: (r.values.get("attr_pos") or 0, r.rid is None, r.rid or 0))
    group.remove(next(r for r in group if r.key == record.key))
    group.insert(max(0, min(position, len(group))), record)
    for index, member in enumerate(group):
        if member.values.get("attr_pos") != index:
            current = session.working.get("t_attribute", member.key)
            session.put(Record("t_attribute", member.key, {**current.values, "attr_pos": index}, current.rid))
    return guid_of(record)


@operation("delete_attribute")
def delete_attribute(session, attr: str, keep_association: bool = False) -> str:
    record = _attribute(session, attr)
    guid = guid_of(record)
    connector = None if keep_association or session.follow_ons < 1 else linked_association(session, record)
    if connector is not None:
        delete_connector(session, guid_of(connector))
        _deleted(session, connector, "deleted with its attribute")
    ref = Ref("t_attribute", record.key)
    rows = {("t_attribute", record.key): record}
    for detail in attribute_details(session, {ref}):
        rows[(detail.table, detail.key)] = detail
    for xref in session.working.records("t_xref"):
        if (xref.values.get("attr_client") or "").upper() == guid.upper():
            rows[(xref.table, xref.key)] = xref
    clear_references(session, rows)
    for table, key in rows:
        session.drop(table, key)
    return guid


@operation("set_classifier")
@warns_lost
def set_classifier(session, target: str, classifier: str | None) -> str:
    record = session.working.resolve(session.find(target, kinds=("element", "attribute")))
    if record.table == "t_attribute":
        current = record.values.get("attr_type")
        typing = _typing(session, classifier)
        if classifier is None:
            # Clearing detaches the element but keeps the type name, as EA keeps it as text.
            typing["attr_type"] = current
        session.put(Record("t_attribute", record.key, {**record.values, **typing}, record.rid))
        return guid_of(record)
    kind = record.values.get("attr_object_type")
    if kind == "Package":
        raise InvalidOperationError(f"{target!r} is a package: it has no classifier")
    if kind not in _CLASSIFIABLE:
        session.warn("unverified-kind", f"classifier of a {kind} element is unverified", guid_of(record))
    if classifier is None:
        value = unset_value("t_object", "attr_classifier", record.values)[0]
        classifier_guid = None
    else:
        element = _classifier_element(session, classifier)
        if element is None:
            raise NotFoundError(f"nothing matches {classifier!r}")
        value = Ref("t_object", element.key)
        # EA 16.1 (API) writes the classifier's GUID next to its ID when typing a Part.
        classifier_guid = guid_of(element)
    values = {**record.values, "attr_classifier": value, "attr_classifier_guid": classifier_guid}
    session.put(Record("t_object", record.key, values, record.rid))
    return guid_of(record)


def _card_bounds(card: str | None) -> tuple[str, str]:
    """Lower and upper bound of an EA connector-end multiplicity (``1``, ``0..1``, ``0..*``, ``*``); none: 1..1."""
    card = (card or "").strip()
    if not card:
        return "1", "1"
    if ".." in card:
        lower, _, upper = card.partition("..")
        return lower.strip() or "0", upper.strip() or "*"
    return ("0", "*") if card == "*" else (card, card)


@operation("add_attribute_for")
def add_attribute_for(session, conn: str, name: str | None = None, guid: str | None = None) -> str:
    """The attribute an Association stands for, created on its source: named ``name``, else the target role, else
    the target's name in lowerCamel; typed by the target; bounded by the target multiplicity. The target role is
    set to the attribute's name, so the two are linked (see ``linked_association``); a role it had of another name
    is renamed so (warning ``role-renamed``). One op, one undo.

    Refused when the source already has the linked attribute or an attribute of that name."""
    record = session.working.resolve(session.find(conn, kinds=("connector",)))
    values = record.values
    if values.get("attr_connector_type") != "Association":
        raise InvalidOperationError(
            f"only an Association stands for an attribute, not a {values.get('attr_connector_type')}"
        )
    source_ref, target_ref = values.get("attr_start_object_id"), values.get("attr_end_object_id")
    source = session.working.resolve(source_ref) if isinstance(source_ref, Ref) else None
    target = session.working.resolve(target_ref) if isinstance(target_ref, Ref) else None
    if source is None or target is None:
        raise InvalidOperationError("the association's source or target element is missing")
    owned = [r for r in session.working.records("t_attribute") if r.values.get("attr_object_id") == source_ref]
    for attribute in owned:
        linked = linked_association(session, attribute)
        if linked is not None and linked.key == record.key:
            raise InvalidOperationError(
                f"{source.values.get('attr_name')!r} already has the attribute {attribute.values.get('attr_name')!r}"
                " for this association"
            )
    target_name = str(target.values.get("attr_name") or "")
    name = name or values.get("attr_destrole") or (target_name[:1].lower() + target_name[1:])
    if not name:
        raise InvalidOperationError("the target has no name: pass name=")
    if any(a.values.get("attr_name") == name for a in owned):
        raise InvalidOperationError(f"{source.values.get('attr_name')!r} already has an attribute named {name!r}")
    lower, upper = _card_bounds(values.get("attr_destcard"))
    created = add_attribute(
        session, guid_of(source), name=name, type=guid_of(target), lower=lower, upper=upper, guid=guid
    )
    role = values.get("attr_destrole")
    if role != name:
        if role:
            session.warn(
                "role-renamed",
                f"the association's target role {role!r} is renamed to {name!r}, the attribute's name",
                guid_of(record),
            )
        update_connector(session, guid_of(record), target_role=name)
    return created
