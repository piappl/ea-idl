import shutil
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.backends import xmi as xmi_backend
from eacore.changes import ChangeSet, Update
from eacore.xmi import reader
from eacore.xmi.codec import encode_attr
from eacore.xmi.forms import FORMS
from eacore.xmi.reader import Location, ea_guid

DATA = Path(__file__).parents[2] / "data"
TIME = "{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}"  # class Time, note 'ISO timestamp' in nafv4-core.xmi
WITH_NOTES = ea_guid("EAID_CF8DDAB7_EFE1_4610_A438_24A82ADCB528")  # tag withNotes of class Alpha
TABLE = "t_objectproperties"


@pytest.fixture
def probe(tmp_path):
    path = tmp_path / "probe.xmi"
    shutil.copyfile(DATA / "nafv4-probe-core.xmi", path)
    return path


@pytest.fixture
def tag_forms(monkeypatch):
    """Make tag value, notes and name editable, and leave out the profile copy rules (ruling R1), so the
    tests see the forms alone."""
    monkeypatch.setitem(reader.EDITABLE, TABLE, frozenset({"attr_value", "attr_notes", "attr_property"}))
    monkeypatch.setattr(xmi_backend, "refusal", lambda *args: None)


def _locate(backend, key, columns):
    """Add the locations of tag ``key``'s ``columns`` ({column: (attr, form)}) to the backend's source map."""
    doc = backend._open()
    index = next(i for i, tag in enumerate(doc.tags) if tag.name == "tag" and ea_guid_of(doc, tag) == key)
    for column, (attr, form) in columns.items():
        backend._source[(TABLE, key, column)] = [Location(index, attr, attr in doc.tags[index].attrs, form)]


def ea_guid_of(doc, tag):
    span = tag.attrs["xmi:id"]
    return ea_guid(doc.text[span.start : span.end])


def _backend(path, columns):
    backend = XmiBackend.for_file(path)
    _locate(backend, WITH_NOTES, columns)
    return backend


def _attr(path, name):
    text = path.read_bytes().decode("cp1252")
    start = text.index(f'name="{name}"')
    return text[start : text.index("/>", start)]


VALUE = {"attr_value": ("value", "tag_value")}
NOTES = {"attr_notes": ("value", "tag_notes")}


def _change(**columns):
    return ChangeSet(updates=[Update(TABLE, WITH_NOTES, columns)])


def test_note_form_matches_stage1():
    form = FORMS["note"]
    assert form.read(None) is None
    assert form.read("a\nb") == "a\r\nb"
    assert form.write("a\r\nb", "old") == "a\nb"
    assert form.write(None, "old") == ""


def test_tag_value_edit_keeps_notes(tag_forms, probe, tmp_path):
    backend = _backend(probe, VALUE)
    out = backend.apply(_change(attr_value=("v1", "v2")), tmp_path / "out.xmi")
    assert 'value="v2#NOTES#tag notes&#xA;second line"' in _attr(out, "withNotes")


def test_tag_notes_edit_keeps_value(tag_forms, probe, tmp_path):
    backend = _backend(probe, NOTES)
    old = "tag notes\r\nsecond line"
    out = backend.apply(_change(attr_notes=(old, "n1\r\nn2 & <3>")), tmp_path / "out.xmi")
    assert 'value="v1#NOTES#n1&#xA;n2 &amp; &lt;3&gt;"' in _attr(out, "withNotes")


def test_tag_notes_added_to_plain_value(tag_forms, probe, tmp_path):
    backend = XmiBackend.for_file(probe)
    plain = ea_guid("EAID_0627F263_A2A1_4072_9D6C_A347DF902C37")
    _locate(backend, plain, {"attr_notes": ("value", "tag_notes")})
    out = backend.apply(ChangeSet(updates=[Update(TABLE, plain, {"attr_notes": (None, "n")})]), tmp_path / "out.xmi")
    assert 'value="lower#NOTES#n"' in _attr(out, "aplain")


def test_tag_value_with_marker_refused(tag_forms, probe, tmp_path):
    backend = _backend(probe, VALUE)
    with pytest.raises(XmiPatchError, match="#NOTES#"):
        backend.apply(_change(attr_value=("v1", "a#NOTES#b")), tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()


def test_two_columns_one_location_compose(tag_forms, probe, tmp_path):
    backend = _backend(probe, VALUE | NOTES)
    changes = _change(attr_value=("v1", "v2"), attr_notes=("tag notes\r\nsecond line", "n"))
    out = backend.apply(changes, tmp_path / "out.xmi")
    assert 'value="v2#NOTES#n"' in _attr(out, "withNotes")
    expected = probe.read_bytes().replace(b"v1#NOTES#tag notes&#xA;second line", b"v2#NOTES#n", 1)
    assert out.read_bytes() == expected


def test_same_column_twice_still_refused(tag_forms, probe, tmp_path):
    backend = _backend(probe, VALUE)
    changes = ChangeSet(
        updates=[
            Update(TABLE, WITH_NOTES, {"attr_value": ("v1", "v2")}),
            Update(TABLE, WITH_NOTES, {"attr_value": ("v1", "v3")}),
        ]
    )
    with pytest.raises(XmiPatchError, match="changed twice"):
        backend.apply(changes, tmp_path / "out.xmi")


def test_text_form_escapes_like_ea():
    assert FORMS["text"].write("ż", "x") == "ż"
    assert encode_attr(FORMS["text"].write("ż", "x"), "cp1252") == "&#x17C;"
    assert encode_attr("'", "cp1252") == "'"  # &apos; is the patcher's job, by quote style


def test_text_form_through_apply(tag_forms, probe, tmp_path):
    backend = _backend(probe, {"attr_property": ("name", "text")})
    out = backend.apply(_change(attr_property=("withNotes", "żółw")), tmp_path / "out.xmi")
    assert b'name="&#x17C;\xf3&#x142;w"' in out.read_bytes()


def test_single_quoted_attribute_escapes_apostrophe(tmp_path):
    path = tmp_path / "in.xmi"
    raw = (DATA / "nafv4-core.xmi").read_bytes()
    path.write_bytes(raw.replace(b'documentation="ISO timestamp"', b"documentation='ISO timestamp'", 1))
    changes = ChangeSet(updates=[Update("t_object", TIME, {"attr_note": ("ISO timestamp", "it's")})])
    out = XmiBackend.for_file(path).apply(changes, tmp_path / "out.xmi")
    assert b"documentation='it&apos;s'" in out.read_bytes()


def test_int_and_date_forms():
    assert FORMS["int"].read("12") == 12
    assert FORMS["int"].read(None) is None
    assert FORMS["int"].write(12, None) == "12"
    assert FORMS["date"].read("2025-01-02 03:04:05") == "2025-01-02 03:04:05"
    assert FORMS["date"].write("2025-01-02 03:04:05", None) == "2025-01-02 03:04:05"


def test_tag_forms_read():
    assert FORMS["tag_value"].read("#NOTES#n") is None
    assert FORMS["tag_value"].read("v#NOTES#n") == "v"
    assert FORMS["tag_value"].read("v") == "v"
    assert FORMS["tag_notes"].read("v") is None
    assert FORMS["tag_notes"].read("v#NOTES#a\nb") == "a\r\nb"


def test_clearing_notes_that_leave_nothing_refused(tag_forms, probe, tmp_path):
    """Value None with notes only: removing the notes would leave no value at all."""
    path = tmp_path / "in.xmi"
    path.write_bytes(probe.read_bytes().replace(b'value="v1#NOTES#', b'value="#NOTES#', 1))
    backend = _backend(path, VALUE | NOTES)
    changes = _change(attr_notes=("tag notes\r\nsecond line", None))
    with pytest.raises(XmiPatchError, match="removed"):
        backend.apply(changes, tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()


def test_clearing_value_that_leaves_nothing_is_structural(probe, tmp_path):
    """Clearing aplain's only value removes its profile copy: the structural planner rewrites the tag without
    ``value``, as EA does (probe 4, F7), instead of the form refusing to remove the attribute."""
    backend = XmiBackend.for_file(probe)
    plain = ea_guid("EAID_0627F263_A2A1_4072_9D6C_A347DF902C37")
    out = backend.apply(
        ChangeSet(updates=[Update(TABLE, plain, {"attr_value": ("lower", None)})]), tmp_path / "out.xmi"
    )
    assert 'name="aplain" modelElement=' in out.read_text(encoding="cp1252")


def test_clearing_value_keeps_notes(tag_forms, probe, tmp_path):
    backend = _backend(probe, VALUE)
    out = backend.apply(_change(attr_value=("v1", None)), tmp_path / "out.xmi")
    assert 'value="#NOTES#tag notes&#xA;second line"' in _attr(out, "withNotes")


@pytest.fixture
def package_mirror(monkeypatch):
    monkeypatch.setitem(reader.EDITABLE, "t_package", frozenset({"attr_notes"}))
    common = "{95EEDE19-19A9-42ee-B347-7AD668A14E26}"
    return common


def _package_changes(common, package_note):
    return ChangeSet(
        updates=[
            Update("t_object", common, {"attr_note": (None, "Common types")}),
            Update("t_package", common, {"attr_notes": (None, package_note)}),
        ]
    )


def test_mirror_columns_with_the_same_value_both_changed(package_mirror, tmp_path):
    path = tmp_path / "in.xmi"
    shutil.copyfile(DATA / "nafv4-core.xmi", path)
    out = XmiBackend.for_file(path).apply(_package_changes(package_mirror, "Common types"), tmp_path / "out.xmi")
    assert b"Common types" in out.read_bytes()


def test_mirror_columns_with_different_values_refused(package_mirror, tmp_path):
    path = tmp_path / "in.xmi"
    shutil.copyfile(DATA / "nafv4-core.xmi", path)
    with pytest.raises(XmiPatchError, match="different value"):
        XmiBackend.for_file(path).apply(_package_changes(package_mirror, "Other"), tmp_path / "out.xmi")


def test_malformed_int_is_a_patch_error(tag_forms, probe, tmp_path):
    backend = XmiBackend.for_file(probe)
    _locate(backend, WITH_NOTES, {"attr_property": ("name", "int")})
    with pytest.raises(XmiPatchError, match="unreadable"):
        backend.apply(_change(attr_property=("withNotes", "x")), tmp_path / "out.xmi")
