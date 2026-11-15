"""Record parity of XMI exports with the ``.qea`` they were exported from."""

from collections import Counter
from pathlib import Path

import pytest

from eacore.backends import XmiBackend
from eacore.backends.sql import load_file
from eacore.records import Record, RecordSet, Ref
from eacore.tablemap import EA_TABLEMAP
from eacore.xmi.parity import Gap, _scope, apply_known_gaps, compare_to_qea

DATA = Path(__file__).parents[2] / "data"
FIXTURES = ["nafv4-core.xmi", "nafv4-model.xmi", "nafv4-probe-core.xmi", "nafv4-probe5-before.xmi"]
#: The ``.qea`` each XMI was exported from. The probe pair is EA 16's export of a purpose-built package; the probe5
#: pair is the same package after probe 5 added diagrams, classes, connectors and packages through EA's API.
QEA_OF = {
    "nafv4-core.xmi": "nafv4.qea",
    "nafv4-model.xmi": "nafv4.qea",
    "nafv4-probe-core.xmi": "nafv4-probe.qea",
    "nafv4-probe5-before.xmi": "nafv4-probe5-before.qea",
}
IDS = ["core", "model", "probe", "probe5"]

#: Gaps between the XMI reader and the ``.qea``, keyed by ``(table, column, kind)``, with the reason each is allowed.
#: Every entry must still occur in at least one fixture, so an entry is removed as soon as its gap is closed.
#: XMI.md ("What reading XMI gives") states the same gaps for users; keep the two in step.
KNOWN_GAPS: dict[tuple[str, str | None, str], str] = {
    # t_attribute: the XMI carries the rest (stage 2 task 3). Each key below covers only the rows
    # test_attribute_column_gaps_as_measured pins.
    # .qea NULL; EA's exporter always writes properties/@changeability="changeable", which reads as 0
    # (S2-R4). EA's own import of it stores 0 too (baseline-diff: const None -> 0)
    ("t_attribute", "attr_const", "column"): "EA export default",
    # the .qea has NULL for two attributes typed EAJava_int; the XMI cannot tell them from the other
    # rows, and EA's import stores '0' (baseline-diff: classifier None -> '0'). The two with no UML type
    # read as '0', as the .qea has them and as EA's API stores a new enumeration literal (probe 4), though
    # EA's own import of the export stores None for them (baseline-diff: '0' -> None)
    ("t_attribute", "attr_classifier", "column"): "EA baseline loss",
    # t_connector: the XMI carries the rest (stage 2 task 4). Each key below covers only the rows
    # test_connector_column_gaps_as_measured pins.
    # labels/@rt is EA's display label of the target role, written for every named role; the .qea
    # holds it in one row only, and EA's import stores it in all (baseline-diff: top_end_label None -> '+…')
    ("t_connector", "attr_top_end_label", "column"): "EA baseline loss",
    # .qea 'SX=0;SY=0;EX=0;EY=0;…'; EA writes privatedata5 only for sequence messages, and there
    # without the label geometry (LMT=CX=…, never in the file); baseline-diff: pdata5 'SX=…' -> None
    ("t_connector", "attr_pdata5", "column"): "EA baseline loss",
    # .qea 0; nothing in the XMI, and EA's import stores NULL (baseline-diff: target2 0 -> None)
    ("t_connector", "attr_target2", "column"): "EA baseline loss",
    # .qea 0; connectors with no modifiers element (2 core, 2 + 3 sequence messages in model);
    # baseline-diff: isroot/isleaf 0 -> None
    ("t_connector", "attr_isleaf", "column"): "EA baseline loss",
    ("t_connector", "attr_isroot", "column"): "EA baseline loss",
    # .qea 0; EA writes no diagram id, edge, end points or bold for a connector. A sequence message's
    # diagram (extendedProperties/@diagram) and points (sequence_points) are read. Non-zero edges and
    # points are lost by EA's import (baseline-diff: end_edge 4 -> 0, ptendx 406 -> 0).
    ("t_connector", "attr_diagramid", "column"): "not in XMI",
    ("t_connector", "attr_end_edge", "column"): "not in XMI",
    ("t_connector", "attr_start_edge", "column"): "not in XMI",
    ("t_connector", "attr_isbold", "column"): "not in XMI",
    ("t_connector", "attr_ptendx", "column"): "not in XMI",
    ("t_connector", "attr_ptendy", "column"): "not in XMI",
    ("t_connector", "attr_ptstartx", "column"): "not in XMI",
    ("t_connector", "attr_ptstarty", "column"): "not in XMI",
    # .qea 0; a sequence message's source type element has no aggregation (model only)
    ("t_connector", "attr_sourceisaggregate", "column"): "not in XMI",
    # the "diagram properties" row of each diagram: its Description is the diagram's persistentstyle,
    # but its XrefID is nowhere in the file, and EA's import makes a new row with a new id
    # (baseline-diff: 8 × "- t_xref CustomProperties (diagram properties)" with a "+" of another id).
    # baseline-diff covers only the core export: the model fixture's 3 extra rows (242F743C, 66ABE665,
    # CEA2F632) rest on a grep (their XrefIDs occur nowhere in nafv4-model.xmi) and the analogy with core.
    ("t_xref", None, "missing_row"): "EA baseline loss",
    # t_object / t_package: the XMI carries the rest (stage 2 task 2). Each key below covers only the
    # rows test_object_and_package_column_gaps_as_measured pins.
    # Packages, Notes and Parts: EA's properties element has no isAbstract/isRoot/isLeaf/isActive
    # (InteractionFragment has no isActive); the .qea holds '0'/0.
    ("t_object", "attr_abstract", "column"): "not in XMI",
    ("t_object", "attr_isactive", "column"): "not in XMI",
    ("t_object", "attr_isleaf", "column"): "not in XMI",
    ("t_object", "attr_isroot", "column"): "not in XMI",
    # 0 in every .qea row; EA writes no classifier, effort or diagram id for an element
    ("t_object", "attr_classifier", "column"): "not in XMI",
    ("t_object", "attr_diagram_id", "column"): "not in XMI",
    ("t_object", "attr_effort", "column"): "not in XMI",
    # a Class's PDATA4 '0'; EA writes it nowhere
    ("t_object", "attr_pdata4", "column"): "not in XMI",
    # .qea NULL; EA's exporter writes styleex="ConstructID=0;" for the InteractionFragment (model only)
    ("t_object", "attr_styleex", "column"): "EA export default",
    # .qea NULL; EA's exporter always writes model/@tpos (0) (S2-R4). EA's own import of it stores 0
    # too (baseline-diff: tpos None -> 0)
    ("t_object", "attr_tpos", "column"): "EA export default",
    # the root Model's .qea PackageFlags is NULL; EA's exporter writes packageFlags="isModel=1;" (model only)
    ("t_package", "attr_packageflags", "column"): "EA export default",
    # tagged values: the XMI carries every t_objectproperties and t_connectortag row (stage 2 task 5).
    # The one t_taggedvalue row is core's LastImportFileDate (BaseClass PACKAGE), EA's own import
    # bookkeeping: neither its PropertyID 1070057B-… nor "LastImportFileDate" occurs in either fixture,
    # and EA's import rewrites it (baseline-diff: t_taggedvalue notes None -> '11/12/2026 16:27:20').
    ("t_taggedvalue", None, "missing_row"): "not in XMI",
    # diagrams
    # EA16 probe pair (nafv4-probe-core.xmi): what its export does not carry, or carries otherwise
    # package probe's .qea LastLoadDate and LastSaveDate are '1899-12-30 00:00:00' (zero date of a
    # package made through the API); its times element has only created and modified. Both are read
    # where EA writes them, which it does for a real date only: times/@lastloaddate in core's export,
    # and @lastsavedate too in its re-export after an import (nafv4-core-reimported.xmi).
    ("t_package", "attr_lastloaddate", "column"): "not in XMI",
    ("t_package", "attr_lastsavedate", "column"): "not in XMI",
    # the probe's association owns (made through the API) has DestRoleType 'int'; its export has no
    # 'int' anywhere in the connector (source/target role, type, constraints, modifiers, style,
    # documentation) nor in the UML ownedEnd, whose type is the end's class
    ("t_connector", "attr_destroletype", "column"): "not in XMI",
    # owns' .qea IsSpec/IsSignal/IsStimulus are 0 (NULL in every other connector); EA writes none of
    # them for a connector: isSpecification occurs only in element properties
    ("t_connector", "attr_issignal", "column"): "not in XMI",
    ("t_connector", "attr_isspec", "column"): "not in XMI",
    ("t_connector", "attr_isstimulus", "column"): "not in XMI",
    # owns' .qea SourceStyle/DestStyle are 'Navigable=Unspecified;' (no Owned); EA's exporter writes
    # 'Navigable=Unspecified;Owned=0;'. The export's other 76 ends (64 whose .qea style holds Owned=0,
    # 12 with neither Owned nor Navigable) are written as stored, so no rule for dropping it can be
    # inferred from the files; it is read as written. No EA import of the probe shows what EA stores.
    ("t_connector", "attr_deststyle", "column"): "EA export default",
    ("t_connector", "attr_sourcestyle", "column"): "EA export default",
    # the probe's operation compute's .qea IsRoot/IsLeaf are 0; EA writes neither for an operation: in
    # the export isRoot/isLeaf occur only in element properties and connector modifiers, and the UML
    # ownedOperation has only name, visibility and concurrency
    ("t_operation", "attr_isleaf", "column"): "not in XMI",
    ("t_operation", "attr_isroot", "column"): "not in XMI",
    # compute's parameters x and label have the .qea Default '<none>' (set by EA's API); the extension's
    # parameter properties have no default and the UML ownedParameter no defaultValue. '&lt;none&gt;'
    # occurs in the export only as a t_xref $SUP and as an element's code/@gentype
    ("t_operationparams", "attr_default", "column"): "not in XMI",
    # diagrams (eacore.xmi.diagrams). Each key below covers only the rows DIAGRAM_GAPS pins.
    # PDATA's ShowRec, ShowRes and FormName occur nowhere in the file (its other keys are style1's under other
    # names); PDATA is not read. A diagram made through EA's API has PDATA NULL, which matches.
    ("t_diagram", "attr_pdata", "column"): "not in XMI",
    # swimlanes/@value is the .qea Swimlanes plus SwimlaneFont=…; and, for a diagram made through EA's API,
    # the whole default where the .qea holds NULL; read as written
    ("t_diagram", "attr_swimlanes", "column"): "EA export default",
    # Sequence values beyond their order: EA writes seqno renumbered 1..n (D2, R2)
    ("t_diagramobjects", "attr_sequence", "column"): "not in XMI",
    # an object made through EA's API has ObjectStyle NULL, keyed (diagram, element); EA's export invents a
    # new DUID for it on every export (D2, R2), so it is keyed by that DUID: one missing and one extra row
    # each (probe5 only; test_api_made_objects_match_by_element pins their other columns)
    ("t_diagramobjects", None, "extra_row"): "EA export default",
    ("t_diagramobjects", None, "missing_row"): "EA export default",
    # measurement's link of a connector whose source is not shown on it: EA leaves it out (probe 4 F4)
    ("t_diagramlinks", None, "missing_row"): "not in XMI",
    # EA writes a link the .qea has no row for: each sequence message on its diagram (model; the .qea ties
    # a message to its diagram by DiagramID), and probe5's Generalization Mid->Alpha between two objects
    # of canvas (made through EA's API)
    ("t_diagramlinks", None, "extra_row"): "EA export default",
    # a link made through EA's API has Geometry NULL, written SX=0;SY=0;EX=0;EY=0; (D3, probe5 only)
    ("t_diagramlinks", "attr_geometry", "column"): "EA export default",
}


@pytest.fixture(scope="module")
def qeas() -> dict[str, RecordSet]:
    loaded = {name: load_file(DATA / name) for name in set(QEA_OF.values())}
    return {fixture: loaded[name] for fixture, name in QEA_OF.items()}


@pytest.fixture(scope="module")
def qea(qeas) -> RecordSet:
    return qeas["nafv4-core.xmi"]


@pytest.fixture(scope="module")
def gaps(qeas) -> dict[str, list[Gap]]:
    return {name: compare_to_qea(XmiBackend.for_file(DATA / name).load(), qeas[name]) for name in FIXTURES}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_record_parity(gaps, fixture):
    assert apply_known_gaps(gaps[fixture], KNOWN_GAPS) == []


def test_known_gaps_are_not_stale(gaps):
    seen = {(g.table, g.column, g.kind) for found in gaps.values() for g in found}
    assert sorted(set(KNOWN_GAPS) - seen, key=str) == []


def test_known_gaps_have_reasons():
    assert all(isinstance(reason, str) and reason for reason in KNOWN_GAPS.values())


#: Row gaps of each export (column gaps are pinned per table below).
_NAFV4_ROWS = {
    ("t_diagramlinks", "missing_row"): 1,
    ("t_taggedvalue", "missing_row"): 1,
    ("t_xref", "missing_row"): 8,
}
ROW_GAPS = {
    "nafv4-core.xmi": _NAFV4_ROWS,
    # the three sequence messages' links
    "nafv4-model.xmi": {**_NAFV4_ROWS, ("t_diagramlinks", "extra_row"): 3, ("t_xref", "missing_row"): 11},
    # nafv4's; its operation, parameters, constraint and requirement are read
    "nafv4-probe-core.xmi": _NAFV4_ROWS,
    # the 9 objects made through EA's API, and canvas's Generalization link
    "nafv4-probe5-before.xmi": {
        **_NAFV4_ROWS,
        ("t_diagramlinks", "extra_row"): 1,
        ("t_diagramobjects", "extra_row"): 9,
        ("t_diagramobjects", "missing_row"): 9,
    },
}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_row_gaps_as_measured(gaps, fixture):
    assert {(g.table, g.kind): g.count for g in gaps[fixture] if g.column is None} == ROW_GAPS[fixture]


#: Rows behind each diagram column gap, by fixture: PDATA and Swimlanes of every diagram EA saved (probe5's 5
#: diagrams made through the API differ in Swimlanes only), measurement's two objects whose Sequence EA
#: renumbered, and probe5's two links made through the API.
_NAFV4_DIAGRAM_COLUMNS = {
    ("t_diagram", "attr_pdata"): 8,
    ("t_diagram", "attr_swimlanes"): 8,
    ("t_diagramobjects", "attr_sequence"): 2,
}
DIAGRAM_COLUMN_GAPS = {
    "nafv4-core.xmi": _NAFV4_DIAGRAM_COLUMNS,
    "nafv4-model.xmi": {**_NAFV4_DIAGRAM_COLUMNS, ("t_diagram", "attr_pdata"): 11, ("t_diagram", "attr_swimlanes"): 11},
    "nafv4-probe-core.xmi": _NAFV4_DIAGRAM_COLUMNS,
    "nafv4-probe5-before.xmi": {
        **_NAFV4_DIAGRAM_COLUMNS,
        ("t_diagram", "attr_swimlanes"): 13,
        ("t_diagramlinks", "attr_geometry"): 2,
    },
}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_diagram_column_gaps_as_measured(gaps, fixture):
    tables = ("t_diagram", "t_diagramobjects", "t_diagramlinks")
    found = {(g.table, g.column): g.count for g in gaps[fixture] if g.kind == "column" and g.table in tables}
    assert found == DIAGRAM_COLUMN_GAPS[fixture]


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_every_diagram_is_read(qeas, xmi_records, fixture):
    scoped = _scope(xmi_records[fixture], qeas[fixture])
    assert xmi_records[fixture].keys("t_diagram") == scoped["t_diagram"].keys()


def test_api_made_objects_match_by_element(qeas, xmi_records):
    """probe5's objects made through EA's API (ObjectStyle NULL in the .qea) hold the .qea values but for the
    DUID EA invented and Sequence (999999 in the .qea, seqno in the file)."""
    fixture = "nafv4-probe5-before.xmi"
    xmi, qea = xmi_records[fixture], qeas[fixture]
    scoped = _scope(xmi, qea)["t_diagramobjects"]
    missing = [scoped[key].values for key in scoped.keys() - xmi.keys("t_diagramobjects")]
    extra = [xmi.get("t_diagramobjects", key).values for key in xmi.keys("t_diagramobjects") - scoped.keys()]
    assert len(missing) == len(extra) == 9
    assert all(values.get("attr_objectstyle") is None for values in missing)

    def by_element(rows):
        drop = ("attr_objectstyle", "attr_sequence")
        return sorted(
            (str(v["attr_diagram_id"]), str(v["attr_object_id"]), sorted((c, x) for c, x in v.items() if c not in drop))
            for v in rows
        )

    assert by_element(extra) == by_element(missing)


#: The t_xref rows each fixture lacks, by (Name, Type): only each diagram's "diagram properties" row
#: (see KNOWN_GAPS). KNOWN_GAPS allows missing t_xref rows per table, so without this pin a missing
#: Stereotypes or CustomProperties row of an element, attribute or connector would pass unseen.
MISSING_XREFS = {
    "nafv4-core.xmi": {("CustomProperties", "diagram properties"): 8},
    "nafv4-model.xmi": {("CustomProperties", "diagram properties"): 11},
    "nafv4-probe-core.xmi": {("CustomProperties", "diagram properties"): 8},
    "nafv4-probe5-before.xmi": {("CustomProperties", "diagram properties"): 8},
}


def _missing_xrefs(xmi: RecordSet, qea: RecordSet) -> Counter:
    """(Name, Type) of the scoped ``.qea`` t_xref rows that ``xmi`` lacks."""
    scoped = _scope(xmi, qea).get("t_xref", {})
    return Counter(
        (scoped[key].values.get("attr_name"), scoped[key].values.get("attr_type"))
        for key in scoped.keys() - xmi.keys("t_xref")
    )


@pytest.fixture(scope="module")
def xmi_records() -> dict[str, RecordSet]:
    return {name: XmiBackend.for_file(DATA / name).load() for name in FIXTURES}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_missing_xrefs_are_diagram_properties_only(qeas, xmi_records, fixture):
    assert _missing_xrefs(xmi_records[fixture], qeas[fixture]) == MISSING_XREFS[fixture]


def test_missing_xref_pin_sees_a_lost_stereotypes_row(qea, xmi_records):
    """The pin above fails if a Stereotypes row went missing, though the per-table key would hide it."""
    records = xmi_records["nafv4-core.xmi"].copy()
    lost = next(r for r in records.records("t_xref") if r.values.get("attr_name") == "Stereotypes")
    records.remove("t_xref", lost.key)
    missing = _missing_xrefs(records, qea)
    assert missing != MISSING_XREFS["nafv4-core.xmi"]
    assert missing[("Stereotypes", lost.values["attr_type"])] == 1
    assert ("t_xref", None, "missing_row") in KNOWN_GAPS  # what the per-table key alone would let through


NATIONALITY = "{D8D46E4E-1FE4-46fe-83E9-5A02A6B395D8}"


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_tagged_values_match_qea(qeas, fixture):
    """Every tag of class Nationality, exactly: name, value and notes (``#NOTES#…`` is the Notes column)."""

    def tags(rs):
        return sorted(
            (r.key, r.values.get("attr_property"), r.values.get("attr_value"), r.values.get("attr_notes"))
            for r in rs.records("t_objectproperties")
            if r.values.get("attr_object_id") == Ref("t_object", NATIONALITY)
        )

    expected = tags(qeas[fixture])
    assert sorted((name, value, notes) for _, name, value, notes in expected) == [
        ("URI", None, None),
        ("isEncapsulated", None, "Values: true,false\r\n"),
        ("max_items", "3", None),
        ("min_items", "3", None),
    ]
    assert tags(XmiBackend.for_file(DATA / fixture).load()) == expected


#: Rows behind each t_object / t_package column gap, by fixture: KNOWN_GAPS is per column, so this
#: catches a regression in the rows whose value the XMI does carry.
OBJECT_COLUMN_GAPS = {
    "nafv4-core.xmi": {
        ("t_object", "attr_abstract"): 15,
        ("t_object", "attr_classifier"): 39,
        ("t_object", "attr_diagram_id"): 39,
        ("t_object", "attr_effort"): 39,
        ("t_object", "attr_isactive"): 15,
        ("t_object", "attr_isleaf"): 15,
        ("t_object", "attr_isroot"): 15,
        ("t_object", "attr_pdata4"): 24,
        ("t_object", "attr_tpos"): 39,
    },
    "nafv4-model.xmi": {
        ("t_object", "attr_abstract"): 23,
        ("t_object", "attr_classifier"): 50,
        ("t_object", "attr_diagram_id"): 50,
        ("t_object", "attr_effort"): 50,
        ("t_object", "attr_isactive"): 24,
        ("t_object", "attr_isleaf"): 23,
        ("t_object", "attr_isroot"): 23,
        ("t_object", "attr_pdata4"): 26,
        ("t_object", "attr_styleex"): 1,
        ("t_object", "attr_tpos"): 50,
        ("t_package", "attr_packageflags"): 1,
    },
    # the probe adds package probe's zero load/save dates; its root Model row is not in the export,
    # so there is no packageflags gap
    "nafv4-probe-core.xmi": {
        ("t_object", "attr_abstract"): 17,
        ("t_object", "attr_classifier"): 44,
        ("t_object", "attr_diagram_id"): 44,
        ("t_object", "attr_effort"): 44,
        ("t_object", "attr_isactive"): 17,
        ("t_object", "attr_isleaf"): 17,
        ("t_object", "attr_isroot"): 17,
        ("t_object", "attr_pdata4"): 27,
        ("t_object", "attr_tpos"): 41,
        ("t_package", "attr_lastloaddate"): 1,
        ("t_package", "attr_lastsavedate"): 1,
    },
    # probe5 adds classes, a Note and packages dpkg and ddoomed made through EA's API (zero load/save dates, as
    # probe)
    "nafv4-probe5-before.xmi": {
        ("t_object", "attr_abstract"): 19,
        ("t_object", "attr_classifier"): 50,
        ("t_object", "attr_diagram_id"): 50,
        ("t_object", "attr_effort"): 50,
        ("t_object", "attr_isactive"): 19,
        ("t_object", "attr_isleaf"): 19,
        ("t_object", "attr_isroot"): 19,
        ("t_object", "attr_pdata4"): 31,
        ("t_object", "attr_tpos"): 47,
        ("t_package", "attr_lastloaddate"): 3,
        ("t_package", "attr_lastsavedate"): 3,
    },
}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_object_and_package_column_gaps_as_measured(gaps, fixture):
    found = {
        (g.table, g.column): g.count
        for g in gaps[fixture]
        if g.kind == "column" and g.table in ("t_object", "t_package")
    }
    assert found == OBJECT_COLUMN_GAPS[fixture]


#: Rows behind each t_attribute column gap; core and model export the same attributes. The probe's
#: three new attributes have no gap (its const one is changeability="frozen", Const 1).
_NAFV4_ATTRIBUTE_GAPS = {("t_attribute", "attr_classifier"): 2, ("t_attribute", "attr_const"): 37}
ATTRIBUTE_COLUMN_GAPS = {
    "nafv4-core.xmi": _NAFV4_ATTRIBUTE_GAPS,
    "nafv4-model.xmi": _NAFV4_ATTRIBUTE_GAPS,
    "nafv4-probe-core.xmi": _NAFV4_ATTRIBUTE_GAPS,
    "nafv4-probe5-before.xmi": _NAFV4_ATTRIBUTE_GAPS,
}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_attribute_column_gaps_as_measured(gaps, fixture):
    found = {
        (g.table, g.column): g.count
        for g in gaps[fixture]
        if g.kind == "column" and g.table in ("t_attribute", "t_attributetag")
    }
    assert found == ATTRIBUTE_COLUMN_GAPS[fixture]


#: Rows behind each t_connector column gap, by fixture (see OBJECT_COLUMN_GAPS).
_CONNECTOR_NOT_READ = (
    "attr_end_edge",
    "attr_start_edge",
    "attr_isbold",
    "attr_target2",
    "attr_pdata5",
)
CONNECTOR_COLUMN_GAPS = {
    "nafv4-core.xmi": {
        **{("t_connector", c): 38 for c in _CONNECTOR_NOT_READ},
        **{("t_connector", c): 38 for c in ("attr_ptendx", "attr_ptendy", "attr_ptstartx", "attr_ptstarty")},
        ("t_connector", "attr_diagramid"): 38,
        ("t_connector", "attr_isleaf"): 2,
        ("t_connector", "attr_isroot"): 2,
        ("t_connector", "attr_top_end_label"): 26,
    },
    "nafv4-model.xmi": {
        **{("t_connector", c): 43 for c in _CONNECTOR_NOT_READ},
        # the three sequence messages' diagram and points are read
        **{("t_connector", c): 40 for c in ("attr_ptendx", "attr_ptendy", "attr_ptstartx", "attr_ptstarty")},
        ("t_connector", "attr_diagramid"): 40,
        ("t_connector", "attr_isleaf"): 5,
        ("t_connector", "attr_isroot"): 5,
        ("t_connector", "attr_sourceisaggregate"): 3,
        ("t_connector", "attr_top_end_label"): 26,
    },
    "nafv4-probe-core.xmi": {
        **{("t_connector", c): 39 for c in _CONNECTOR_NOT_READ},
        **{("t_connector", c): 39 for c in ("attr_ptendx", "attr_ptendy", "attr_ptstartx", "attr_ptstarty")},
        ("t_connector", "attr_diagramid"): 39,
        # attr_pdata5 is 38: the probe's one extra connector has no pdata5 in the .qea
        ("t_connector", "attr_pdata5"): 38,
        ("t_connector", "attr_isleaf"): 2,
        ("t_connector", "attr_isroot"): 2,
        ("t_connector", "attr_top_end_label"): 27,
        # the probe's association owns: what EA does not write for it, or writes otherwise (see KNOWN_GAPS)
        **{
            ("t_connector", c): 1
            for c in (
                "attr_destroletype",
                "attr_deststyle",
                "attr_issignal",
                "attr_isspec",
                "attr_isstimulus",
                "attr_sourcestyle",
            )
        },
    },
    # probe5 adds dep, toTarget and a Generalization made through EA's API: what the API leaves 0 (IsSignal...,
    # and IsRoot/IsLeaf of the two that have no modifiers element) and the style EA writes Owned=0 into, as for owns
    "nafv4-probe5-before.xmi": {
        **{("t_connector", c): 42 for c in _CONNECTOR_NOT_READ},
        **{("t_connector", c): 42 for c in ("attr_ptendx", "attr_ptendy", "attr_ptstartx", "attr_ptstarty")},
        ("t_connector", "attr_diagramid"): 42,
        ("t_connector", "attr_pdata5"): 38,
        ("t_connector", "attr_isleaf"): 4,
        ("t_connector", "attr_isroot"): 4,
        ("t_connector", "attr_top_end_label"): 27,
        ("t_connector", "attr_destroletype"): 1,
        **{("t_connector", c): 4 for c in ("attr_issignal", "attr_isspec", "attr_isstimulus")},
        ("t_connector", "attr_deststyle"): 3,
        ("t_connector", "attr_sourcestyle"): 3,
    },
}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_connector_column_gaps_as_measured(gaps, fixture):
    found = {(g.table, g.column): g.count for g in gaps[fixture] if g.kind == "column" and g.table == "t_connector"}
    assert found == CONNECTOR_COLUMN_GAPS[fixture]


#: Rows behind each column gap of the operation, constraint and requirement tables: the probe's only
#: (nafv4 has none of these rows); see KNOWN_GAPS.
OPERATION_COLUMN_GAPS = {
    "nafv4-core.xmi": {},
    "nafv4-model.xmi": {},
    "nafv4-probe-core.xmi": {
        ("t_operation", "attr_isleaf"): 1,
        ("t_operation", "attr_isroot"): 1,
        ("t_operationparams", "attr_default"): 2,
    },
    "nafv4-probe5-before.xmi": {
        ("t_operation", "attr_isleaf"): 1,
        ("t_operation", "attr_isroot"): 1,
        ("t_operationparams", "attr_default"): 2,
    },
}


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_operation_constraint_requirement_column_gaps_as_measured(gaps, fixture):
    tables = ("t_operation", "t_operationparams", "t_objectconstraint", "t_objectrequires")
    found = {(g.table, g.column): g.count for g in gaps[fixture] if g.kind == "column" and g.table in tables}
    assert found == OPERATION_COLUMN_GAPS[fixture]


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
    assert apply_known_gaps(found, {("t_diagram", None, "missing_row"): "a reason"}) == found[:1]
