"""Write records read from an XMI export into a fresh ``.qea``, so ``.qea`` tooling can read them."""

from __future__ import annotations

import warnings
from pathlib import Path

from eacore.backends.sql import SqlBackend
from eacore.diff import diff
from eacore.records import Record, RecordSet, Ref, key_str
from eacore.verify import clear_template


#: Package links where EA stores 0 for a root; an exported package whose parent is not exported is a root.
_ROOT_LINKS = {("t_package", "attr_parent_id"), ("t_object", "attr_package_id")}
#: References EA stores as "none" when absent, with that value; zeroed with a warning when they leave the export.
_ZEROED_LINKS = {("t_attribute", "attr_classifier"): "0"}
#: Tagged value tables and the column holding the owner; a tag whose owner leaves the export is dropped.
_TAG_OWNERS = {
    "t_objectproperties": "attr_object_id",
    "t_attributetag": "attr_elementid",
    "t_operationtag": "attr_elementid",
    "t_connectortag": "attr_elementid",
}


class DanglingReferenceError(ValueError):
    """A record refers to a record that is not in the export, and there is no safe way to write it."""


def detach(records: RecordSet) -> RecordSet:
    """Copy of ``records`` that a ``.qea`` can hold without the records the export left out.

    - A package link (``t_package.attr_parent_id``, ``t_object.attr_package_id``) to a package not in
      the set becomes 0, EA's value for a root.
    - A connector with an end outside the set is dropped, with the ``t_xref`` rows of that connector:
      EA never stores 0 as a connector end, and eaidl looks ends up.
    - An attribute's classifier outside the set becomes ``'0'``, EA's text for no classifier.
    - A tagged value whose owner is outside the set, or is a dropped connector, is dropped.
    - One warning lists the dropped connectors, the dropped tagged values and the zeroed classifiers.
    - Any other reference to a missing record raises ``DanglingReferenceError``.

    ``records`` is not changed.
    """
    dropped = {
        record.key
        for record in records.records("t_connector")
        if any(isinstance(v, Ref) and records.resolve(v) is None for v in record.values.values())
    }
    tags = {
        (table, record.key)
        for table, column in _TAG_OWNERS.items()
        for record in records.records(table)
        if isinstance(owner := record.values.get(column), Ref)
        and (records.resolve(owner) is None or (owner.table == "t_connector" and owner.key in dropped))
    }
    zeroed: list[str] = []
    out = RecordSet(records.tablemap)
    for table in records.tables():
        for record in records.records(table):
            if (
                (table == "t_connector" and record.key in dropped)
                or (table == "t_xref" and record.values.get("attr_client") in dropped)
                or (table, record.key) in tags
            ):
                continue
            values = dict(record.values)
            for column, value in record.values.items():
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
    if zeroed:
        parts.append(f"zeroed {len(zeroed)} reference(s) to records outside the export: {', '.join(sorted(zeroed))}")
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
