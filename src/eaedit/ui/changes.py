"""What an editing session changed, as the UI shows it: change marks per item, touched items and op summaries."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from eacore.records import Record, Ref
from eacore.tablemap import EA_TABLEMAP
from eaedit.errors import EaeditError
from eaedit.ops import query
from eaedit.resolve import find, guid_of
from eaedit.session import LoggedOp
from eaedit.ui.index import index_for

#: Tables whose rows are items with a GUID of their own (a package's ``t_object`` twin shares its package's GUID).
ITEM_TABLES = frozenset({"t_package", "t_object", "t_attribute", "t_connector", "t_diagram"})
#: Argument names whose values are the operation's subject, most specific first; an op's other arguments are the
#: fields it sets.
_SUBJECT_ARGS = (
    "attr",
    "el",
    "conn",
    "pkg",
    "note",
    "target",
    "element",
    "source",
    "diagram",
    "owner",
    "package",
    "parent",
)


def _lookup(session, ref: Ref) -> Record | None:
    return session.working.resolve(ref) or session.original.resolve(ref)


def _by_guid(session, guid: str) -> Record | None:
    for rs in (session.working, session.original):
        refs = rs.by_guid(guid)
        if refs:
            preferred = next((r for r in refs if r.table in ITEM_TABLES), refs[0])
            return rs.resolve(preferred)
    return None


def _owner(session, record: Record) -> Record | None:
    """The row ``record`` belongs to (as the table map says), in the working copy or else the original."""
    spec = EA_TABLEMAP.spec(record.table)
    if spec.owner is None:
        return None
    value = record.values.get(spec.owner)
    if isinstance(value, Ref):
        return _lookup(session, value)
    if spec.owner_is_guid and isinstance(value, str):
        return _by_guid(session, value)
    return None


def _item_of(session, record: Record) -> Record | None:
    """The nearest item row at or above ``record``."""
    seen: set = set()
    while record is not None and record.table not in ITEM_TABLES and (record.table, record.key) not in seen:
        seen.add((record.table, record.key))
        record = _owner(session, record)
    return record if record is not None and record.table in ITEM_TABLES else None


#: Where a deleted item was shown, by its table: the columns naming its container, first set one wins.
_CONTAINER = {
    "t_object": ("attr_parentid", "attr_package_id"),  # a nested element, else its package
    "t_diagram": ("attr_package_id",),
    "t_package": ("attr_parent_id",),
    "t_connector": ("attr_start_object_id",),
    "t_attribute": ("attr_object_id",),
}


def _container(session, record: Record) -> Record | None:
    """The item a (deleted) item was shown under: its parent element or package, a connector's source element."""
    for column in _CONTAINER.get(record.table, ()):
        value = record.values.get(column)
        if isinstance(value, Ref):
            found = _lookup(session, value)
            if found is not None:
                return found
    return None


def compute_marks(session) -> dict[str, str]:
    """``guid -> "new" | "modified"`` from the session's change set against the model file."""
    marks: dict[str, str] = {}

    def mark(record: Record | None, kind: str) -> None:
        guid = guid_of(record) if record is not None else None
        if guid and marks.get(guid) != "new":
            marks[guid] = kind

    def modified_owner(record: Record) -> None:
        """An attribute's change also changes its element; any other row changes the item it belongs to."""
        if record.table == "t_attribute":
            mark(_owner(session, record), "modified")
        elif record.table not in ITEM_TABLES:
            item = _item_of(session, record)
            mark(item, "modified")
            if item is not None and item.table == "t_attribute":
                mark(_owner(session, item), "modified")

    changes = session.changes()
    for insert in changes.inserts:
        if insert.record.table in ITEM_TABLES:
            mark(insert.record, "new")
        modified_owner(insert.record)
    for update in changes.updates:
        record = _lookup(session, Ref(update.table, update.key))
        if record is None:
            continue
        if record.table in ITEM_TABLES:
            mark(record, "modified")
        modified_owner(record)
    for delete in changes.deletes:
        record = delete.record or session.original.get(delete.table, delete.key)
        if record is None:
            continue
        if record.table in ITEM_TABLES:  # it has no node left to mark: its container's content changed
            mark(_container(session, record), "modified")
        modified_owner(record)
    return marks


def marks_for(session) -> dict[str, str]:
    """The change marks as of ``session.version``, computed once per version (kept in its read index)."""
    if not session.log:  # a snapshot, or a session whose every op was undone: no change
        return {}
    index = index_for(session)
    if index.marks is None:
        index.marks = compute_marks(session)
    return index.marks


def _resolve(session, value: Any) -> Record | None:
    """The item a GUID or qualified-name argument names, in the working copy or else the original; None otherwise.

    Only GUIDs and qualified names (with ``::``) are tried: resolving any other text means a scan of the model."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not ((text.startswith("{") and text.endswith("}")) or "::" in text):
        return None
    for rs in (session.working, session.original):
        try:
            record = rs.resolve(find(rs, text))
        except EaeditError:
            continue
        if record is not None:
            return record
    return None


def merge(guids: Iterable[str | None]) -> list[str]:
    """The GUIDs in order, without blanks and repeats."""
    seen: list[str] = []
    for guid in guids:
        if guid and guid not in seen:
            seen.append(guid)
    return seen


def with_neighbours(session, guids: Iterable[str | None]) -> list[str]:
    """The GUIDs, then the items whose views list them: an attribute's element, a connector's two ends.

    Call it while the items still resolve (before an op deletes them, before an undo takes a created one away)."""
    items = merge(guids)
    extra: list[str | None] = []
    for guid in items:
        record = _by_guid(session, guid)
        if record is None:
            continue
        if record.table == "t_attribute":
            owner = _owner(session, record)
            extra.append(guid_of(owner) if owner is not None else None)
            if session.working.resolve(Ref("t_attribute", record.key)) is not None:
                # its type's element lists it under "used by", and a linked association among its connectors
                index = index_for(session)
                target, _ = query.type_target(session, record, index)
                extra.append(guid_of(target) if target is not None else None)
                link = query.linked_association(session, record, index)
                extra.append(guid_of(link) if link is not None else None)
        elif record.table == "t_connector":
            for column in ("attr_start_object_id", "attr_end_object_id"):
                end = record.values.get(column)
                found = _lookup(session, end) if isinstance(end, Ref) else None
                extra.append(guid_of(found) if found is not None else None)
    return merge([*items, *extra])


def _steps(value: Any) -> list[dict[str, Any]] | None:
    """The inner operations' arguments when ``value`` is a ``batch``'s ``ops``; None for any other value."""
    if not isinstance(value, list) or not value:
        return None
    if not all(isinstance(step, dict) and isinstance(step.get("args"), dict) for step in value):
        return None
    return [step["args"] for step in value]


def arg_items(session, args: dict[str, Any]) -> dict[str, Record]:
    """The arguments that name model items, by argument name (a ``batch``: its operations' arguments, the first
    one naming an item under a name winning)."""
    found: dict[str, Record] = {}
    for key, value in args.items():
        steps = _steps(value)
        if steps is not None:
            for step in steps:
                for inner, record in arg_items(session, step).items():
                    found.setdefault(inner, record)
            continue
        record = _resolve(session, value)
        if record is not None:
            found[key] = record
    return found


def arg_guids(session, args: dict[str, Any]) -> list[str]:
    """GUIDs of the items an operation's arguments name (a ``batch``: every operation's)."""
    guids: list[str | None] = []
    for key, value in args.items():
        steps = _steps(value)
        if steps is not None:
            guids += [guid for step in steps for guid in arg_guids(session, step)]
        else:
            record = _resolve(session, value)
            guids.append(guid_of(record) if record is not None else None)
    return merge(guids)


def _display(session, record: Record) -> str:
    name = record.values.get("attr_name") or ""
    if record.table == "t_attribute":
        owner = _owner(session, record)
        if owner is not None:
            return f"{owner.values.get('attr_name') or ''}.{name}"
    if record.table == "t_connector" and not name:
        return record.values.get("attr_connector_type") or "connector"
    return name or guid_of(record) or ""


def _subject(session, op: LoggedOp) -> tuple[str | None, Record | None]:
    """The item an operation is about, and the argument naming it: the first item it created, else the item its
    subject argument (``_SUBJECT_ARGS``) names, else the first argument naming an item."""
    items = arg_items(session, op.args)
    subject_key = next((k for k in _SUBJECT_ARGS if k in items), None)
    subject = items.get(subject_key) if subject_key else None
    if op.created:
        subject = _by_guid(session, op.created[0]) or subject
    if subject is None and items:
        subject_key, subject = next(iter(items.items()))
    return subject_key, subject


def subject_guid(session, op: LoggedOp) -> str | None:
    """The GUID of the item ``op`` is about (see ``_subject``); the log does not keep an operation's result GUID."""
    if op.created:
        return op.created[0]
    _, subject = _subject(session, op)
    return guid_of(subject) if subject is not None else None


def summary(session, op: LoggedOp) -> str:
    """``op target: field, field``: the operation, its subject's display name (as it is now) and the fields set; a
    ``batch``: ``batch: hide_connector ×3, place``, its operations by name."""
    steps = _steps(op.args.get("ops")) if op.name == "batch" else None
    if steps is not None:
        counts: dict[str, int] = {}
        for step in op.args["ops"]:
            name = step.get("op") if isinstance(step.get("op"), str) else "?"
            counts[name] = counts.get(name, 0) + 1
        return "batch: " + ", ".join(name if n == 1 else f"{name} ×{n}" for name, n in counts.items())
    subject_key, subject = _subject(session, op)
    fields = [k for k in op.args if k != subject_key and k != "guid" and not _is_guid(op.args[k])]
    text = op.name
    if subject is not None:
        text += f" {_display(session, subject)}"
    if fields:
        text += f": {', '.join(fields)}"
    return text


def _is_guid(value: Any) -> bool:
    return isinstance(value, str) and value.strip().startswith("{") and value.strip().endswith("}")
