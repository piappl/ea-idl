"""Record parity of XMI exports with the ``.qea`` they were exported from."""

from pathlib import Path

import pytest

from eacore.backends import XmiBackend
from eacore.backends.sql import load_file
from eacore.records import Record, RecordSet, Ref
from eacore.tablemap import EA_TABLEMAP
from eacore.xmi.parity import Gap, apply_known_gaps, compare_to_qea

DATA = Path(__file__).parents[2] / "data"
FIXTURES = ["nafv4-core.xmi", "nafv4-model.xmi"]

#: Gaps between the XMI reader and the ``.qea``, keyed by ``(table, column, kind)``, with the reason each is allowed.
#: Every entry must still occur in at least one fixture, so an entry is removed as soon as its gap is closed.
KNOWN_GAPS: dict[tuple[str, str | None, str], str] = {
    # t_attribute
    ("t_attribute", "attr_allowduplicates", "column"): "stage 2 task 3",
    ("t_attribute", "attr_classifier", "column"): "stage 2 task 3",
    ("t_attribute", "attr_const", "column"): "stage 2 task 3",
    ("t_attribute", "attr_containment", "column"): "stage 2 task 3",
    ("t_attribute", "attr_scope", "column"): "stage 2 task 3",
    ("t_attribute", "attr_styleex", "column"): "stage 2 task 3",
    # t_connector
    ("t_connector", "attr_btm_mid_label", "column"): "stage 2 task 4",
    ("t_connector", "attr_destchangeable", "column"): "stage 2 task 4",
    ("t_connector", "attr_destisnavigable", "column"): "stage 2 task 4",
    ("t_connector", "attr_deststyle", "column"): "stage 2 task 4",
    ("t_connector", "attr_destts", "column"): "stage 2 task 4",
    ("t_connector", "attr_diagramid", "column"): "stage 2 task 4",
    ("t_connector", "attr_end_edge", "column"): "stage 2 task 4",
    ("t_connector", "attr_headstyle", "column"): "stage 2 task 4",
    ("t_connector", "attr_isbold", "column"): "stage 2 task 4",
    ("t_connector", "attr_isleaf", "column"): "stage 2 task 4",
    ("t_connector", "attr_isroot", "column"): "stage 2 task 4",
    ("t_connector", "attr_linecolor", "column"): "stage 2 task 4",
    ("t_connector", "attr_linestyle", "column"): "stage 2 task 4",
    ("t_connector", "attr_pdata5", "column"): "stage 2 task 4",
    ("t_connector", "attr_ptendx", "column"): "stage 2 task 4",
    ("t_connector", "attr_ptendy", "column"): "stage 2 task 4",
    ("t_connector", "attr_ptstartx", "column"): "stage 2 task 4",
    ("t_connector", "attr_ptstarty", "column"): "stage 2 task 4",
    ("t_connector", "attr_routestyle", "column"): "stage 2 task 4",
    ("t_connector", "attr_seqno", "column"): "stage 2 task 4",
    ("t_connector", "attr_sourcechangeable", "column"): "stage 2 task 4",
    ("t_connector", "attr_sourceisnavigable", "column"): "stage 2 task 4",
    ("t_connector", "attr_sourcestyle", "column"): "stage 2 task 4",
    ("t_connector", "attr_sourcets", "column"): "stage 2 task 4",
    ("t_connector", "attr_start_edge", "column"): "stage 2 task 4",
    ("t_connector", "attr_target2", "column"): "stage 2 task 4",
    ("t_connector", "attr_top_end_label", "column"): "stage 2 task 4",
    ("t_connector", "attr_virtualinheritance", "column"): "stage 2 task 4",
    # whole-model fixture only: the sequence messages of package p2
    ("t_connector", "attr_name", "column"): "stage 2 task 4",
    ("t_connector", "attr_pdata1", "column"): "stage 2 task 4",
    ("t_connector", "attr_pdata2", "column"): "stage 2 task 4",
    ("t_connector", "attr_pdata3", "column"): "stage 2 task 4",
    ("t_connector", "attr_pdata4", "column"): "stage 2 task 4",
    ("t_connector", "attr_sourceisaggregate", "column"): "stage 2 task 4",
    ("t_connector", "attr_stateflags", "column"): "stage 2 task 4",
    ("t_connector", "attr_styleex", "column"): "stage 2 task 4",
    ("t_xref", None, "missing_row"): "stage 2 task 4",
    # t_object / t_package
    ("t_object", "attr_abstract", "column"): "stage 2 task 2",
    ("t_object", "attr_author", "column"): "stage 2 task 2",
    ("t_object", "attr_backcolor", "column"): "stage 2 task 2",
    ("t_object", "attr_bordercolor", "column"): "stage 2 task 2",
    ("t_object", "attr_borderstyle", "column"): "stage 2 task 2",
    ("t_object", "attr_borderwidth", "column"): "stage 2 task 2",
    ("t_object", "attr_classifier", "column"): "stage 2 task 2",
    ("t_object", "attr_complexity", "column"): "stage 2 task 2",
    ("t_object", "attr_createddate", "column"): "stage 2 task 2",
    ("t_object", "attr_diagram_id", "column"): "stage 2 task 2",
    ("t_object", "attr_effort", "column"): "stage 2 task 2",
    ("t_object", "attr_fontcolor", "column"): "stage 2 task 2",
    ("t_object", "attr_gentype", "column"): "stage 2 task 2",
    ("t_object", "attr_isactive", "column"): "stage 2 task 2",
    ("t_object", "attr_isleaf", "column"): "stage 2 task 2",
    ("t_object", "attr_isroot", "column"): "stage 2 task 2",
    ("t_object", "attr_isspec", "column"): "stage 2 task 2",
    ("t_object", "attr_modifieddate", "column"): "stage 2 task 2",
    ("t_object", "attr_ntype", "column"): "stage 2 task 2",
    ("t_object", "attr_pdata1", "column"): "stage 2 task 2",
    ("t_object", "attr_pdata4", "column"): "stage 2 task 2",
    ("t_object", "attr_phase", "column"): "stage 2 task 2",
    ("t_object", "attr_scope", "column"): "stage 2 task 2",
    ("t_object", "attr_status", "column"): "stage 2 task 2",
    ("t_object", "attr_tagged", "column"): "stage 2 task 2",
    ("t_object", "attr_version", "column"): "stage 2 task 2",
    # the whole-model export's root package (Model) is read as a t_object row instead of a t_package row
    ("t_object", None, "extra_row"): "stage 2 task 2",
    ("t_package", "attr_createddate", "column"): "stage 2 task 2",
    ("t_package", "attr_iscontrolled", "column"): "stage 2 task 2",
    ("t_package", "attr_lastloaddate", "column"): "stage 2 task 2",
    ("t_package", "attr_logxml", "column"): "stage 2 task 2",
    ("t_package", "attr_modifieddate", "column"): "stage 2 task 2",
    ("t_package", "attr_packageflags", "column"): "stage 2 task 2",
    ("t_package", "attr_protected", "column"): "stage 2 task 2",
    ("t_package", "attr_usedtd", "column"): "stage 2 task 2",
    ("t_package", "attr_version", "column"): "stage 2 task 2",
    # tagged values
    ("t_connectortag", None, "missing_row"): "stage 2 task 5",
    ("t_objectproperties", None, "missing_row"): "stage 2 task 5",
    ("t_taggedvalue", None, "missing_row"): "stage 2 task 5",
    # diagrams
    ("t_diagram", None, "missing_row"): "stage 5 (diagrams)",
    ("t_diagramlinks", None, "missing_row"): "stage 5 (diagrams)",
    ("t_diagramobjects", None, "missing_row"): "stage 5 (diagrams)",
}


@pytest.fixture(scope="module")
def qea() -> RecordSet:
    return load_file(DATA / "nafv4.qea")


@pytest.fixture(scope="module")
def gaps(qea) -> dict[str, list[Gap]]:
    return {name: compare_to_qea(XmiBackend.for_file(DATA / name).load(), qea) for name in FIXTURES}


@pytest.mark.parametrize("fixture", FIXTURES, ids=["core", "model"])
def test_record_parity(gaps, fixture):
    assert apply_known_gaps(gaps[fixture], KNOWN_GAPS) == []


def test_known_gaps_are_not_stale(gaps):
    seen = {(g.table, g.column, g.kind) for found in gaps.values() for g in found}
    assert sorted(set(KNOWN_GAPS) - seen, key=str) == []


def test_known_gaps_have_reasons():
    assert all(isinstance(reason, str) and reason for reason in KNOWN_GAPS.values())


def test_core_gaps_as_measured(gaps):
    """Row gaps of the core export (column gaps are pinned by KNOWN_GAPS and its ratchet)."""
    rows = {(g.table, g.kind): g.count for g in gaps["nafv4-core.xmi"] if g.column is None}
    assert rows == {
        ("t_connectortag", "missing_row"): 2,
        ("t_diagram", "missing_row"): 8,
        ("t_diagramlinks", "missing_row"): 30,
        ("t_diagramobjects", "missing_row"): 38,
        ("t_objectproperties", "missing_row"): 69,
        ("t_taggedvalue", "missing_row"): 1,
        ("t_xref", "missing_row"): 8,
    }


def test_root_package_object_row_is_compared(gaps):
    """core's own t_object row is owned by Model, outside the export, but belongs to the exported package core."""
    assert [g for g in gaps["nafv4-core.xmi"] if g.table == "t_object" and g.kind == "extra_row"] == []


def test_harness_scopes_package_object_with_its_package():
    xmi, qea = _pair(1, 1)
    for rs in (xmi, qea):
        rs.add(
            Record(
                "t_object",
                "{P}",
                {"attr_package_id": Ref("t_package", "{OUT}"), "attr_pdata1": Ref("t_package", "{P}")},
            )
        )
    assert compare_to_qea(xmi, qea) == []


def _pair(xmi_value, qea_value) -> tuple[RecordSet, RecordSet]:
    sets = []
    for value in (xmi_value, qea_value):
        rs = RecordSet(EA_TABLEMAP)
        rs.add(Record("t_package", "{P}", {"attr_ea_guid": "{P}", "attr_name": "p"}))
        rs.add(
            Record(
                "t_object",
                "{O}",
                {"attr_ea_guid": "{O}", "attr_package_id": Ref("t_package", "{P}"), "attr_effort": value},
            )
        )
        sets.append(rs)
    return sets[0], sets[1]


def test_harness_does_not_equate_none_and_zero_by_default():
    assert compare_to_qea(*_pair(None, 0)) == [Gap("t_object", "attr_effort", "column", 1)]


def test_harness_does_not_equate_none_and_empty():
    assert compare_to_qea(*_pair("", None)) == [Gap("t_object", "attr_effort", "column", 1)]


def test_harness_equal_sets_have_no_gaps():
    assert compare_to_qea(*_pair(3, 3)) == []


def test_harness_row_gaps_and_scope():
    xmi, qea = _pair(1, 1)
    xmi.add(Record("t_object", "{X}", {"attr_package_id": Ref("t_package", "{P}")}))
    qea.add(Record("t_object", "{M}", {"attr_package_id": Ref("t_package", "{P}")}))
    # a package outside the export, and its contents: out of scope
    qea.add(Record("t_package", "{Q}", {"attr_name": "q"}))
    qea.add(Record("t_object", "{N}", {"attr_package_id": Ref("t_package", "{Q}")}))
    assert compare_to_qea(xmi, qea) == [
        Gap("t_object", None, "extra_row", 1),
        Gap("t_object", None, "missing_row", 1),
    ]


def test_apply_known_gaps():
    found = [Gap("t_object", "attr_x", "column", 2), Gap("t_diagram", None, "missing_row", 3)]
    assert apply_known_gaps(found, {("t_diagram", None, "missing_row"): "stage 5 (diagrams)"}) == found[:1]
