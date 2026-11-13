from pathlib import Path

from eacore.backends.sql import load_file
from eacore.records import Record, RecordSet, Ref
from eacore.xmi.document import open_xmi
from eacore.xmi.materialise import detach, materialise
from eacore.xmi.reader import read_records

DATA = Path(__file__).parents[2] / "data"
FIXTURE = DATA / "nafv4-core.xmi"
CORE = "{753A4DFC-7876-4b00-BB5A-6274AD3817C3}"


def _project(loaded: RecordSet, like: RecordSet) -> RecordSet:
    """``loaded`` cut down to the tables, keys and columns ``like`` has; the .qea has every column."""
    out = RecordSet(loaded.tablemap)
    for table in like.tables():
        for record in loaded.records(table):
            original = like.get(table, record.key)
            columns = original.values if original is not None else record.values
            out.add(Record(table, record.key, {c: record.values.get(c) for c in columns}))
    return out


def test_materialise_loads_back(tmp_path):
    records, _ = read_records(open_xmi(FIXTURE))
    path = materialise(records, DATA / "empty.qea", tmp_path / "core.qea")
    loaded = load_file(path)
    assert _project(loaded, records).same_records(detach(records))


def test_detach_zeroes_only_references_out_of_the_export():
    records, _ = read_records(open_xmi(FIXTURE))
    detached = detach(records)
    changed = {
        (r.table, r.key, c)
        for t in records.tables()
        for r in records.records(t)
        for c, v in r.values.items()
        if detached.get(t, r.key).values[c] != v
    }
    dangling = {
        (r.table, r.key, c)
        for t in records.tables()
        for r in records.records(t)
        for c, v in r.values.items()
        if isinstance(v, Ref) and records.resolve(v) is None
    }
    assert changed == dangling
    # core's parent package (Model) is not in the export; nor is L7, which two connectors lead to
    assert ("t_package", CORE, "attr_parent_id") in changed
    assert ("t_object", CORE, "attr_package_id") in changed
    assert len(changed) == 4
    assert detached.get("t_package", CORE).values["attr_parent_id"] == 0
    assert isinstance(records.get("t_package", CORE).values["attr_parent_id"], Ref)


def test_materialise_keeps_source_row_order(tmp_path):
    """eaidl reads rows in row-id order (e.g. a package's unlinked notes), so inserts follow ``ea_localid``."""
    records, _ = read_records(open_xmi(FIXTURE))
    loaded = load_file(materialise(records, DATA / "empty.qea", tmp_path / "core.qea"))
    qea = load_file(DATA / "nafv4.qea")
    for table in ("t_package", "t_object", "t_attribute", "t_connector"):
        ordered = [r.key for r in records.records(table) if r.rid is not None]
        assert ordered, table

        def order(rs, keys=frozenset(ordered)):
            return sorted(keys, key=lambda k: rs.get(table, k).rid)

        assert order(loaded) == order(qea), table
