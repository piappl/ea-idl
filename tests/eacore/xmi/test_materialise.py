import copy
from pathlib import Path

import pytest

from eacore.backends.sql import load_file
from eacore.records import Record, RecordSet, Ref, TextRefs
from eacore.xmi.document import open_xmi
from eacore.xmi.materialise import DanglingReferenceError, detach, materialise
from eacore.xmi.reader import read_records

DATA = Path(__file__).parents[2] / "data"
FIXTURE = DATA / "nafv4-core.xmi"
CORE = "{753A4DFC-7876-4b00-BB5A-6274AD3817C3}"
#: Abstraction «Implements» connectors from core into L7, which the export leaves out
OUTBOUND = {"{3E51008F-7711-4058-9F41-407FB91C7EE3}", "{F610F724-B54B-493b-B763-ED4BD6079B71}"}
MISSING = "{00000000-0000-0000-0000-000000000001}"


def _read():
    return read_records(open_xmi(FIXTURE))[0]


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
    records = _read()
    with pytest.warns(UserWarning, match="dropped 2 connector"):
        path = materialise(records, DATA / "empty.qea", tmp_path / "core.qea")
    loaded = load_file(path)
    with pytest.warns(UserWarning):
        expected = detach(records)
    assert _project(loaded, records).same_records(expected)


def test_detach_zeroes_root_package_links_only():
    records = _read()
    with pytest.warns(UserWarning):
        detached = detach(records)
    changed = {
        (r.table, r.key, c)
        for t in detached.tables()
        for r in detached.records(t)
        for c, v in r.values.items()
        if records.get(t, r.key).values[c] != v
    }
    # core's parent package (Model) is not in the export: core becomes a root
    assert changed == {("t_package", CORE, "attr_parent_id"), ("t_object", CORE, "attr_package_id")}
    assert detached.get("t_package", CORE).values["attr_parent_id"] == 0
    assert detached.get("t_object", CORE).values["attr_package_id"] == 0


def test_detach_drops_connectors_leaving_the_export_and_their_xrefs():
    records = _read()
    xrefs = {r.key for r in records.records("t_xref") if r.values["attr_client"] in OUTBOUND}
    assert xrefs
    # both connector tags of core belong to these connectors
    tags = {r.key for r in records.records("t_connectortag") if r.values["attr_elementid"].key in OUTBOUND}
    assert len(tags) == 2
    with pytest.warns(UserWarning) as caught:
        detached = detach(records)
    assert len(caught) == 1
    message = str(caught[0].message)
    assert all(guid in message for guid in OUTBOUND)
    assert detached.keys("t_connector") == records.keys("t_connector") - OUTBOUND
    assert detached.keys("t_xref") == records.keys("t_xref") - xrefs
    assert detached.keys("t_connectortag") == records.keys("t_connectortag") - tags == set()
    assert all(tag in message for tag in tags)
    # only connectors, their xrefs and their tags go
    for table in detached.tables():
        if table not in ("t_connector", "t_xref", "t_connectortag"):
            assert detached.keys(table) == records.keys(table), table


def test_detach_does_not_change_its_input():
    records = _read()
    before = copy.deepcopy({t: {r.key: dict(r.values) for r in records.records(t)} for t in records.tables()})
    with pytest.warns(UserWarning):
        detach(records)
    assert {t: {r.key: dict(r.values) for r in records.records(t)} for t in records.tables()} == before
    assert isinstance(records.get("t_package", CORE).values["attr_parent_id"], Ref)
    assert records.keys("t_connector") >= OUTBOUND


def test_dangling_generalization_is_dropped(tmp_path):
    records = _read().copy()
    connector = next(r for r in records.records("t_connector") if r.values["attr_connector_type"] == "Generalization")
    records.remove("t_connector", connector.key)
    records.add(
        Record("t_connector", connector.key, {**connector.values, "attr_end_object_id": Ref("t_object", MISSING)})
    )
    with pytest.warns(UserWarning, match=connector.key.strip("{}").split("-")[0]):
        path = materialise(records, DATA / "empty.qea", tmp_path / "core.qea")
    assert connector.key not in load_file(path).keys("t_connector")


@pytest.mark.parametrize("table, column", [("t_attribute", "attr_object_id"), ("t_object", "attr_parentid")])
def test_other_dangling_reference_raises(table, column):
    records = _read().copy()
    record = next(r for r in records.records(table) if r.key != CORE)
    records.remove(table, record.key)
    records.add(Record(table, record.key, {**record.values, column: Ref("t_object", MISSING)}))
    with pytest.raises(DanglingReferenceError) as error:
        detach(records)
    for part in (table, record.key, column, MISSING):
        assert part in str(error.value)


def test_materialise_keeps_source_row_order(tmp_path):
    """eaidl reads rows in row-id order (e.g. a package's unlinked notes), so inserts follow ``ea_localid``."""
    records = _read()
    with pytest.warns(UserWarning):
        loaded = load_file(materialise(records, DATA / "empty.qea", tmp_path / "core.qea"))
    qea = load_file(DATA / "nafv4.qea")
    for table in ("t_package", "t_object", "t_attribute", "t_connector"):
        ordered = [r.key for r in records.records(table) if r.rid is not None and r.key not in OUTBOUND]
        assert ordered, table

        def order(rs, keys=frozenset(ordered)):
            return sorted(keys, key=lambda k: rs.get(table, k).rid)

        assert order(loaded) == order(qea), table


def test_dangling_attribute_classifier_is_zeroed(tmp_path):
    """An attribute typed by an element outside the export: Classifier becomes '0', EA's text for
    "no classifier", and the warning that lists dropped connectors names it."""
    records = _read().copy()
    record = next(r for r in records.records("t_attribute") if isinstance(r.values.get("attr_classifier"), Ref))
    records.remove("t_attribute", record.key)
    records.add(Record("t_attribute", record.key, {**record.values, "attr_classifier": Ref("t_object", MISSING)}))
    with pytest.warns(UserWarning) as caught:
        detached = detach(records)
    assert len(caught) == 1
    message = str(caught[0].message)
    assert "dropped 2 connector" in message
    assert record.key in message and "attr_classifier" in message
    assert detached.get("t_attribute", record.key).values["attr_classifier"] == "0"
    with pytest.warns(UserWarning):
        path = materialise(records, DATA / "empty.qea", tmp_path / "core.qea")
    assert load_file(path).get("t_attribute", record.key).values["attr_classifier"] == "0"


def test_tag_of_outside_element_is_handled(tmp_path):
    """A tagged value whose owner is not in the export (R5): dropped with a warning, never a crash."""
    records = _read().copy()
    orphans = {
        "t_objectproperties": Record(
            "t_objectproperties",
            "{00000000-0000-0000-0000-0000000000A1}",
            {
                "attr_ea_guid": "{00000000-0000-0000-0000-0000000000A1}",
                "attr_object_id": Ref("t_object", MISSING),
                "attr_property": "kind",
            },
        ),
        "t_attributetag": Record(
            "t_attributetag",
            "{00000000-0000-0000-0000-0000000000A2}",
            {
                "attr_ea_guid": "{00000000-0000-0000-0000-0000000000A2}",
                "attr_elementid": Ref("t_attribute", MISSING),
                "attr_property": "kind",
            },
        ),
    }
    for record in orphans.values():
        records.add(record)
    kept = records.keys("t_objectproperties") - {orphans["t_objectproperties"].key}
    assert len(kept) == 69
    with pytest.warns(UserWarning) as caught:
        detached = detach(records)
    assert len(caught) == 1
    message = str(caught[0].message)
    assert "dropped 2 connector" in message
    for table, record in orphans.items():
        assert table in message and record.key in message
        assert record.key not in detached.keys(table)
    assert detached.keys("t_objectproperties") == kept
    with pytest.warns(UserWarning):
        loaded = load_file(materialise(records, DATA / "empty.qea", tmp_path / "core.qea"))
    assert loaded.keys("t_objectproperties") == kept
    assert loaded.keys("t_attributetag") == loaded.keys("t_connectortag") == set()


MODEL = DATA / "nafv4-model.xmi"
#: the sequence message in p6 that Note {FE0B8C60-…} links to (relatedlinks="idref1=EAID_DFC8864D_…;")
LINKED_MESSAGE = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"


def _linked_note_key(records: RecordSet) -> str:
    """The model fixture's Note whose PDATA4 links to ``LINKED_MESSAGE``."""
    (key,) = [
        r.key
        for r in records.records("t_object")
        if isinstance(r.values.get("attr_pdata4"), TextRefs)
        and Ref("t_connector", LINKED_MESSAGE) in r.values["attr_pdata4"].refs
    ]
    return key


def test_note_link_to_connector_outside_the_export_is_handled(tmp_path):
    """A Note's PDATA4 links (TextRefs) to a connector the export left out (R5): the link goes, the
    column becomes NULL as on a .qea Note with no links, one warning names it, never a crash."""
    records = read_records(open_xmi(MODEL))[0].copy()
    note = _linked_note_key(records)
    records.remove("t_connector", LINKED_MESSAGE)
    with pytest.warns(UserWarning) as caught:
        detached = detach(records)
    assert len(caught) == 1
    message = str(caught[0].message)
    assert note in message and "attr_pdata4" in message and LINKED_MESSAGE in message
    assert detached.get("t_object", note).values.get("attr_pdata4") is None
    with pytest.warns(UserWarning):
        loaded = load_file(materialise(records, DATA / "empty.qea", tmp_path / "model.qea"))
    assert loaded.get("t_object", note).values["attr_pdata4"] is None


def test_note_link_to_dropped_connector_is_handled(tmp_path):
    """The linked connector is in the export but dropped (an end outside it): the link goes too."""
    records = read_records(open_xmi(MODEL))[0].copy()
    note = _linked_note_key(records)
    connector = records.get("t_connector", LINKED_MESSAGE)
    records.remove("t_connector", LINKED_MESSAGE)
    records.add(
        Record("t_connector", LINKED_MESSAGE, {**connector.values, "attr_end_object_id": Ref("t_object", MISSING)})
    )
    with pytest.warns(UserWarning) as caught:
        detached = detach(records)
    assert len(caught) == 1
    assert note in str(caught[0].message) and "attr_pdata4" in str(caught[0].message)
    assert detached.get("t_object", note).values.get("attr_pdata4") is None
    with pytest.warns(UserWarning):
        loaded = load_file(materialise(records, DATA / "empty.qea", tmp_path / "model.qea"))
    assert loaded.get("t_object", note).values["attr_pdata4"] is None


def test_note_keeps_links_inside_the_export():
    """Only the links that leave the export go; the template and refs stay consistent."""
    records = read_records(open_xmi(MODEL))[0].copy()
    note = _linked_note_key(records)
    record = records.get("t_object", note)
    records.remove("t_object", note)
    value = TextRefs("idref1={0};idref2={1};", (Ref("t_connector", MISSING), Ref("t_connector", LINKED_MESSAGE)))
    records.add(Record("t_object", note, {**record.values, "attr_pdata4": value}, record.rid))
    with pytest.warns(UserWarning) as caught:
        detached = detach(records)
    assert len(caught) == 1 and MISSING in str(caught[0].message)
    kept = detached.get("t_object", note).values["attr_pdata4"]
    assert kept == TextRefs("idref2={0};", (Ref("t_connector", LINKED_MESSAGE),))
    assert kept.template.format(*(r.key for r in kept.refs)) == f"idref2={LINKED_MESSAGE};"


PROBE = DATA / "nafv4-probe-core.xmi"
COMPUTE = "{9CDDE8AC-8F54-4563-920E-DB709038AB1F}"
PARAM_X = "{6639AC97-0E56-48a4-9645-DC41EC104B6C}"


def test_probe_operations_constraints_requirements_load_back(tmp_path):
    records = read_records(open_xmi(PROBE))[0]
    with pytest.warns(UserWarning):
        path = materialise(records, DATA / "empty.qea", tmp_path / "probe.qea")
    loaded = load_file(path)
    with pytest.warns(UserWarning):
        expected = detach(records)
    tables = ("t_operation", "t_operationparams", "t_objectconstraint", "t_objectrequires")
    for table in tables:
        assert expected.keys(table), table
        assert loaded.keys(table) == expected.keys(table), table
        for key in expected.keys(table):
            values = expected.get(table, key).values
            assert {c: loaded.get(table, key).values[c] for c in values} == values, (table, key)


ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"


def test_class_typed_operation_return_and_parameter_load_back(tmp_path):
    """A return type and a parameter type naming an exported class are Refs that load back as that
    class's Object_ID, read back as the same Ref."""
    data = PROBE.read_bytes()
    zeta_id = b"EAID_" + ZETA[1:-1].replace("-", "_").encode()
    for old in (
        b'name="x" direction="in" isStream="false" isException="false" isOrdered="false" isUnique="true" '
        b'type="EAJava_double"',
        b'direction="return" type="EAJava_int"',
    ):
        assert data.count(old) == 1
        data = data.replace(old, old.rpartition(b'type="')[0] + b'type="' + zeta_id + b'"')
    (tmp_path / "probe.xmi").write_bytes(data)
    records = read_records(open_xmi(tmp_path / "probe.xmi"))[0]
    zeta = Ref("t_object", ZETA)
    assert records.get("t_operation", COMPUTE).values["attr_classifier"] == zeta
    assert records.get("t_operationparams", PARAM_X).values["attr_classifier"] == zeta
    with pytest.warns(UserWarning):
        path = materialise(records, DATA / "empty.qea", tmp_path / "probe.qea")
    loaded = load_file(path)
    assert loaded.get("t_operation", COMPUTE).values["attr_classifier"] == zeta
    assert loaded.get("t_operationparams", PARAM_X).values["attr_classifier"] == zeta


@pytest.mark.parametrize(
    "table, key, none",
    [("t_operationparams", PARAM_X, "0"), ("t_operation", COMPUTE, None)],
    ids=["parameter", "return"],
)
def test_dangling_operation_classifier_is_zeroed(tmp_path, table, key, none):
    """A parameter or return type outside the export: Classifier becomes what the probe's .qea holds
    for a primitive type, '0' for a parameter and NULL for an operation, with a warning naming it."""
    records = read_records(open_xmi(PROBE))[0].copy()
    record = records.get(table, key)
    records.remove(table, key)
    records.add(Record(table, key, {**record.values, "attr_classifier": Ref("t_object", MISSING)}, record.rid))
    with pytest.warns(UserWarning) as caught:
        detached = detach(records)
    message = " ".join(str(w.message) for w in caught)
    assert f"{table} {key}.attr_classifier" in message
    assert detached.get(table, key).values["attr_classifier"] == none
    with pytest.warns(UserWarning):
        path = materialise(records, DATA / "empty.qea", tmp_path / "probe.qea")
    assert load_file(path).get(table, key).values["attr_classifier"] == none


def test_diagram_object_of_an_element_outside_the_export_is_dropped_with_a_warning():
    records = _read().copy()
    shown = next(r for r in records.records("t_diagramobjects"))
    records.remove("t_diagramobjects", shown.key)
    records.add(
        Record("t_diagramobjects", shown.key, {**shown.values, "attr_object_id": Ref("t_object", MISSING)}, shown.rid)
    )
    with pytest.warns(UserWarning, match="dropped 1 diagram object"):
        out = detach(records)
    assert out.get("t_diagramobjects", shown.key) is None
    assert len(out.keys("t_diagramobjects")) == len(records.keys("t_diagramobjects")) - 1


def test_diagram_link_of_a_sequence_message_is_not_materialised():
    """EA's export writes a link for a sequence message; the .qea has no such t_diagramlinks row."""
    records = read_records(open_xmi(DATA / "nafv4-model.xmi"))[0]
    messages = {r.key for r in records.records("t_connector") if r.values["attr_connector_type"] == "Sequence"}
    links = [r for r in records.records("t_diagramlinks") if r.values["attr_connectorid"].key in messages]
    assert messages and links
    out = detach(records)
    assert not [r for r in out.records("t_diagramlinks") if r.values["attr_connectorid"].key in messages]
    assert len(out.keys("t_diagramlinks")) == len(records.keys("t_diagramlinks")) - len(links)
