"""The items an operation touched, by GUID: what it created and what its arguments name.

Shared by everything that announces changes (the UI's events, the MCP server's change hook), so they agree."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from eacore.records import Record
from eaedit.errors import EaeditError
from eaedit.resolve import find, guid_of
from eaedit.session import LoggedOp


def merge(guids: Iterable[str | None]) -> list[str]:
    """The GUIDs in order, without blanks and repeats."""
    seen: list[str] = []
    for guid in guids:
        if guid and guid not in seen:
            seen.append(guid)
    return seen


def resolve_item(session, value: Any) -> Record | None:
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


def batch_steps(value: Any) -> list[dict[str, Any]] | None:
    """The inner operations' arguments when ``value`` is a ``batch``'s ``ops``; None for any other value."""
    if not isinstance(value, list) or not value:
        return None
    if not all(isinstance(step, dict) and isinstance(step.get("args"), dict) for step in value):
        return None
    return [step["args"] for step in value]


def arg_guids(session, args: dict[str, Any]) -> list[str]:
    """GUIDs of the items an operation's arguments name (a ``batch``: every operation's)."""
    guids: list[str | None] = []
    for value in args.values():
        steps = batch_steps(value)
        if steps is not None:
            guids += [guid for step in steps for guid in arg_guids(session, step)]
        else:
            record = resolve_item(session, value)
            guids.append(guid_of(record) if record is not None else None)
    return merge(guids)


#: The tables of the model's items, rows with a GUID of their own (what ``count_items`` counts; a package's
#: ``t_object`` twin shares its package's GUID).
ITEM_TABLES = frozenset({"t_package", "t_object", "t_attribute", "t_connector", "t_diagram"})


def count_items(session, guids: Iterable[str | None]) -> int:
    """How many of ``guids`` name an item (a package, element, attribute, connector or diagram) in the working copy
    or the original: a tag's, a stereotype's or a placement's GUID is no item of its own."""
    rows = (session.working, session.original)
    return sum(
        any(ref.table in ITEM_TABLES and rs.resolve(ref) is not None for rs in rows for ref in rs.by_guid(guid))
        for guid in merge(guids)
    )


def op_touched(session, op: LoggedOp) -> list[str]:
    """The GUIDs a logged operation touched: the ones it created, then the items its arguments name."""
    return merge([*op.created, *arg_guids(session, op.args)])
