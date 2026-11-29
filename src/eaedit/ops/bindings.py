"""Sequence messages bound to operations: what a lifeline stands for, the operations a message can be bound to,
and the binding rows EA's GUI writes. No operation is defined here: the diagram, element and connector operations
use it (the latter to warn when an edit takes a message's bound operation away)."""

from __future__ import annotations

import functools

from eacore.backends import XmiBackend
from eacore.embedded import is_guid
from eacore.records import Record, Ref
from eaedit.defaults import new_record
from eaedit.errors import InvalidOperationError
from eaedit.resolve import guid_of

#: The connector tag binding a message to an operation, and the operation tag EA adds when first binding one.
OPERATION_TAG = "operation_guid"
OPERATION_SELF_TAG = "ea_guid"
#: What EA's GUI was recorded binding: a void operation without parameters. Others are bound the same way, warned.
_RECORDED_RETURNS = ("void", "", None)


def refuse_in_xmi(session, what: str) -> None:
    """``what`` cannot be written to an XMI export (its reader does not read the rows): refused before anything
    is staged."""
    if isinstance(session.backend, XmiBackend):
        raise InvalidOperationError(
            f"{what} is not offered in an XMI export: edit it in the repository (.qea) or in EA"
        )


def lifeline_classifier(session, element: Record) -> Record | None:
    """The classifier a lifeline stands for: the element itself when it is a class (a class placed as a lifeline),
    else its ``Classifier``, else (a Part) the GUID in ``PDATA1``, as the renderer reads it; None for none."""
    if element.values.get("attr_object_type") == "Class":
        return element
    ref = element.values.get("attr_classifier")
    found = session.working.resolve(ref) if isinstance(ref, Ref) and ref.table == "t_object" else None
    pdata1 = element.values.get("attr_pdata1")
    if found is None and element.values.get("attr_object_type") == "Part" and isinstance(pdata1, str):
        found = session.working.get("t_object", pdata1) if pdata1.startswith("{") else None
    return found


def _lineage(session, classifier: Record) -> list[Record]:
    """``classifier`` and the classes it generalizes, nearest first (each once)."""
    parents: dict[Ref, list[Ref]] = {}
    for c in session.working.records("t_connector"):
        if c.values.get("attr_connector_type") == "Generalization":
            start, end = c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id")
            if isinstance(start, Ref) and isinstance(end, Ref):
                parents.setdefault(start, []).append(end)
    order, seen, queue = [], set(), [Ref("t_object", classifier.key)]
    while queue:
        ref = queue.pop(0)
        record = session.working.resolve(ref) if ref not in seen else None
        seen.add(ref)
        if record is None:
            continue
        order.append(record)
        queue.extend(parents.get(ref, []))
    return order


def operations_of(session, classifier: Record) -> list[tuple[Record, Record, bool]]:
    """(operation, owner, shadowed) of ``classifier`` and its parents, the nearest first, each owner's by position;
    ``shadowed``: a nearer class has an operation of the same name (an override)."""
    by_owner: dict[Ref, list[Record]] = {}
    for op in session.working.records("t_operation"):
        by_owner.setdefault(op.values.get("attr_object_id"), []).append(op)
    found, names = [], set()
    for owner in _lineage(session, classifier):
        ops = sorted(
            by_owner.get(Ref("t_object", owner.key), []), key=lambda o: (o.values.get("attr_pos") or 0, str(o.key))
        )
        own = {op.values.get("attr_name") for op in ops}
        found += [(op, owner, op.values.get("attr_name") in names) for op in ops]
        names |= own
    return found


def target_of(session, message: Record) -> Record | None:
    end = message.values.get("attr_end_object_id")
    return session.working.resolve(end) if isinstance(end, Ref) else None


def message_operations(session, message: str) -> list[tuple[str, str, str | None]]:
    """What message ``message`` can be bound to: (GUID, ``name()``, owner's name) of each operation of its target
    lifeline's classifier and of the classes it generalizes (one a nearer class overrides left out); empty when the
    target has no classifier."""
    record = session.working.resolve(session.find(message, kinds=("connector",)))
    target = target_of(session, record)
    classifier = lifeline_classifier(session, target) if target is not None else None
    if classifier is None:
        return []
    return [
        (guid_of(op), f"{op.values.get('attr_name')}()", owner.values.get("attr_name"))
        for op, owner, shadowed in operations_of(session, classifier)
        if not shadowed
    ]


def operation_for(session, target: Record, operation: str) -> Record:
    """The operation ``operation`` (GUID or name) of lifeline ``target``'s classifier or its parents: a name is
    looked up nearest class first (an override wins); two of that name on the nearest class are refused."""
    refuse_in_xmi(session, "binding a message to an operation")
    who = target.values.get("attr_name") or guid_of(target)
    classifier = lifeline_classifier(session, target)
    if classifier is None:
        raise InvalidOperationError(
            f"the target lifeline {who!r} has no classifier: set one (set_classifier) to bind an operation"
        )
    offered = operations_of(session, classifier)
    cls = classifier.values.get("attr_name")
    if is_guid(operation):
        matches = [op for op, _, _ in offered if (guid_of(op) or "").upper() == operation.upper()]
        if not matches:
            raise InvalidOperationError(
                f"{operation} is not an operation of {cls!r} (the target lifeline's classifier) or of its parents"
            )
        return matches[0]
    named = [(op, owner) for op, owner, _ in offered if op.values.get("attr_name") == operation]
    if not named:
        raise InvalidOperationError(f"{cls!r} (the target lifeline's classifier) has no operation {operation!r}")
    nearest = [op for op, owner in named if owner.key == named[0][1].key]
    if len(nearest) > 1:
        guids = ", ".join(guid_of(op) for op in nearest)
        raise InvalidOperationError(f"{operation!r} names {len(nearest)} operations: name one by GUID ({guids})")
    return nearest[0]


def _tag(session, message: Record) -> Record | None:
    me = Ref("t_connector", message.key)
    return next(
        (
            t
            for t in session.working.records("t_connectortag")
            if t.values.get("attr_elementid") == me and t.values.get("attr_property") == OPERATION_TAG
        ),
        None,
    )


def bound_guid(session, message: Record) -> str | None:
    """The GUID of the operation ``message`` is bound to (its ``operation_guid`` tag); None when unbound."""
    tag = _tag(session, message)
    return (tag.values.get("attr_value") or None) if tag is not None else None


def binding_holds(session, message: Record) -> bool:
    """Whether bound ``message``'s operation still exists and belongs to its target's classifier (or a parent)."""
    guid = bound_guid(session, message)
    target = target_of(session, message)
    classifier = lifeline_classifier(session, target) if target is not None else None
    if not guid or classifier is None:
        return False
    return any((guid_of(op) or "").upper() == guid.upper() for op, _, _ in operations_of(session, classifier))


def bind(session, message: Record, op: Record) -> None:
    """Bind ``message`` to ``op`` as EA's GUI does: named ``op()``, the connector tag ``operation_guid`` naming it
    (updated when there), and the operation's own ``ea_guid`` tag when it has none. An operation unlike the recorded
    one (a return value or parameters) is bound the same way, with an ``unverified-default`` warning."""
    op_guid = guid_of(op)
    current = session.working.get("t_connector", message.key) or message
    values = {**current.values, "attr_name": f"{op.values.get('attr_name')}()"}
    session.put(Record("t_connector", message.key, values, current.rid))
    me = Ref("t_connector", message.key)
    tag = _tag(session, message)
    if tag is None:
        values = {"attr_elementid": me, "attr_property": OPERATION_TAG, "attr_value": op_guid}
        session.put(new_record(session, "t_connectortag", values))
    elif tag.values.get("attr_value") != op_guid:
        session.put(Record("t_connectortag", tag.key, {**tag.values, "attr_value": op_guid}, tag.rid))
    owner = Ref("t_operation", op.key)
    if not any(
        t.values.get("attr_elementid") == owner and t.values.get("attr_property") == OPERATION_SELF_TAG
        for t in session.working.records("t_operationtag")
    ):
        values = {"attr_elementid": owner, "attr_property": OPERATION_SELF_TAG, "attr_value": op_guid}
        session.put(new_record(session, "t_operationtag", values))
    params = any(p.values.get("attr_operationid") == owner for p in session.working.records("t_operationparams"))
    if op.values.get("attr_type") not in _RECORDED_RETURNS or params:
        session.warn(
            "unverified-default",
            f"{op.values.get('attr_name')}() returns a value or takes parameters: EA was recorded binding a void "
            "operation without parameters only, so the message is written the same way (PDATA2 retval=void;)",
            guid_of(message),
        )


def holding(session) -> set:
    """The keys of the bound messages whose binding holds now (see ``warn_lost``)."""
    keys = set()
    for t in session.working.records("t_connectortag"):
        owner = t.values.get("attr_elementid")
        if t.values.get("attr_property") != OPERATION_TAG or not isinstance(owner, Ref):
            continue
        message = session.working.resolve(owner)
        if message is not None and binding_holds(session, message):
            keys.add(message.key)
    return keys


def warn_lost(session, before: set) -> None:
    """A ``binding-lost`` warning for each message of ``before`` (``holding`` before an edit) whose binding no longer
    holds: its rows are kept as they are (what EA does then is not recorded)."""
    for key in sorted(before, key=str):
        message = session.working.get("t_connector", key)
        if message is None or binding_holds(session, message):
            continue
        session.warn(
            "binding-lost",
            f"message {message.values.get('attr_name') or guid_of(message)!r} stays bound to an operation that is no"
            " longer one of its target lifeline's classifier (or gone): its name and operation_guid tag are kept as"
            " they are (EA's behaviour is not recorded); bind it again to fix it",
            guid_of(message),
        )


def warns_lost(fn):
    """An operation that may take a bound message's operation away (deleting it, its class or a generalization,
    reclassifying or reconnecting a lifeline's message): ``binding-lost`` warnings for what it took (see
    ``warn_lost``)."""

    @functools.wraps(fn)
    def wrapper(session, *args, **kwargs):
        before = holding(session)
        result = fn(session, *args, **kwargs)
        if before:
            warn_lost(session, before)
        return result

    return wrapper
