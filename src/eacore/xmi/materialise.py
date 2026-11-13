"""Write records read from an XMI export into a fresh ``.qea``, so ``.qea`` tooling can read them."""

from __future__ import annotations

from pathlib import Path

from eacore.backends.sql import SqlBackend
from eacore.diff import diff
from eacore.records import Record, RecordSet, Ref
from eacore.verify import clear_template


def detach(records: RecordSet) -> RecordSet:
    """Copy of ``records`` with every ``Ref`` to a record not in the set replaced by 0.

    An export of one package leaves out its parent, so the exported root points outside the file;
    0 is what EA stores for "no parent", as for a repository root.
    """
    out = RecordSet(records.tablemap)
    for table in records.tables():
        for record in records.records(table):
            values = {
                column: 0 if isinstance(value, Ref) and records.resolve(value) is None else value
                for column, value in record.values.items()
            }
            out.add(Record(table, record.key, values, record.rid))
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
    clear_template(template, dest, id_offset=0)
    backend = SqlBackend.for_file(dest)
    try:
        changes = diff(backend.load(), detach(records))
        changes.inserts.sort(key=lambda insert: _insert_order(records, insert.record))
        backend.apply(changes)
    finally:
        backend.close()
    return dest
