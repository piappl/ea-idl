"""eaidl sees the same notes in an XMI export as in the .qea it was exported from."""

from pathlib import Path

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
    materialised = materialise(records, DATA / "empty.qea", tmp_path / "core.qea")
    expected = _notes(DATA / "nafv4.qea")
    assert expected
    assert _notes(materialised) == expected
