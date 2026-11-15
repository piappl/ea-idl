"""Write records read from an XMI export into a fresh ``.qea``, so ``.qea`` tooling can read them."""

from __future__ import annotations

import re
import warnings
from pathlib import Path
from typing import Any

from eacore.backends.sql import SqlBackend
from eacore.diff import diff
from eacore.records import Record, RecordSet, Ref, TextRefs, key_str
from eacore.verify import clear_template


#: Package links where EA stores 0 for a root; an exported package whose parent is not exported is a root.
_ROOT_LINKS = {("t_package", "attr_parent_id"), ("t_object", "attr_package_id")}
#: References EA stores as "none" when absent, with that value; zeroed with a warning when they leave the export.
#: The value is what the .qea holds for a primitive type: '0' for an attribute or parameter, NULL for
#: an operation's return type (the EA16 probe's compute(): int has Classifier NULL, its parameters '0').
_ZEROED_LINKS = {
    ("t_attribute", "attr_classifier"): "0",
    ("t_operationparams", "attr_classifier"): "0",
    ("t_operation", "attr_classifier"): None,
}
#: References held in text (``TextRefs``), with the value EA stores when the text links nothing: a
#: link leaving the export is removed from the text. A Note's PDATA4 (``idref1=<connector>;``) is
#: NULL on a Note with no links (8 of the 9 Notes in nafv4.qea; eaedit's ``UNSET`` for Note PDATA4).
_TEXT_LINKS: dict[tuple[str, str], Any] = {("t_object", "attr_pdata4"): None}
#: Diagram rows and the column naming what they show; a row whose subject leaves the export is dropped.
_DIAGRAM_SUBJECTS = {"t_diagramobjects": "attr_object_id", "t_diagramlinks": "attr_connectorid"}
#: Tagged value tables and the column holding the owner; a tag whose owner leaves the export is dropped.
_TAG_OWNERS = {
    "t_objectproperties": "attr_object_id",
    "t_attributetag": "attr_elementid",
    "t_operationtag": "attr_elementid",
    "t_connectortag": "attr_elementid",
}


class DanglingReferenceError(ValueError):
    """A record refers to a record that is not in the export, and there is no safe way to write it."""


def _refs(value: Any) -> tuple[Ref, ...]:
    """The references ``value`` holds: itself for a ``Ref``, its ``refs`` for a ``TextRefs``."""
    if isinstance(value, Ref):
        return (value,)
    return value.refs if isinstance(value, TextRefs) else ()


def _strip_links(value: TextRefs, gone: set[Ref], unset: Any) -> TextRefs | str | Any:
    """``value`` without its ``name=<id>;`` entries naming ``gone``, template and refs renumbered
    together; ``unset`` when nothing but whitespace is left, the remaining text when no link is."""
    marks = [f"\x00{i}\x00" for i in range(len(value.refs))]
    text = value.template.format(*marks)
    kept: list[tuple[str, Ref]] = []
    for mark, ref in zip(marks, value.refs):
        if ref in gone:
            text = re.sub(r"[^;=\x00]*=" + re.escape(mark) + ";?", "", text)
        else:
            kept.append((mark, ref))
    if not kept:
        return text if text.strip() else unset
    text = text.replace("{", "{{").replace("}", "}}")
    for index, (mark, _) in enumerate(kept):
        text = text.replace(mark, "{%d}" % index)
    return TextRefs(text, tuple(ref for _, ref in kept))


def _on_message(link: Record, messages: set[str]) -> bool:
    """Whether the diagram link ``link`` shows one of the sequence message connectors ``messages``."""
    subject = link.values.get("attr_connectorid")
    return isinstance(subject, Ref) and subject.key in messages


def detach(records: RecordSet) -> RecordSet:
    """Copy of ``records`` that a ``.qea`` can hold without the records the export left out.

    - A package link (``t_package.attr_parent_id``, ``t_object.attr_package_id``) to a package not in
      the set becomes 0, EA's value for a root.
    - A connector with an end outside the set is dropped, with the ``t_xref`` rows of that connector:
      EA never stores 0 as a connector end, and eaidl looks ends up.
    - An attribute's or parameter's classifier outside the set becomes ``'0'``, EA's text for no
      classifier; an operation's return type classifier becomes NULL, as for a primitive return type.
    - A tagged value whose owner is outside the set, or is a dropped connector, is dropped.
    - A link held in text (a Note's PDATA4 ``idref1=<connector>;``) to a record outside the set or
      to a dropped connector is removed from the text; with no link left the column takes EA's
      value for none (NULL for a Note's PDATA4).
    - A diagram link of a sequence message is dropped silently: the .qea holds none.
    - A diagram object or link whose element or connector is outside the set, or is a dropped
      connector, is dropped.
    - One warning lists the dropped connectors, the dropped diagram rows, the dropped tagged values, the zeroed classifiers
      and the removed links.
    - Any other reference to a missing record raises ``DanglingReferenceError``.

    ``records`` is not changed.
    """
    dropped = {
        record.key
        for record in records.records("t_connector")
        if any(records.resolve(ref) is None for v in record.values.values() for ref in _refs(v))
    }

    def gone(ref: Ref) -> bool:
        return records.resolve(ref) is None or (ref.table == "t_connector" and ref.key in dropped)

    tags = {
        (table, record.key)
        for table, column in _TAG_OWNERS.items()
        for record in records.records(table)
        if isinstance(owner := record.values.get(column), Ref) and gone(owner)
    }
    shown = {
        (table, record.key)
        for table, column in _DIAGRAM_SUBJECTS.items()
        for record in records.records(table)
        if isinstance(subject := record.values.get(column), Ref) and gone(subject)
    }
    # EA's export writes a diagram link for a sequence message; the .qea has none (the message is shown
    # through its connector's DiagramID), and eaidl would list it as a diagram connector
    messages = {
        record.key
        for record in records.records("t_connector")
        if record.values.get("attr_connector_type") == "Sequence"
    }
    zeroed: list[str] = []
    unlinked: list[str] = []
    out = RecordSet(records.tablemap)
    for table in records.tables():
        for record in records.records(table):
            if (
                (table == "t_connector" and record.key in dropped)
                or (table == "t_xref" and record.values.get("attr_client") in dropped)
                or (table, record.key) in tags
                or (table, record.key) in shown
                or (table == "t_diagramlinks" and _on_message(record, messages))
            ):
                continue
            values = dict(record.values)
            for column, value in record.values.items():
                if isinstance(value, TextRefs):
                    lost = [ref for ref in value.refs if gone(ref)]
                    if not lost:
                        continue
                    if (table, column) not in _TEXT_LINKS:
                        raise DanglingReferenceError(
                            f"{table} {key_str(record.key)}.{column} refers to {lost[0].table} "
                            f"{key_str(lost[0].key)}, which is not in the export"
                        )
                    values[column] = _strip_links(value, set(lost), _TEXT_LINKS[(table, column)])
                    unlinked.extend(
                        f"{table} {key_str(record.key)}.{column} -> {ref.table} {key_str(ref.key)}" for ref in lost
                    )
                    continue
                if not isinstance(value, Ref) or records.resolve(value) is not None:
                    continue
                if (table, column) in _ZEROED_LINKS:
                    values[column] = _ZEROED_LINKS[(table, column)]
                    zeroed.append(f"{table} {key_str(record.key)}.{column}")
                elif (table, column) in _ROOT_LINKS:
                    values[column] = 0
                else:
                    raise DanglingReferenceError(
                        f"{table} {key_str(record.key)}.{column} refers to {value.table} "
                        f"{key_str(value.key)}, which is not in the export"
                    )
            out.add(Record(table, record.key, values, record.rid))
    parts = []
    if dropped:
        parts.append(
            f"dropped {len(dropped)} connector(s) with an end outside the export: {', '.join(sorted(dropped))}"
        )
    if tags:
        parts.append(
            f"dropped {len(tags)} tagged value(s) of records outside the export: "
            + ", ".join(f"{table} {key_str(key)}" for table, key in sorted(tags))
        )
    if shown:
        parts.append(
            f"dropped {len(shown)} diagram object(s) or link(s) showing records outside the export: "
            + ", ".join(f"{table} {key_str(key)}" for table, key in sorted(shown))
        )
    if zeroed:
        parts.append(f"zeroed {len(zeroed)} reference(s) to records outside the export: {', '.join(sorted(zeroed))}")
    if unlinked:
        parts.append(f"removed {len(unlinked)} link(s) to records outside the export: {', '.join(sorted(unlinked))}")
    if parts:
        warnings.warn("; ".join(parts), stacklevel=2)
    return out


def _insert_order(records: RecordSet, record: Record) -> tuple:
    """IDs are allocated in insert order, and readers that list rows without ORDER BY get them in
    row-id order, so rows go in by source row id where known (``rid``), as in the source.

    A package's t_object row has no source Object_ID in the file. EA creates it together with the
    t_package row, so it follows its package's source Package_ID, after the rows with a known id.
    """
    if record.rid is not None:
        return (record.table, 0, record.rid)
    package = record.values.get("attr_pdata1") if record.table == "t_object" else None
    target = records.resolve(package) if isinstance(package, Ref) else None
    if target is not None and target.rid is not None:
        return (record.table, 1, target.rid)
    return (record.table, 2, 0)


def materialise(records: RecordSet, template: Path, dest: Path) -> Path:
    """Copy ``template`` to ``dest``, empty it and insert ``detach(records)``; return ``dest``.

    Integer IDs are whatever SQLite allocates; identity is by GUID. Within a table, records are
    inserted in source row order where known (see ``_insert_order``), then in key order.
    """
    detached = detach(records)  # raises before anything is written
    clear_template(template, dest, id_offset=0)
    backend = SqlBackend.for_file(dest)
    try:
        changes = diff(backend.load(), detached)
        changes.inserts.sort(key=lambda insert: _insert_order(records, insert.record))
        backend.apply(changes)
    finally:
        backend.close()
    return dest
