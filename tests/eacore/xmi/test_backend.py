import dataclasses
import shutil
import warnings
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.backends.xmi import format_warnings, write_refusal
from eacore.changes import ChangeSet, Delete, Insert, Update
from eacore.diff import diff
from eacore.records import Record
from eacore.xmi.document import ExporterInfo, open_xmi
from eacore.xmi.reader import read_records

DATA = Path(__file__).parents[2] / "data"
FIXTURE = DATA / "nafv4-core.xmi"

TIME = "{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}"  # class Time, note 'ISO timestamp'
IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"  # class Identifier, no note
FORMATTED = "{24476653-7768-4516-84F2-19A83747D070}"  # Note element, two copies
COMMON = "{95EEDE19-19A9-42ee-B347-7AD668A14E26}"  # package common, no note
TEST_COMMENT = "{F8186DB3-32C9-48cb-A7EC-FBEFD47F4033}"  # attribute, note 'This is comment'


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "in.xmi"
    shutil.copyfile(FIXTURE, path)
    return path


def _note(table, key, old, new):
    column = "attr_note" if table == "t_object" else "attr_notes"
    return ChangeSet(updates=[Update(table, key, {column: (old, new)})])


def _changes(cs):
    return {(u.table, u.key, c, old, new) for u in cs.updates for c, (old, new) in u.changes.items()}


def _reread(path):
    return read_records(open_xmi(path))


def _with_exporter(path, exporter_id):
    raw = path.read_bytes().replace(b'exporterID="1628"', f'exporterID="{exporter_id}"'.encode(), 1)
    path.write_bytes(raw)


def test_update_class_note(src, tmp_path):
    backend = XmiBackend.for_file(src)
    before = backend.load()
    out = backend.apply(_note("t_object", TIME, "ISO timestamp", "ISO 8601 timestamp"), tmp_path / "out.xmi")
    after, _ = _reread(out)
    assert _changes(diff(before, after)) == {("t_object", TIME, "attr_note", "ISO timestamp", "ISO 8601 timestamp")}


def test_bytes_outside_spans_unchanged(src, tmp_path):
    raw = src.read_bytes()
    out = XmiBackend.for_file(src).apply(_note("t_object", TIME, "ISO timestamp", "new & <b>"), tmp_path / "out.xmi")
    new = out.read_bytes()
    old_value, new_value = b'documentation="ISO timestamp"', b'documentation="new &amp; &lt;b&gt;"'
    at = raw.index(old_value)
    assert raw.count(old_value) == 1
    assert new[:at] == raw[:at]
    assert new[at : at + len(new_value)] == new_value
    assert new[at + len(new_value) :] == raw[at + len(old_value) :]


def test_set_note_on_element_without_note(src, tmp_path):
    backend = XmiBackend.for_file(src)
    before = backend.load()
    out = backend.apply(_note("t_object", IDENTIFIER, None, "GT-NEW"), tmp_path / "out.xmi")
    after, source = _reread(out)
    assert _changes(diff(before, after)) == {("t_object", IDENTIFIER, "attr_note", None, "GT-NEW")}
    [loc] = source[("t_object", IDENTIFIER, "attr_note")]
    assert loc.present
    raw, new = src.read_bytes(), out.read_bytes()
    # F6: appended as the last attribute of <properties>
    assert b'isAbstract="false" isActive="false" documentation="GT-NEW"/>' in new
    assert len(new) == len(raw) + len(b' documentation="GT-NEW"')


def test_clear_note(src, tmp_path):
    backend = XmiBackend.for_file(src)
    before = backend.load()
    out = backend.apply(_note("t_object", TIME, "ISO timestamp", ""), tmp_path / "out.xmi")
    after, _ = _reread(out)
    assert after.get("t_object", TIME).values["attr_note"] == ""
    assert _changes(diff(before, after)) == {("t_object", TIME, "attr_note", "ISO timestamp", "")}
    assert b'documentation=""' in out.read_bytes()


def test_clear_absent_note_is_noop(src, tmp_path):
    out = XmiBackend.for_file(src).apply(_note("t_object", IDENTIFIER, None, ""), tmp_path / "out.xmi")
    assert out.read_bytes() == src.read_bytes()


def test_all_locations_updated(src, tmp_path):
    backend = XmiBackend.for_file(src)
    before = backend.load()
    old = before.get("t_object", FORMATTED).values["attr_note"]
    out = backend.apply(_note("t_object", FORMATTED, old, "Line one\r\nLine two"), tmp_path / "out.xmi")
    doc = open_xmi(out)
    after, source = read_records(doc)
    assert _changes(diff(before, after)) == {("t_object", FORMATTED, "attr_note", old, "Line one\r\nLine two")}
    locations = source[("t_object", FORMATTED, "attr_note")]
    assert len(locations) == 2
    for loc in locations:
        span = doc.tags[loc.tag_index].attrs[loc.attr]
        assert doc.text[span.start : span.end] == "Line one&#xA;Line two"


@pytest.mark.parametrize(
    "table, key, old", [("t_object", TIME, "ISO timestamp"), ("t_attribute", TEST_COMMENT, "This is comment")]
)
def test_bare_newline_value_is_written_in_record_form(src, tmp_path, table, key, old):
    # R7: a value with bare "\n" (as markdown produces) is written, and re-reads in "\r\n" form
    backend = XmiBackend.for_file(src)
    before = backend.load()
    column = "attr_note" if table == "t_object" else "attr_notes"
    value = "<p>Para one</p>\n<p>Para two</p>\n<ul>\n<li>a</li>\n</ul>"
    out = backend.apply(_note(table, key, old, value), tmp_path / "out.xmi")
    after, _ = _reread(out)
    stored = "<p>Para one</p>\r\n<p>Para two</p>\r\n<ul>\r\n<li>a</li>\r\n</ul>"
    assert after.get(table, key).values[column] == stored
    assert _changes(diff(before, after)) == {(table, key, column, old, stored)}
    assert b"&lt;p&gt;Para one&lt;/p&gt;&#xA;&lt;p&gt;Para two" in out.read_bytes()


def test_bare_newline_value_on_two_copies(src, tmp_path):
    backend = XmiBackend.for_file(src)
    before = backend.load()
    old = before.get("t_object", FORMATTED).values["attr_note"]
    out = backend.apply(_note("t_object", FORMATTED, old, "Line one\nLine two"), tmp_path / "out.xmi")
    after, _ = _reread(out)
    assert _changes(diff(before, after)) == {("t_object", FORMATTED, "attr_note", old, "Line one\r\nLine two")}


def test_refuses_when_copies_disagree(src, tmp_path):
    doc = open_xmi(src)
    _, source = read_records(doc)
    body = source[("t_object", FORMATTED, "attr_note")][1]
    span = doc.tags[body.tag_index].attrs[body.attr]
    text = doc.text[: span.start] + "Hand edited" + doc.text[span.end :]
    src.write_bytes(text.encode(doc.encoding))
    backend = XmiBackend.for_file(src)
    old = backend.load().get("t_object", FORMATTED).values["attr_note"]
    with pytest.raises(XmiPatchError, match="FORMATTED|24476653"):
        backend.apply(_note("t_object", FORMATTED, old, "new"), tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()


def test_non_encodable_char_roundtrip(src, tmp_path):
    value = "zażółć\r\n<b>&amp;</b>"
    backend = XmiBackend.for_file(src)
    out = backend.apply(_note("t_attribute", TEST_COMMENT, "This is comment", value), tmp_path / "out.xmi")
    after, _ = _reread(out)
    assert after.get("t_attribute", TEST_COMMENT).values["attr_notes"] == value
    raw = out.read_bytes()
    assert "za&#x17C;ó&#x142;&#x107;".encode("windows-1252") in raw
    assert b"&#x17C;\xf3&#x142;&#x107;&#xA;&lt;b&gt;&amp;amp;&lt;/b&gt;" in raw


def test_refuses_unmapped_column(src, tmp_path):
    backend = XmiBackend.for_file(src)
    changes = ChangeSet(updates=[Update("t_object", TIME, {"attr_stereotype": ("idlTypedef", "x")})])
    with pytest.raises(XmiPatchError, match=r"t_object.*B7F3CB58.*attr_stereotype"):
        backend.apply(changes, tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()


def test_package_table_note_writes_its_object_twin_too(src, tmp_path):
    """A package's t_package note is a mirror of its t_object note: one copy in the file, both rows read it."""
    changes = ChangeSet(updates=[Update("t_package", COMMON, {"attr_notes": (None, "x")})])
    out = XmiBackend.for_file(src).apply(changes, tmp_path / "out.xmi")
    records = XmiBackend.for_file(out).load()
    assert records.get("t_package", COMMON).values["attr_notes"] == "x"
    assert records.get("t_object", COMMON).values["attr_note"] == "x"


def test_root_package_note_refused(tmp_path):
    path = tmp_path / "model.xmi"
    shutil.copyfile(FIXTURE.parent / "nafv4-model.xmi", path)
    root = "{02BAEABD-6A12-4489-BCA3-8D33C05B81DB}"
    changes = ChangeSet(updates=[Update("t_package", root, {"attr_notes": (None, "x")})])
    with pytest.raises(XmiPatchError, match="root package"):
        XmiBackend.for_file(path).apply(changes, tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()


def test_refuses_insert_and_delete(src, tmp_path):
    backend = XmiBackend.for_file(src)
    record = backend.load().get("t_object", TIME)
    with pytest.raises(XmiPatchError, match="insert"):
        backend.apply(ChangeSet(inserts=[Insert(Record("t_object", "{NEW}", dict(record.values)))]), tmp_path / "o")
    with pytest.raises(XmiPatchError, match="delete"):
        backend.apply(ChangeSet(deletes=[Delete("t_object", TIME, record)]), tmp_path / "o")
    assert not (tmp_path / "o").exists()


def test_refuses_unknown_record(src, tmp_path):
    with pytest.raises(XmiPatchError, match="NO-SUCH"):
        XmiBackend.for_file(src).apply(_note("t_object", "{NO-SUCH}", None, "x"), tmp_path / "out.xmi")


def test_refuses_stale_old_value(src, tmp_path):
    with pytest.raises(XmiPatchError, match=r"B7F3CB58"):
        XmiBackend.for_file(src).apply(_note("t_object", TIME, "something else", "new"), tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()


def test_refuses_when_source_changed_since_load(src, tmp_path):
    backend = XmiBackend.for_file(src)
    backend.load()
    src.write_bytes(src.read_bytes() + b"\r\n")
    with pytest.raises(XmiPatchError, match="changed"):
        backend.apply(_note("t_object", TIME, "ISO timestamp", "new"), tmp_path / "out.xmi")


def test_unknown_exporter_needs_flag(src, tmp_path):
    _with_exporter(src, "9999")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend.for_file(src)
        assert backend.info.status == "unknown"
        with pytest.raises(XmiPatchError, match="allow_unverified"):
            backend.apply(_note("t_object", TIME, "ISO timestamp", "new"), tmp_path / "out.xmi")
        assert not (tmp_path / "out.xmi").exists()
        out = backend.apply(
            _note("t_object", TIME, "ISO timestamp", "new"), tmp_path / "out.xmi", allow_unverified=True
        )
    assert _reread(out)[0].get("t_object", TIME).values["attr_note"] == "new"


def test_provisional_warns(src, tmp_path):
    _with_exporter(src, "1555")
    backend = XmiBackend.for_file(src)
    assert backend.info.status == "provisional"
    with pytest.warns(UserWarning, match=r"^WARNING: EA15 exporter \(build 1555\) is provisional"):
        backend.apply(_note("t_object", TIME, "ISO timestamp", "new"), tmp_path / "out.xmi")


def test_default_dest_in_place_only_when_none(src, tmp_path):
    raw = src.read_bytes()
    backend = XmiBackend.for_file(src)
    out = backend.apply(_note("t_object", TIME, "ISO timestamp", "new"), tmp_path / "out.xmi")
    assert out == tmp_path / "out.xmi"
    assert src.read_bytes() == raw
    written = backend.apply(_note("t_object", TIME, "ISO timestamp", "in place"))
    assert written == src
    assert _reread(src)[0].get("t_object", TIME).values["attr_note"] == "in place"
    # the backend reloads after an in-place write
    assert backend.load().get("t_object", TIME).values["attr_note"] == "in place"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.xmi", "out.xmi"]


def test_package_note_mirrors_to_t_package(src, tmp_path):
    backend = XmiBackend.for_file(src)
    before = backend.load()
    out = backend.apply(_note("t_object", COMMON, None, "Common types"), tmp_path / "out.xmi")
    after, source = _reread(out)
    assert _changes(diff(before, after)) == {
        ("t_object", COMMON, "attr_note", None, "Common types"),
        ("t_package", COMMON, "attr_notes", None, "Common types"),
    }
    assert source[("t_package", COMMON, "attr_notes")] == source[("t_object", COMMON, "attr_note")]


def test_failed_verification_leaves_no_file(src, tmp_path, monkeypatch):
    import eacore.backends.xmi as xmi_backend

    real = xmi_backend.read_records

    def tampered(doc):
        rs, source = real(doc)
        if doc.path != src:
            rs.get("t_object", IDENTIFIER).values["attr_note"] = "surprise"
        return rs, source

    monkeypatch.setattr(xmi_backend, "read_records", tampered)
    raw = src.read_bytes()
    with pytest.raises(XmiPatchError, match="verif"):
        XmiBackend.for_file(src).apply(_note("t_object", TIME, "ISO timestamp", "new"))
    assert src.read_bytes() == raw
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.xmi"]


def test_byte_change_outside_spans_is_refused(src, tmp_path, monkeypatch):
    real = XmiBackend._verify

    def tampered(self, doc, records, patches, intended, tmp, bom):
        raw = tmp.read_bytes()
        tmp.write_bytes(raw.replace(b"\t<xmi:Documentation", b" <xmi:Documentation", 1))  # records unaffected
        return real(self, doc, records, patches, intended, tmp, bom)

    monkeypatch.setattr(XmiBackend, "_verify", tampered)
    with pytest.raises(XmiPatchError, match="outside the patched spans"):
        XmiBackend.for_file(src).apply(_note("t_object", TIME, "ISO timestamp", "new"), tmp_path / "out.xmi")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.xmi"]


def test_write_keeps_file_mode(src, tmp_path):
    src.chmod(0o640)
    existing = tmp_path / "existing.xmi"
    existing.write_bytes(b"")
    existing.chmod(0o604)
    backend = XmiBackend.for_file(src)
    new = backend.apply(_note("t_object", TIME, "ISO timestamp", "new"), tmp_path / "new.xmi")
    assert new.stat().st_mode & 0o777 == 0o640  # a new dest takes the source's mode
    backend.apply(_note("t_object", TIME, "ISO timestamp", "new"), existing)
    assert existing.stat().st_mode & 0o777 == 0o604  # an existing dest keeps its own
    backend.apply(_note("t_object", TIME, "ISO timestamp", "in place"))
    assert src.stat().st_mode & 0o777 == 0o640


def test_text_edits_apply_alongside_value_patches(src, tmp_path):
    """A text edit is written in the same pass as a value patch; verification still passes."""
    from eacore.xmi.document import open_xmi
    from eacore.xmi.edits import TextEdit

    doc = open_xmi(src)
    start = doc.text.index("<xmi:Documentation")
    marker = TextEdit(start, start, "<!-- edit -->\n\t", "marker")
    out = XmiBackend.for_file(src).apply(
        _note("t_object", TIME, "ISO timestamp", "ISO 8601 timestamp"), tmp_path / "out.xmi", edits=[marker]
    )
    text = open_xmi(out).text
    assert text.count("<!-- edit -->\n\t<xmi:Documentation") == 1
    assert "ISO 8601 timestamp" in text


def test_columns_lists_what_the_reader_can_give():
    """A column no record of this export carries is listed too: probe 4's connector tags are all valueless."""
    backend = XmiBackend.for_file(DATA / "nafv4-probe4-before.xmi")
    present = set().union(*(r.values for r in backend.load().records("t_connectortag")))
    assert "attr_value" not in present
    columns = backend.columns("t_connectortag")
    assert set(columns) == {"attr_ea_guid", "attr_elementid", "attr_property", "attr_value", "attr_notes"}
    # the export's own columns first, in first-seen order
    assert columns[: len(present)] == list(
        dict.fromkeys(c for r in backend.load().records("t_connectortag") for c in r.values)
    )
    with pytest.raises(ValueError, match="no t_nosuch records"):
        backend.columns("t_nosuch")


# --- export formats and options (stage 6) -------------------------------------------------------------------------

LOSSY = (
    "WARNING: XMI 2.4.1 with UML 2.4.1: EA's import of this format loses data (parameter directions, note links, "
    "constraints); edits are refused. Export the package as XMI 2.1 (type 11)."
)
NO_DIAGRAMS = (
    "WARNING: this export has no diagrams; if it was exported without them, EA's import deletes the package's diagrams."
)


@pytest.mark.parametrize(
    ("name", "expected", "refused"),
    [
        ("t11-png", [], None),
        ("t17-xmi241", [LOSSY], "XMI 2.4.1"),
        ("t12-uml211", ["WARNING: XMI 2.1 with UML 2.1.1: "], "UML 2.1.1"),
        ("t11-nodiagrams", [NO_DIAGRAMS], None),
        ("t11-stubs", ["WARNING: this export holds stubs of its sub-packages; "], "stubs"),
        ("t11-noext", ["WARNING: this export was made without EA's extensions: "], "extensions"),
    ],
)
def test_format_warnings_and_write_refusal(xmi_format, name, expected, refused):
    info = XmiBackend(xmi_format(name)).info
    found = format_warnings(info)
    assert len(found) == len(expected)
    assert all(w.startswith(e) for w, e in zip(found, expected))
    refusal = write_refusal(info)
    if refused is None:
        assert refusal is None
    else:
        assert refusal is not None and refused in refusal and refusal.endswith(": edits are refused")


def test_type_11_export_has_no_format_warnings():
    info = XmiBackend(DATA / "nafv4-probe5-after.xmi").info
    assert format_warnings(info) == []
    assert write_refusal(info) is None


def test_format_warnings_order_and_refusal_names_the_first():
    info = ExporterInfo("2.4.1", "Enterprise Architect", "6.5", "1628", "verified", "2.4.1",
                        frozenset({"no-diagrams", "stubs", "no-extensions"}))  # fmt: skip
    found = format_warnings(info)
    assert [w.split(" ")[1] for w in found] == ["XMI", "this", "this", "this"]
    assert "stubs" in found[1] and "extensions" in found[2] and "no diagrams" in found[3]
    assert "XMI 2.4.1" in write_refusal(info) and "stubs" not in write_refusal(info)
    info = dataclasses.replace(info, xmi_version="2.1", uml_version="2.1")
    assert "stubs" in write_refusal(info)


def test_lossy_format_refuses_writes(xmi_format, tmp_path):
    path = xmi_format("t17-xmi241")
    before = path.read_bytes()
    backend = XmiBackend(path)
    changes = _note("t_object", TIME, "ISO timestamp", "new")
    reasons = backend.check(changes)
    assert any("edits are refused" in r and "XMI 2.4.1" in r for r in reasons)
    with pytest.raises(XmiPatchError, match="edits are refused"):
        backend.apply(changes)
    assert path.read_bytes() == before


def test_allow_unverified_does_not_bypass_format(xmi_format):
    path = xmi_format("t11-noext")
    before = path.read_bytes()
    backend = XmiBackend(path, allow_unverified=True)
    changes = _note("t_object", TIME, "ISO timestamp", "new")
    assert any("edits are refused" in r for r in backend.check(changes, allow_unverified=True))
    with pytest.raises(XmiPatchError, match="edits are refused"):
        backend.apply(changes, allow_unverified=True)
    assert path.read_bytes() == before


def test_no_diagrams_export_writes_with_warning(xmi_format):
    path = xmi_format("t11-nodiagrams")
    backend = XmiBackend(path)
    with pytest.warns(UserWarning, match=r"^WARNING: this export has no diagrams"):
        backend.apply(_note("t_object", TIME, "ISO timestamp", "new"))
    assert _reread(path)[0].get("t_object", TIME).values["attr_note"] == "new"
