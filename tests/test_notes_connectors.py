"""Connector notes in export-notes / import-notes, on a .qea and on an EA XMI export."""

import shutil
import sqlite3
import warnings
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from eacore.backends.xmi import XmiBackend
from eacore.diff import diff
from eaidl.cli import cli

DATA = Path(__file__).parent / "data"

# association ``owns`` (Alpha -> Zeta) in nafv4-probe.qea and its XMI export
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"


@pytest.fixture(autouse=True)
def _quiet_dropped_connectors():
    # connectors into packages outside the export are dropped on every XMI read
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*dropped .* connector")
        yield


def _invoke(*args: str):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output + repr(result.exception)
    return result


def _config(tmp_path: Path, database_url: str, name: str = "config.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump({"database_url": database_url, "root_packages": ["core"]}))
    return path


def _qea(tmp_path: Path) -> Path:
    dest = tmp_path / "probe.qea"
    shutil.copyfile(DATA / "nafv4-probe.qea", dest)
    return dest


def _qea_url(path: Path) -> str:
    return f"sqlite+pysqlite:///{path.resolve().as_posix()}"


def _export(tmp_path: Path, database_url: str, out: str) -> dict:
    config = _config(tmp_path, database_url, f"{out}.config.yaml")
    output = tmp_path / out
    _invoke("export-notes", "--config", str(config), "--output", str(output))
    return yaml.safe_load(output.read_text(encoding="utf-8"))


def _connector_notes(data: dict) -> list:
    return [n for n in data["notes"] if n["type"] == "connector_main"]


def _owns(data: dict) -> dict:
    return next(n for n in _connector_notes(data) if n["object_guid"].upper() == OWNS.upper())


def _write(tmp_path: Path, data: dict, name: str = "edited.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _connector_note_in_qea(path: Path, guid: str) -> str:
    with sqlite3.connect(path) as db:
        (note,) = db.execute("SELECT Notes FROM t_connector WHERE ea_guid = ?", (guid,)).fetchone()
    db.close()
    return note


def test_connector_note_exported(tmp_path):
    data = _export(tmp_path, _qea_url(_qea(tmp_path)), "notes.yaml")
    owns = [n for n in _connector_notes(data) if n["object_guid"].upper() == OWNS.upper()]
    # exported once, not once per end
    assert len(owns) == 1
    (note,) = owns
    assert note["content"] == "connector note"
    # under its source class
    assert note["path"].startswith("core/probe/Alpha/")
    assert note["note_guid"] is None


def test_connector_notes_only_between_classes_in_scope(tmp_path):
    data = _export(tmp_path, _qea_url(_qea(tmp_path)), "notes.yaml")
    guids = [n["object_guid"].upper() for n in _connector_notes(data)]
    assert len(guids) == len(set(guids))
    # Abstraction Message -> L7::Message: L7 is outside the root package
    assert "{F610F724-B54B-493B-B763-ED4BD6079B71}" not in guids
    # NoteLinks and Sequence messages between Parts are no connectors of the model
    assert "{AEB2F6DF-3DE2-40CB-9E7C-321328FCE0BC}" not in guids
    assert "{DFC8864D-8C70-4576-9254-D5FE6F86143E}" not in guids
    # a Generalization between classes in scope is loaded
    assert "{C8067762-168D-4CC4-9C5C-9607D3170BD4}" in guids


def test_connector_note_import_qea(tmp_path):
    qea = _qea(tmp_path)
    data = _export(tmp_path, _qea_url(qea), "notes.yaml")
    _owns(data)["content"] = "Alpha **owns** its Zeta"
    edited = _write(tmp_path, data)

    config = _config(tmp_path, _qea_url(qea))
    _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run")

    assert _connector_note_in_qea(qea, OWNS) == "Alpha <b>owns</b> its Zeta"
    assert _owns(_export(tmp_path, _qea_url(qea), "after.yaml"))["content"] == "Alpha **owns** its Zeta"


def test_connector_note_import_docx(tmp_path):
    qea = _qea(tmp_path)
    config = _config(tmp_path, _qea_url(qea))
    docx = tmp_path / "notes.docx"
    _invoke("export-notes", "--config", str(config), "--output", str(docx))

    from eaidl.notes_formats import DocxFormatter

    notes = DocxFormatter.parse(str(docx))
    owns = [n for n in notes if n.note_type.value == "connector_main" and n.object_guid.upper() == OWNS.upper()]
    assert len(owns) == 1
    assert owns[0].content_md == "connector note"


def test_connector_note_import_xmi(tmp_path):
    source = tmp_path / "probe.xmi"
    shutil.copyfile(DATA / "nafv4-probe-core.xmi", source)
    original = source.read_bytes()
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    assert _owns(data)["content"] == "connector note"
    _owns(data)["content"] = "Alpha owns its Zeta"
    edited = _write(tmp_path, data)

    output = tmp_path / "out.xmi"
    config = _config(tmp_path, f"xmi://{source}")
    result = _invoke(
        "import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", "--output", str(output)
    )
    assert "Wrote 1 note change(s)" in result.output
    assert source.read_bytes() == original

    before = XmiBackend.for_file(source).load()
    after = XmiBackend.for_file(output).load()
    changes = diff(before, after)
    assert not changes.inserts and not changes.deletes
    assert [(u.table, u.changes) for u in changes.updates] == [
        ("t_connector", {"attr_notes": ("connector note", "Alpha owns its Zeta")})
    ]
    assert after.get("t_connector", OWNS).values["attr_notes"] == "Alpha owns its Zeta"


# association Options -> OptionValue (role value) in nafv4-probe-core.xmi, with an empty note
OPTION_VALUE = "{1A73C0BF-ACBE-415A-BD6A-E221D4FE2839}"


def test_first_note_on_empty_connector_xmi(tmp_path):
    """EA omits an empty note: the first note inserts ``value`` into the connector's ``<documentation/>``."""
    source = tmp_path / "probe.xmi"
    shutil.copyfile(DATA / "nafv4-probe-core.xmi", source)
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    (entry,) = [n for n in _connector_notes(data) if n["object_guid"].upper() == OPTION_VALUE]
    assert entry["content"] == ""
    entry["content"] = "Options carry one value"
    edited = _write(tmp_path, data)

    output = tmp_path / "out.xmi"
    config = _config(tmp_path, f"xmi://{source}")
    result = _invoke(
        "import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", "--output", str(output)
    )
    assert "Wrote 1 note change(s)" in result.output

    text = output.read_text(encoding="windows-1252")
    connector = text.index('<connector xmi:idref="EAID_1A73C0BF_ACBE_415a_BD6A_E221D4FE2839">')
    end = text.index("</connector>", connector)
    assert '<documentation value="Options carry one value"/>' in text[connector:end]
    original = source.read_text(encoding="windows-1252")
    start = original.index('<connector xmi:idref="EAID_1A73C0BF_ACBE_415a_BD6A_E221D4FE2839">')
    assert "<documentation/>" in original[start : original.index("</connector>", start)]

    before = XmiBackend.for_file(source).load()
    after = XmiBackend.for_file(output).load()
    changes = diff(before, after)
    assert not changes.inserts and not changes.deletes
    key = "{1A73C0BF-ACBE-415a-BD6A-E221D4FE2839}"
    assert [(u.table, u.key, u.changes) for u in changes.updates] == [
        ("t_connector", key, {"attr_notes": (None, "Options carry one value")})
    ]


def test_old_notes_file_without_connectors_imports(tmp_path):
    """A notes file from before connector notes (no connector_main entries) imports as before."""
    qea = _qea(tmp_path)
    data = _export(tmp_path, _qea_url(qea), "notes.yaml")
    data["notes"] = [n for n in data["notes"] if n["type"] != "connector_main"]
    data["metadata"]["note_count"] = len(data["notes"])
    alpha = next(n for n in data["notes"] if n["type"] == "class_main" and n["path"] == "core/probe/Alpha")
    alpha["content"] = "Edited Alpha"
    edited = _write(tmp_path, data)

    config = _config(tmp_path, _qea_url(qea))
    report = tmp_path / "report.json"
    _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", "--report", str(report))

    import json

    results = json.loads(report.read_text())
    assert results["total_notes"] == len(data["notes"])
    assert results["imported"] == 1
    assert results["not_found"] == 0
    assert _connector_note_in_qea(qea, OWNS) == "connector note"
    after = _export(tmp_path, _qea_url(qea), "after.yaml")
    assert next(n for n in after["notes"] if n["path"] == "core/probe/Alpha")["content"] == "Edited Alpha"
