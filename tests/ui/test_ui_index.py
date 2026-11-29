import time
from unittest.mock import patch

import pytest

import ui_edit_refs_oracle
import ui_read_oracle as oracle

from eacore.records import Record, Ref
from eaedit import Session
from eaedit.ops import OPERATIONS
from eaedit.resolve import guid_of, is_package_twin
from eaedit.ui import read
from eaedit.ui.index import ReadIndex, index_for


@pytest.fixture
def s(model_copy):
    return Session.open(model_copy, focus=[], policy="off")


def test_index_is_cached_per_version(s):
    first = index_for(s)
    assert isinstance(first, ReadIndex)
    assert index_for(s) is first
    s.run("create_element", package="Model::core::data", name="Fresh")
    assert index_for(s) is not first


def _guids(s, table, skip_twins=False):
    return [guid_of(r) for r in s.working.records(table) if not (skip_twins and is_package_twin(r))]


def _assert_matches_oracle(s):
    """Every read of the indexed implementation equals the scan implementation's, for every record.

    The oracle predates change marks, so they are left out here (test_ui_edit covers them)."""
    with patch.object(read, "marks_for", lambda session: {}):
        _compare_with_oracle(s)


def _compare_with_oracle(s):
    assert [n.model_dump() for n in read.children(s, None)] == [n.model_dump() for n in oracle.children(s, None)]
    for guid in [*_guids(s, "t_package"), *_guids(s, "t_object", skip_twins=True)]:
        assert [n.model_dump() for n in read.children(s, guid)] == [
            n.model_dump() for n in oracle.children(s, guid)
        ], guid
    for table in ("t_package", "t_object", "t_attribute", "t_connector", "t_diagram"):
        for guid in _guids(s, table, skip_twins=True):
            # The read oracle predates the edit-support members; their own scan oracle checks them. The IDL kind
            # members read only the item's own stereotypes (test_ui_catalogue). ``diagrams`` and ``path`` are checked
            # against the placements and the tree itself (test_ui_read). The sequence members (operations, classifiers,
            # operands) are checked in test_ui_sequence_operations.
            edit = {"refs", "used_by", "related", "kind_options", "idl_kind", "literal_rows", "diagrams", "path"}
            edit |= {"operation_options", "operation_state", "classifier_options", "operands"}
            mine = read.details(s, guid).model_dump()
            assert {k: v for k, v in mine.items() if k not in edit} == oracle.details(s, guid).model_dump(
                exclude=edit
            ), guid
            assert {k: mine[k] for k in ("refs", "used_by", "related")} == ui_edit_refs_oracle.edit_refs(s, guid), guid
            assert mine["literal_rows"] == ui_edit_refs_oracle.literal_rows(s, guid), guid
    # The oracle does not follow a sequence diagram's messages, its notice, whether room can be made on it, its drop
    # choices and its lifelines' and fragments' head texts, fills and operands (test_ui_sequence and
    # test_ui_sequence_operations check them).
    for guid in _guids(s, "t_diagram"):
        newer = {}
        if read.diagram(s, guid).type == "Sequence":
            newer = {
                "messages": True,
                "notice": True,
                "can_make_room": True,
                "drops": True,
                "objects": {"__all__": {"display_name", "fill", "operands"}},
            }
        assert read.diagram(s, guid).model_dump(exclude=newer) == oracle.diagram(s, guid).model_dump(
            exclude=newer
        ), guid


def test_index_matches_scans(s):
    _assert_matches_oracle(s)


def test_index_matches_scans_on_an_edited_model(s, monkeypatch):
    data = "Model::core::data"
    measurement = guid_of(s.working.resolve(s.find(f"{data}::Measurement", kinds=("element",))))
    s.run("update_element", el=measurement, name="Renamed")
    fresh = s.run("create_element", package=data, name="Fresh").guid
    s.run("add_attribute", el=fresh, name="size", type="Renamed")
    s.run("add_attribute", el=fresh, name="label", type="string")
    colour = s.run("create_element", package=data, name="Colour", type="Enumeration").guid
    for literal in ("RED", "GREEN", "BLUE"):
        s.run("add_attribute", el=colour, name=literal, notes=f"{literal} notes")
    s.run("move_attribute", attr=read.details(s, colour).literal_rows[2].guid, position=0)
    connector = next(
        c for c in s.working.records("t_connector") if c.values.get("attr_connector_type") == "Association"
    )
    s.run("delete_connector", conn=guid_of(connector))
    diagram_guid = guid_of(s.working.resolve(s.find("Model::core::data::identifier", kinds=("diagram",))))
    d = s.working.resolve(s.find(diagram_guid, kinds=("diagram",)))
    obj = next(
        r for r in s.working.records("t_diagramobjects") if r.values.get("attr_diagram_id") == Ref("t_diagram", d.key)
    )
    changed = Record(obj.table, obj.key, {**obj.values, "attr_object_id": "999999"}, obj.rid)
    monkeypatch.setitem(OPERATIONS, "test_dangle", lambda session: session.put(changed))
    s.run("test_dangle")
    _assert_matches_oracle(s)


def test_failed_run_leaves_the_index_equal_to_a_fresh_build(s, monkeypatch):
    before = index_for(s)

    def broken(session):
        session.put(Record("t_object", 77, {"attr_object_id": 77, "attr_object_type": "Class", "attr_name": "Ghost"}))
        raise RuntimeError("nope")

    monkeypatch.setitem(OPERATIONS, "test_broken", broken)
    with pytest.raises(RuntimeError):
        s.run("test_broken")
    after = index_for(s)
    assert after is not before
    assert after == ReadIndex.build(s.working)
    assert after == before


def test_index_rebuilt_after_op(s):
    data = "Model::core::data"
    guid = guid_of(s.working.resolve(s.find(f"{data}::Measurement", kinds=("element",))))
    assert "Measurement" in {n.name for n in read.children(s, data)}
    s.run("update_element", el=guid, name="Renamed")
    names = {n.name for n in read.children(s, data)}
    assert "Renamed" in names and "Measurement" not in names
    s.undo()
    assert "Measurement" in {n.name for n in read.children(s, data)}


def _bulk(session, monkeypatch, package_key, classes=5000, attrs=4):
    """Insert the records of a 5 000-class model through one throwaway operation.

    Exists only because creating this many elements through ``create_element`` costs minutes, not seconds.
    """

    def insert(sess):
        base = 10_000_000
        owner = Ref("t_package", package_key)
        for i in range(classes):
            oid = base + i
            sess.put(
                Record(
                    "t_object",
                    oid,
                    {
                        "attr_object_id": oid,
                        "attr_object_type": "Class",
                        "attr_name": f"Bulk{i:05d}",
                        "attr_ea_guid": f"{{BBBBBBBB-0000-0000-0000-{i:012d}}}",
                        "attr_package_id": owner,
                    },
                )
            )
            for j in range(attrs):
                aid = base * 2 + i * attrs + j
                sess.put(
                    Record(
                        "t_attribute",
                        aid,
                        {
                            "attr_id": aid,
                            "attr_object_id": Ref("t_object", oid),
                            "attr_name": f"a{j}",
                            "attr_type": "string",
                            "attr_pos": j,
                            "attr_ea_guid": f"{{CCCCCCCC-0000-0000-0000-{i * attrs + j:012d}}}",
                        },
                    )
                )

    monkeypatch.setitem(OPERATIONS, "test_bulk", insert)
    session.run("test_bulk")


def test_large_model_tree_is_fast(s, monkeypatch):
    package = s.working.resolve(s.find("Model::core::data", kinds=("package",)))
    _bulk(s, monkeypatch, package.key)
    start = time.perf_counter()
    index_for(s)
    build = time.perf_counter() - start
    print(f"index build: {build:.3f} s")
    assert build < 10

    # Load-robust and regression-catching: each indexed read is timed against the scan-based test oracle on the same
    # model in the same run (best of three each, one run of the 16 s package scan), and must be at least 5x faster. Load slows both alike, an O(model)
    # indexed path would not be faster than the scan. The absolute ceiling is only a hang guard.
    def best(fn, runs=3):
        took, result = float("inf"), None
        for _ in range(runs):
            start = time.perf_counter()
            result = fn()
            took = min(took, time.perf_counter() - start)
        return took, result

    def timed(what, indexed, scan, scan_runs=3):
        fast, result = best(indexed)
        slow, _ = best(scan, scan_runs)
        print(f"{what}: indexed {fast:.4f} s, scan {slow:.4f} s")
        assert fast < 30, (what, fast)
        assert fast <= slow / 5, (what, fast, slow)
        return result

    rows = timed(
        "children of the package",
        lambda: read.children(s, "Model::core::data"),
        lambda: oracle.children(s, "Model::core::data"),
        scan_runs=1,  # about 16 s a run
    )
    assert len(rows) >= 5000
    diagram = guid_of(s.working.resolve(s.find("Model::core::data::identifier", kinds=("diagram",))))
    timed("diagram", lambda: read.diagram(s, diagram), lambda: oracle.diagram(s, diagram))
    first = guid_of(s.working.resolve(s.find("Model::core::data::Bulk00000", kinds=("element",))))
    kids = timed("children of a class", lambda: read.children(s, first), lambda: oracle.children(s, first))
    assert len(kids) == 4
    info = timed("details of a class", lambda: read.details(s, first), lambda: oracle.details(s, first))
    assert len(info.attributes) == 4
    attribute = info.attributes[0].guid
    # one attribute's details cost the same either way (microseconds): only the hang guard applies
    assert best(lambda: read.details(s, attribute))[0] < 30
