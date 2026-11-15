"""Semantic diff between two record sets."""

from eacore.changes import ChangeSet, Delete, Insert, Update
from eacore.records import RecordSet, key_str


def diff(a: RecordSet, b: RecordSet) -> ChangeSet:
    """Changes that turn ``a`` into ``b``. Records match by (table, key), so renumbering is invisible; inserts keep
    ``b``'s row id order."""
    changes = ChangeSet()
    for table in sorted(set(a.tables()) | set(b.tables())):
        keys_a, keys_b = a.keys(table), b.keys(table)
        for key in sorted(keys_a - keys_b, key=key_str):
            changes.deletes.append(Delete(table, key, a.get(table, key)))
        # A table's inserts go in row id order where ``b`` gives one (the order its rows were made: a backend
        # allocates new ids in this order), then by key.
        added = [b.get(table, key) for key in keys_b - keys_a]
        for record in sorted(added, key=lambda r: (r.rid is None, r.rid or 0, key_str(r.key))):
            changes.inserts.append(Insert(record))
        for key in sorted(keys_a & keys_b, key=key_str):
            old, new = a.get(table, key).values, b.get(table, key).values
            changed = {c: (old.get(c), new.get(c)) for c in sorted(old.keys() | new.keys()) if old.get(c) != new.get(c)}
            if changed:
                changes.updates.append(Update(table, key, changed))
    return changes
