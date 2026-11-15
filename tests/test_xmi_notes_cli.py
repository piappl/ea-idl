"""eaidl export-notes / import-notes on an EA XMI 2.1 export."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from eacore.backends.xmi import XmiBackend, provisional_warning
from eacore.changes import ChangeSet, Update
from eacore.xmi.document import ExporterInfo
from eaidl.cli import cli

DATA = Path(__file__).parent / "data"

# class notes present in nafv4-core.xmi
TIME = "{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}"
HEADER = "{5BE95D32-6D93-4dfb-8010-F68E5891C7D7}"
NATIONALITY = "{D8D46E4E-1FE4-46fe-83E9-5A02A6B395D8}"


@pytest.fixture(autouse=True)
def _quiet_dropped_connectors():
    # the two Abstractions into L7 (outside the export) are dropped on every read
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*dropped .* connector")
        yield


def _config(tmp_path: Path, database_url: str, name: str = "config.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump({"database_url": database_url, "root_packages": ["core"]}))
    return path


def _copy(tmp_path: Path, fixture: str, name: str | None = None) -> Path:
    dest = tmp_path / (name or fixture)
    shutil.copyfile(DATA / fixture, dest)
    return dest


def _invoke(*args: str):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output + repr(result.exception)
    return result


def _export(tmp_path: Path, database_url: str, out: str) -> dict:
    config = _config(tmp_path, database_url, f"{out}.config.yaml")
    output = tmp_path / out
    _invoke("export-notes", "--config", str(config), "--output", str(output))
    return yaml.safe_load(output.read_text(encoding="utf-8"))


def _by_guid(data: dict) -> dict:
    return {(n["type"], n["object_guid"], n["note_guid"]): n["content"] for n in data["notes"]}


def _edit(data: dict, guid: str, content: str, note_type: str = "class_main") -> None:
    note = next(n for n in data["notes"] if n["type"] == note_type and n["object_guid"].upper() == guid.upper())
    note["content"] = content


def _write(tmp_path: Path, data: dict, name: str = "edited.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _class_note(path: Path, guid: str) -> str:
    return XmiBackend.for_file(path).load().get("t_object", guid).values["attr_note"]


def test_is_xmi():
    from eaidl.xmi_source import is_xmi

    assert is_xmi("xmi://some/model.xmi")
    assert is_xmi("xmi:///abs/model.export")
    assert is_xmi("model.xmi")
    assert is_xmi("/abs/Model.XMI")
    assert not is_xmi("sqlite+pysqlite:///tests/data/nafv4.qea")
    assert not is_xmi("model.qea")


def test_export_notes_from_xmi(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    from_xmi = _export(tmp_path, f"xmi://{source}", "xmi.yaml")
    from_qea = _export(tmp_path, f"sqlite+pysqlite:///{(DATA / 'nafv4.qea').resolve().as_posix()}", "qea.yaml")
    assert from_xmi["metadata"]["note_count"] > 0
    assert from_xmi["metadata"]["note_count"] == from_qea["metadata"]["note_count"]
    assert _by_guid(from_xmi) == _by_guid(from_qea)


def test_plain_xmi_path_is_accepted(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, str(source), "plain.yaml")
    assert data["metadata"]["note_count"] > 0


def test_roundtrip_edit_one_note(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    original = source.read_bytes()
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "ISO 8601 timestamp, **UTC**")
    edited = _write(tmp_path, data)

    config = _config(tmp_path, f"xmi://{source}")
    result = _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run")

    output = tmp_path / "nafv4-core.notes-imported.xmi"
    assert output.is_file()
    assert str(output) in result.output
    assert source.read_bytes() == original

    after = _by_guid(_export(tmp_path, f"xmi://{output}", "after.yaml"))
    before = _by_guid(_export(tmp_path, f"xmi://{source}", "before.yaml"))
    changed = {k for k in before if before[k] != after[k]}
    assert changed == {("class_main", TIME.upper(), None)}
    assert after[("class_main", TIME.upper(), None)] == "ISO 8601 timestamp, **UTC**"
    assert _class_note(output, TIME) == "ISO 8601 timestamp, <b>UTC</b>"


def test_roundtrip_every_note_kind(tmp_path):
    """Package, attribute and Note-object notes, including one that was empty, all reach the XMI."""
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    edits = {}
    for kind in ("package_main", "attribute_main", "class_linked", "package_unlinked"):
        note = next(n for n in data["notes"] if n["type"] == kind)
        note["content"] = f"New {kind} note"
        edits[(kind, note["object_guid"], note["note_guid"])] = note["content"]
    edited = _write(tmp_path, data)

    config = _config(tmp_path, f"xmi://{source}")
    result = _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run")
    assert "Wrote 4 note change(s)" in result.output

    after = _by_guid(_export(tmp_path, f"xmi://{tmp_path / 'nafv4-core.notes-imported.xmi'}", "after.yaml"))
    before = _by_guid(_export(tmp_path, f"xmi://{source}", "before.yaml"))
    # a linked Note object is listed under every element it links to, so all its entries change
    shared = {k[2]: v for k, v in edits.items() if k[2]}
    expected = {k: edits.get(k, shared.get(k[2], before[k])) for k in before}
    assert after == expected


def test_import_into_fresh_export(tmp_path):
    """Flow b: a notes file from an older export applied to a newer one (ids renumbered by EA)."""
    old = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{old}", "notes.yaml")
    _edit(data, TIME, "Edited time")
    _edit(data, NATIONALITY, "Edited nationality")
    edited = _write(tmp_path, data)

    fresh = _copy(tmp_path, "nafv4-core-reimported.xmi", "fresh.xmi")
    backend = XmiBackend.for_file(fresh)
    records = backend.load()
    changes = ChangeSet(
        updates=[
            Update(
                "t_object",
                guid,
                {"attr_note": (records.get("t_object", guid).values["attr_note"], new)},
            )
            for guid, new in ((HEADER, "Header changed in EA"), (NATIONALITY, "Nationality changed in EA"))
        ]
    )
    backend.apply(changes, None)

    config = _config(tmp_path, f"xmi://{fresh}")
    report = tmp_path / "report.json"
    _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", "--report", str(report))

    output = tmp_path / "fresh.notes-imported.xmi"
    assert _class_note(output, TIME) == "Edited time"
    assert _class_note(output, HEADER) == "Header changed in EA"
    assert _class_note(output, NATIONALITY) == "Nationality changed in EA"
    results = json.loads(report.read_text())
    status = {r["path"]: r["status"] for r in results["results"] if r["status"] != "unchanged"}
    # MessageHeader changed in EA but was not edited in the notes file, so it is no conflict
    assert status == {
        "core/common/types/Time": "success",
        "core/message/Nationality": "checksum_mismatch",
    }


def test_unedited_import_writes_nothing(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    edited = _write(tmp_path, data)
    config = _config(tmp_path, f"xmi://{source}")
    result = _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run")
    assert "No note changed; no XMI file written." in result.output
    assert not (tmp_path / "nafv4-core.notes-imported.xmi").exists()


def test_in_place(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "In place")
    edited = _write(tmp_path, data)

    config = _config(tmp_path, f"xmi://{source}")
    _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", "--in-place")

    assert _class_note(source, TIME) == "In place"
    assert not (tmp_path / "nafv4-core.notes-imported.xmi").exists()


def test_explicit_output(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "Elsewhere")
    edited = _write(tmp_path, data)
    target = tmp_path / "out" / "patched.xmi"
    target.parent.mkdir()

    config = _config(tmp_path, f"xmi://{source}")
    _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", "--output", str(target))

    assert _class_note(target, TIME) == "Elsewhere"


def test_refuses_existing_default_output(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "Again")
    edited = _write(tmp_path, data)
    existing = tmp_path / "nafv4-core.notes-imported.xmi"
    existing.write_text("keep me")

    config = _config(tmp_path, f"xmi://{source}")
    result = CliRunner().invoke(cli, ["import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run"])

    assert result.exit_code != 0
    assert "already exists" in result.output
    assert existing.read_text() == "keep me"


def test_dry_run_writes_nothing(tmp_path):
    source = _copy(tmp_path, "nafv4-core.xmi")
    original = source.read_bytes()
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "Not written")
    edited = _write(tmp_path, data)
    listing = sorted(p.name for p in tmp_path.iterdir())

    config = _config(tmp_path, f"xmi://{source}")
    _invoke("import-notes", "--config", str(config), "--input", str(edited))

    assert source.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(listing + ["config.yaml"])


def test_provisional_exporter_warning_shown(tmp_path, monkeypatch):
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "Provisional")
    edited = _write(tmp_path, data)
    info = ExporterInfo("2.1", "Enterprise Architect", "6.5", "1555", "provisional")
    monkeypatch.setattr(XmiBackend, "info", property(lambda self: info))

    config = _config(tmp_path, f"xmi://{source}")
    result = _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run")

    assert provisional_warning(info) in result.stderr


def test_unknown_exporter_warns_on_read(tmp_path, monkeypatch):
    from eaidl.utils import load_config
    from eaidl.xmi_source import materialised

    source = _copy(tmp_path, "nafv4-core.xmi")
    info = ExporterInfo("2.1", "Enterprise Architect", "6.5", "9999", "unknown")
    monkeypatch.setattr(XmiBackend, "info", property(lambda self: info))
    config = load_config(_config(tmp_path, f"xmi://{source}"))
    with pytest.warns(UserWarning, match="'9999' is not verified"):
        with materialised(config) as (_, m):
            assert m is not None


def test_multiline_note_imports(tmp_path):
    """Markdown with paragraphs and a list becomes EA's note form (CRLF lines, EA list); it must reach the XMI."""
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    content = "Para one\n\nPara two\n\n- first\n- second"
    _edit(data, TIME, content)
    edited = _write(tmp_path, data)

    config = _config(tmp_path, f"xmi://{source}")
    result = _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run")

    output = tmp_path / "nafv4-core.notes-imported.xmi"
    assert "Wrote 1 note change(s)" in result.output
    after = _by_guid(_export(tmp_path, f"xmi://{output}", "after.yaml"))
    # blank lines are kept; list items come back as "*"
    assert after[("class_main", TIME.upper(), None)] == "Para one\n\nPara two\n\n* first\n* second"
    stored = _class_note(output, TIME)
    assert stored == "Para one\r\n\r\nPara two\r\n\r\n<ul>\r\n\t<li>first</li>\r\n\t<li>second</li>\r\n</ul>"


class _ProbeTemporaryDirectory(tempfile.TemporaryDirectory):
    """Records the kwargs and any file still open inside the directory when it is cleaned up."""

    kwargs: list[dict] = []
    open_at_exit: list[list[str]] = []

    def __init__(self, *args, **kwargs):
        type(self).kwargs.append(kwargs)
        super().__init__(*args, **kwargs)

    def __exit__(self, *exc):
        fds = Path("/proc/self/fd")
        opened = []
        for fd in fds.iterdir():
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith(self.name):
                opened.append(target)
        type(self).open_at_exit.append(opened)
        return super().__exit__(*exc)


@pytest.fixture
def probe_tmpdir(monkeypatch):
    import eaidl.xmi_source

    if not Path("/proc/self/fd").is_dir():
        pytest.skip("needs /proc/self/fd")
    _ProbeTemporaryDirectory.kwargs = []
    _ProbeTemporaryDirectory.open_at_exit = []
    monkeypatch.setattr(eaidl.xmi_source.tempfile, "TemporaryDirectory", _ProbeTemporaryDirectory)
    return _ProbeTemporaryDirectory


def test_export_releases_temporary_qea(tmp_path, probe_tmpdir):
    source = _copy(tmp_path, "nafv4-core.xmi")
    _export(tmp_path, f"xmi://{source}", "notes.yaml")
    assert probe_tmpdir.open_at_exit == [[]]
    assert probe_tmpdir.kwargs == [{"prefix": "eaidl-xmi-", "ignore_cleanup_errors": True}]


def test_import_releases_temporary_qea(tmp_path, probe_tmpdir):
    source = _copy(tmp_path, "nafv4-core.xmi")
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "Released")
    edited = _write(tmp_path, data)
    config = _config(tmp_path, f"xmi://{source}")
    _invoke("import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run")
    assert probe_tmpdir.open_at_exit == [[], []]
    assert len(probe_tmpdir.kwargs) == 2
    assert all(k.get("ignore_cleanup_errors") is True for k in probe_tmpdir.kwargs)


def test_failed_write_back_says_nothing_written(tmp_path, monkeypatch):
    import eaidl.cli
    from eacore.backends.xmi import XmiPatchError

    source = _copy(tmp_path, "nafv4-core.xmi")
    original = source.read_bytes()
    data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "Never written")
    edited = _write(tmp_path, data)

    def refuse(*args, **kwargs):
        raise XmiPatchError("verification of the patched file failed: simulated")

    monkeypatch.setattr(eaidl.cli, "write_back", refuse)
    config = _config(tmp_path, f"xmi://{source}")
    report = tmp_path / "report.json"
    result = CliRunner().invoke(
        cli,
        ["import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", "--report", str(report)],
    )

    assert result.exit_code != 0
    assert "simulated" in result.output
    assert "nothing was written to the XMI" in result.output
    assert source.read_bytes() == original
    assert not (tmp_path / "nafv4-core.notes-imported.xmi").exists()
    saved = json.loads(report.read_text())
    assert saved["imported"] == 1


def test_notes_round_trip_with_note_linked_to_connector_outside_the_export(tmp_path):
    """Stage 1 regression guard: a Note linked (relatedlinks) to a connector the export does not
    hold must not stop export-notes/import-notes (R5: the link is dropped from the temporary .qea)."""
    data = (DATA / "nafv4-model.xmi").read_bytes()
    start = data.index(b'<connector xmi:idref="EAID_DFC8864D_8C70_4576_9254_D5FE6F86143E"')
    end = data.index(b"</connector>", start) + len(b"</connector>")
    assert b'relatedlinks="idref1=EAID_DFC8864D_8C70_4576_9254_D5FE6F86143E;"' in data
    source = tmp_path / "linked.xmi"
    source.write_bytes(data[:start] + data[end:])
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*outside the export")
        exported = _export(tmp_path, f"xmi://{source}", "notes.yaml")
        assert exported["metadata"]["note_count"] > 0
        _edit(exported, TIME, "Edited beside a dangling note link")
        _invoke(
            "import-notes",
            "--config",
            str(_config(tmp_path, f"xmi://{source}")),
            "--input",
            str(_write(tmp_path, exported)),
            "--no-dry-run",
        )
    assert _class_note(tmp_path / "linked.notes-imported.xmi", TIME) == "Edited beside a dangling note link"


def test_export_notes_from_xmi_with_duplicate_requirement(tmp_path):
    """Two internal requirements of one name and type on an element (EA has no unique index there):
    the later one is left out with a warning, and export-notes still works (ruling S2b-R2)."""
    requirement = (
        b'<requirement name="R1 internal" description="internal requirement" reqtype="Functional" '
        b'status="Proposed" difficulty="Medium" priority="Medium" lastupdate="2026-11-13 17:32:31"/>'
    )
    data = (DATA / "nafv4-probe-core.xmi").read_bytes()
    assert data.count(requirement) == 1
    source = tmp_path / "duplicate.xmi"
    source.write_bytes(data.replace(requirement, requirement * 2))
    plain = _copy(tmp_path, "nafv4-probe-core.xmi")
    with pytest.warns(UserWarning, match="R1 internal"):
        from_duplicate = _export(tmp_path, f"xmi://{source}", "duplicate.yaml")
    from_plain = _export(tmp_path, f"xmi://{plain}", "plain.yaml")
    assert from_duplicate["metadata"]["note_count"] > 0
    assert _by_guid(from_duplicate) == _by_guid(from_plain)


ACTIVITY = "{0A0A0A0A-0000-4000-8000-00000000AC71}"


def test_write_back_names_every_unwritable_change_as_eaedit_does(tmp_path):
    """write_back refuses with the XMI backend's own reasons, all of them, as eaedit's preview lists them."""
    import sqlite3

    from eacore.backends.xmi import XmiPatchError
    from eaidl.config import Configuration
    from eaidl.xmi_source import materialised, write_back

    xmi = _copy(tmp_path, "nafv4-core.xmi")
    before = xmi.read_bytes()
    config = Configuration(database_url=str(xmi), root_packages=["core"])
    with materialised(config) as (_, m):
        con = sqlite3.connect(m.qea_path)
        with con:
            con.execute("UPDATE t_object SET Stereotype = 'Fresh', Author = 'someone' WHERE ea_guid = ?", (TIME,))
            # a structural change of a kind EA was not observed writing
            con.execute(
                "INSERT INTO t_object (Object_Type, Name, Package_ID, ea_guid) "
                "SELECT 'Activity', 'Act', Package_ID, ? FROM t_object WHERE ea_guid = ?",
                (ACTIVITY, TIME),
            )
        con.close()
        with pytest.raises(XmiPatchError) as raised:
            write_back(m, None, allow_unverified=False)
    message = str(raised.value)
    assert f"cannot insert t_object {ACTIVITY} into XMI" in message and "Activity is not observed in EA" in message
    # a Stereotype column without its Stereotypes t_xref row (EA keeps them equal)
    assert f"update t_object {TIME} attr_stereotype: attr_stereotype 'Fresh'" in message and "must agree" in message
    assert f"t_object {TIME} attr_author: column is not editable in XMI" in message
    assert xmi.read_bytes() == before


def _format_copy(tmp_path: Path, name: str) -> Path:
    import gzip

    dest = tmp_path / f"{name}.xmi"
    dest.write_bytes(gzip.decompress((DATA / "xmi-formats" / f"{name}.xmi.gz").read_bytes()))
    return dest


def _import_refused(tmp_path: Path, source: Path, *flags: str):
    """import-notes of an edited Time note into ``source``: the result, after checking the format warning is shown
    once on stderr and is not repeated as a Python warning."""
    with pytest.warns(UserWarning, match="XMI 2.4.1"):  # export-notes, a read-only command, warns on read
        data = _export(tmp_path, f"xmi://{source}", "notes.yaml")
    _edit(data, TIME, "Lossy")
    edited = _write(tmp_path, data)
    config = _config(tmp_path, f"xmi://{source}")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = CliRunner().invoke(
            cli, ["import-notes", "--config", str(config), "--input", str(edited), "--no-dry-run", *flags]
        )
    assert [str(w.message) for w in caught if "XMI 2.4.1" in str(w.message)] == []
    assert result.stderr.count("WARNING: XMI 2.4.1 with UML 2.4.1") == 1, result.stderr
    return result


def test_import_into_lossy_format_refused(tmp_path):
    source = _format_copy(tmp_path, "t17-xmi241")
    original = source.read_bytes()

    result = _import_refused(tmp_path, source, "--allow-unverified")

    assert result.exit_code != 0
    assert "edits are refused" in result.output
    assert "--allow-unverified" not in result.output.split("edits are refused")[-1]
    assert source.read_bytes() == original
    assert not (tmp_path / "t17-xmi241.notes-imported.xmi").exists()


def test_no_allow_unverified_hint_when_format_refused(tmp_path):
    # an unverified exporter and a lossy format: --allow-unverified cannot help, so it is not suggested
    source = _format_copy(tmp_path, "t17-xmi241")
    source.write_bytes(source.read_bytes().replace(b'exporterID="1628"', b'exporterID="9999"', 1))
    original = source.read_bytes()

    with pytest.warns(UserWarning, match="'9999' is not verified"):
        result = _import_refused(tmp_path, source)

    assert result.exit_code != 0
    assert "not verified" in result.output and "edits are refused" in result.output
    assert "pass --allow-unverified" not in result.output
    assert source.read_bytes() == original


def test_xmi_source_warns_no_extensions(tmp_path):
    source = _format_copy(tmp_path, "t11-noext")
    config = _config(tmp_path, f"xmi://{source}")
    # a real process: pytest records Python warnings instead of showing them, the CLI user sees them on stderr
    command = [sys.executable, "-c", "from eaidl.cli import cli; cli()", "export-notes", "--config", str(config)]
    result = subprocess.run([*command, "--output", str(tmp_path / "n.yaml")], capture_output=True, text=True)
    # the warning comes first; the read then fails, named, on a diagram whose package a no-extensions export lacks
    assert result.returncode in (0, 1) and "Traceback" not in result.stderr, result.stderr
    assert result.stderr.count("WARNING: this export was made without EA's extensions") == 1, result.stderr
