import json
import time
from pathlib import Path

import pytest

from eacore.records import Record, Ref
from eaedit import Session
from eaedit.ops import OPERATIONS
from eaedit.resolve import guid_of
from eaedit.ui import read
from eaedit.ui.index import ReadIndex, index_for

#: What the whole-table-scan implementation returned for nafv4.qea, captured before the index existed
#: (regenerate with ``uv run python tests/ui/data/make_read_golden.py <out.json>`` from the repository root).
GOLDEN = json.loads((Path(__file__).parent / "data" / "read_golden.json").read_text())


@pytest.fixture
def s(model_copy):
    return Session.open(model_copy, focus=[], policy="off")


def _dump(models):
    return json.loads(json.dumps([m.model_dump() for m in models], sort_keys=True, default=str))


def test_index_is_cached_per_version(s):
    first = index_for(s)
    assert isinstance(first, ReadIndex)
    assert index_for(s) is first
    s.run("create_element", package="Model::core::data", name="Fresh")
    assert index_for(s) is not first


def test_index_matches_scans(s):
    """Children of every package and element, every diagram and every element's details equal the scans' result."""
    assert _dump(read.children(s, None)) == GOLDEN["children"][""]
    for guid, expected in GOLDEN["children"].items():
        if guid:
            assert _dump(read.children(s, guid)) == expected, guid
    for guid, expected in GOLDEN["diagrams"].items():
        got = json.loads(json.dumps(read.diagram(s, guid).model_dump(), sort_keys=True, default=str))
        assert got == expected, guid
    for guid, expected in GOLDEN["details"].items():
        got = json.loads(json.dumps(read.details(s, guid).model_dump(), sort_keys=True, default=str))
        assert got == expected, guid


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
    read.children(s, "Model::core::data")  # builds the index for this version
    start = time.perf_counter()
    rows = read.children(s, "Model::core::data")
    assert time.perf_counter() - start < 0.5
    assert len(rows) >= 5000
    guid = guid_of(s.working.resolve(s.find("Model::core::data::identifier", kinds=("diagram",))))
    start = time.perf_counter()
    read.diagram(s, guid)
    assert time.perf_counter() - start < 0.2
    first = guid_of(s.working.resolve(s.find("Model::core::data::Bulk00000", kinds=("element",))))
    start = time.perf_counter()
    assert len(read.children(s, first)) == 4
    assert time.perf_counter() - start < 0.2
