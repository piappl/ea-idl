"""Notes survive export and import as EA stores them, for every note type and both file formats."""

import shutil
import sqlite3
from pathlib import Path

import pytest
import yaml
from docx import Document

from eaidl.load import ModelParser
from eaidl.notes_core import NotesCollector, NotesImporter
from eaidl.notes_formats import DocxFormatter, YamlFormatter
from eaidl.notes_markup import ea_to_markdown
from eaidl.notes_model import ImportStatus
from eaidl.utils import load_config

DATA = Path(__file__).parent / "data"

# A note as EA stores it: CRLF lines, blank lines, quotes, an EA list, inline tags and an entity
RICH = (
    'First paragraph with it\'s "quoted" text.\r\n'
    "\r\n"
    "Second paragraph to edit.\r\n"
    "<ul>\r\n"
    "\t<li>alpha</li>\r\n"
    "\t<li>beta's</li>\r\n"
    "</ul>\r\n"
    "\r\n"
    "Last <b>bold</b> and <u>underlined</u> line &amp; more."
)
EDITED = RICH.replace("Second paragraph to edit.", "Second paragraph, edited.")

# note 69 in nafv4.qea, as EA wrote it
NOTE_69 = (
    "This is formatted note.\r\nWe have bullets:\r\n<ul>\r\n\t<li>one </li>\r\n\t<li>two</li>\r\n</ul>\r\n"
    "Enumeration\r\n<ol>\r\n\t<li>one</li>\r\n\t<li>two</li>\r\n</ol>\r\n\r\n\r\n"
    "Ther is <b>bold, </b><i>italic, </i><u>underline </u><b><i><u>and all of them.</u></i></b>\r\n"
    "<b><i><u>\r\n</u></i></b>"
)

# (note type, table, column, GUID of the row holding the note, GUID the notes file names it by)
TARGETS = {
    "package_main": ("t_object", "Note", "{3522A830-8853-4c52-9908-40871435BB3B}"),
    "class_main": ("t_object", "Note", "{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}"),
    "attribute_main": ("t_attribute", "Notes", "{8C669F9C-503D-4a59-9DED-F0A557601C60}"),
    "class_linked": ("t_object", "Note", "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}"),
    "package_unlinked": ("t_object", "Note", "{5FFA3B49-DD5B-4519-B4F7-AD9BB3670BBE}"),
}


def _set_note(db: Path, note_type: str, value: str) -> None:
    table, column, guid = TARGETS[note_type]
    with sqlite3.connect(db) as con:
        assert con.execute(f"UPDATE {table} SET {column} = ? WHERE ea_guid = ?", (value, guid)).rowcount == 1


def _get_note(db: Path, note_type: str) -> str:
    table, column, guid = TARGETS[note_type]
    with sqlite3.connect(db) as con:
        return con.execute(f"SELECT {column} FROM {table} WHERE ea_guid = ?", (guid,)).fetchone()[0]


def _all_notes(db: Path) -> dict:
    with sqlite3.connect(db) as con:
        objects = con.execute("SELECT ea_guid, Note FROM t_object").fetchall()
        attributes = con.execute("SELECT ea_guid, Notes FROM t_attribute").fetchall()
    return {("o", g): n for g, n in objects} | {("a", g): n for g, n in attributes}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "model.qea"
    shutil.copyfile(DATA / "nafv4.qea", path)
    for note_type in TARGETS:
        _set_note(path, note_type, RICH)
    return path


def _config(db: Path):
    config = load_config("config/sqlite.yaml")
    return config.model_copy(update={"database_url": f"sqlite+pysqlite:///{db.resolve().as_posix()}"})


def _export(db: Path, path: Path) -> None:
    config = _config(db)
    parser = ModelParser(config)
    try:
        notes = NotesCollector(config, parser.load()).collect_all_notes()
    finally:
        parser.close()
    if path.suffix == ".docx":
        DocxFormatter.export(notes, str(path))
    else:
        YamlFormatter.export(notes, str(path))


def _parse(path: Path):
    return DocxFormatter.parse(str(path)) if path.suffix == ".docx" else YamlFormatter.parse(str(path))


def _import(db: Path, path: Path, strict: bool = False):
    config = _config(db)
    parser = ModelParser(config)
    try:
        return NotesImporter(config, parser).validate_and_import(_parse(path), dry_run=False, strict=strict)
    finally:
        parser.close()


def _guid(note_type: str) -> str:
    return TARGETS[note_type][2].upper()


def _edit_yaml(path: Path, note_type: str, old: str, new: str) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    guid_key = "object_guid" if note_type.endswith("_main") else "note_guid"
    matches = [n for n in data["notes"] if n["type"] == note_type and (n[guid_key] or "").upper() == _guid(note_type)]
    assert len(matches) == 1
    assert old in matches[0]["content"]
    matches[0]["content"] = matches[0]["content"].replace(old, new)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _edit_docx(path: Path, note_type: str, old: str, new: str) -> None:
    """Edit the note's text in the document, as a reviewer would in Word."""
    doc = Document(str(path))
    label = "Object GUID" if note_type.endswith("_main") else "Note GUID"
    body = list(doc.element.body)
    for table in doc.tables:
        cells = {row.cells[0].text: row.cells[1].text for row in table.rows if len(row.cells) == 2}
        if cells.get("Type") == note_type and cells.get(label, "").upper() == _guid(note_type):
            start = body.index(table._element)
            break
    else:
        raise AssertionError(f"{note_type} not in document")
    paragraphs = {p._element: p for p in doc.paragraphs}
    for element in body[start + 1 :]:
        paragraph = paragraphs.get(element)
        if paragraph is None:
            continue
        for run in paragraph.runs:
            if old in run.text:
                run.text = run.text.replace(old, new)
                doc.save(str(path))
                return
    raise AssertionError(f"{old!r} not found in {note_type}")


def _edit(path: Path, note_type: str, old: str, new: str) -> None:
    (_edit_docx if path.suffix == ".docx" else _edit_yaml)(path, note_type, old, new)


# --- export ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("note_type", ["package_main", "class_main", "attribute_main"])
def test_main_note_export_is_not_sanitised(db, tmp_path, note_type):
    path = tmp_path / "notes.yaml"
    _export(db, path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    note = next(n for n in data["notes"] if n["type"] == note_type and n["object_guid"].upper() == _guid(note_type))
    assert note["content"] == ea_to_markdown(RICH)


# --- round trip -----------------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", [".yaml", ".docx"])
def test_unedited_import_changes_nothing(db, tmp_path, suffix):
    with sqlite3.connect(db) as con:
        con.execute("UPDATE t_object SET Note = ? WHERE Object_ID = 69", (NOTE_69,))
    path = tmp_path / f"notes{suffix}"
    _export(db, path)
    before = _all_notes(db)
    summary = _import(db, path)
    assert summary.imported == 0
    assert summary.skipped_checksum == 0
    assert _all_notes(db) == before


@pytest.mark.parametrize("suffix", [".yaml", ".docx"])
@pytest.mark.parametrize("note_type", list(TARGETS))
def test_editing_one_paragraph_keeps_the_rest(db, tmp_path, suffix, note_type):
    path = tmp_path / f"notes{suffix}"
    _export(db, path)
    before = _all_notes(db)
    _edit(path, note_type, "Second paragraph to edit.", "Second paragraph, edited.")
    summary = _import(db, path)
    assert summary.imported == 1, [r for r in summary.results if r.status != ImportStatus.CONTENT_UNCHANGED]
    assert _get_note(db, note_type) == EDITED
    after = _all_notes(db)
    changed = {k for k in after if after[k] != before[k]}
    assert len(changed) == 1


# --- unedited notes are not conflicts -------------------------------------------------------------


def test_unedited_note_changed_in_ea_is_unchanged(db, tmp_path):
    path = tmp_path / "notes.yaml"
    _export(db, path)
    _set_note(db, "class_main", "Changed in EA after the export")
    summary = _import(db, path, strict=True)  # must not abort
    result = next(r for r in summary.results if (r.object_guid or "").upper() == _guid("class_main"))
    assert result.status == ImportStatus.CONTENT_UNCHANGED
    assert summary.skipped_checksum == 0
    assert _get_note(db, "class_main") == "Changed in EA after the export"


def test_edited_note_changed_in_ea_is_a_mismatch(db, tmp_path):
    path = tmp_path / "notes.yaml"
    _export(db, path)
    _set_note(db, "class_main", "Changed in EA after the export")
    _edit(path, "class_main", "Second paragraph to edit.", "Second paragraph, edited.")
    summary = _import(db, path)
    result = next(r for r in summary.results if (r.object_guid or "").upper() == _guid("class_main"))
    assert result.status == ImportStatus.CHECKSUM_MISMATCH
    assert _get_note(db, "class_main") == "Changed in EA after the export"
    with pytest.raises(ValueError, match="Strict mode"):
        _import(db, path, strict=True)


def test_edited_note_unchanged_in_ea_is_applied(db, tmp_path):
    path = tmp_path / "notes.yaml"
    _export(db, path)
    _edit(path, "class_main", "Second paragraph to edit.", "Second paragraph, edited.")
    summary = _import(db, path, strict=True)
    result = next(r for r in summary.results if (r.object_guid or "").upper() == _guid("class_main"))
    assert result.status == ImportStatus.SUCCESS
    assert _get_note(db, "class_main") == EDITED


def test_file_from_before_the_fix(db, tmp_path):
    """Without the content checksum an unedited note is still skipped and an edited one is refused."""
    path = tmp_path / "notes.yaml"
    _export(db, path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for note in data["notes"]:
        note.pop("content_checksum")
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    _edit(path, "class_main", "Second paragraph to edit.", "Second paragraph, edited.")
    summary = _import(db, path)
    edited = next(r for r in summary.results if (r.object_guid or "").upper() == _guid("class_main"))
    assert edited.status == ImportStatus.CHECKSUM_MISMATCH
    assert summary.imported == 0
    assert _get_note(db, "class_main") == RICH
