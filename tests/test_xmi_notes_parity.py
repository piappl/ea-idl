"""eaidl sees the same notes in an XMI export as in the .qea it was exported from."""

from pathlib import Path

import pytest

from eacore.records import Record, Ref
from eacore.xmi.document import open_xmi
from eacore.xmi.materialise import materialise
from eacore.xmi.reader import read_records
from eaidl.load import ModelParser
from eaidl.notes_export import NotesCollector
from eaidl.utils import load_config

DATA = Path(__file__).parent / "data"


def _notes(path: Path):
    config = load_config("config/sqlite.yaml")
    config.database_url = f"sqlite+pysqlite:///{path.resolve().as_posix()}"
    config.root_packages = ["core"]
    notes = NotesCollector(config, ModelParser(config).load()).collect_all_notes().notes
    return [(n.note_type, n.object_guid, n.note_guid, n.path, n.checksum) for n in notes]


def test_notes_parity(tmp_path):
    records, _ = read_records(open_xmi(DATA / "nafv4-core.xmi"))
    # the two Abstractions into L7 (outside the export) are dropped
    with pytest.warns(UserWarning, match="dropped 2 connector"):
        materialised = materialise(records, DATA / "empty.qea", tmp_path / "core.qea")
    expected = _notes(DATA / "nafv4.qea")
    assert expected
    assert _notes(materialised) == expected


def test_dangling_generalization_does_not_break_eaidl(tmp_path):
    """A Generalization to a class outside the export is dropped, so ModelParser never looks up its end."""
    records, _ = read_records(open_xmi(DATA / "nafv4-core.xmi"))
    records = records.copy()
    connector = next(r for r in records.records("t_connector") if r.values["attr_connector_type"] == "Generalization")
    records.remove("t_connector", connector.key)
    outside = Ref("t_object", "{00000000-0000-0000-0000-000000000001}")
    records.add(Record("t_connector", connector.key, {**connector.values, "attr_end_object_id": outside}))
    with pytest.warns(UserWarning, match="dropped 3 connector"):
        materialised = materialise(records, DATA / "empty.qea", tmp_path / "core.qea")
    assert _notes(materialised)
