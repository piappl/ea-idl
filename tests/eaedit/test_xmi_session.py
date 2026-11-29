"""eaedit on an EA XMI 2.1 export: the stage 3 property edits commit in place, the rest are named in preview."""

import shutil
import warnings
from datetime import datetime
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from eacore import backends
from eacore.backends import SqlBackend, XmiBackend, XmiPatchError
from eacore.diff import diff
from eacore.records import Ref
from eacore.xmi.document import open_xmi
from eacore.xmi.index import index_document
from eaedit import InvalidOperationError, Session
from eaedit.cli import cli
from eaedit.resolve import guid_of
from eaedit.text import parse, profile_for, render_package
from eaedit.text.plan import batch_ops, plan

DATA = Path(__file__).resolve().parents[1] / "data"
XMI = DATA / "nafv4-probe-core.xmi"
FIXED = datetime(2026, 11, 14, 9, 30, 0)
STAMP = "2026-11-14 09:30:00"

PROBE = "{6C2D8279-3CBE-4ff4-9E5E-211D1FE8EF25}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
LAST = "{031D90C7-5FAB-45c1-8CB7-061234790BB3}"  # attribute zz_last_name_first (int) of Alpha
SECOND = "{0B8380EF-9ABB-4ba6-B657-27D39107F602}"  # attribute aa_second (double) of Alpha
WITH_NOTES = "{CF8DDAB7-EFE1-4610-A438-24A82ADCB528}"  # tag withNotes = v1 on Alpha
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # connector owns, Alpha -> Zeta
NOTE = "{5FFA3B49-DD5B-4519-B4F7-AD9BB3670BBE}"  # Note "Random note."


@pytest.fixture
def xmi(tmp_path):
    path = tmp_path / "model.xmi"
    shutil.copyfile(XMI, path)
    return path


def _open(path, **kwargs):
    return Session.open(path, clock=lambda: FIXED, **kwargs)


def test_open_backend_sniffs_content(xmi, tmp_path, nafv4_path):
    assert isinstance(backends.open_backend(xmi), XmiBackend)
    # the content decides, not the extension
    renamed = tmp_path / "model.qea"
    shutil.copyfile(XMI, renamed)
    assert isinstance(backends.open_backend(renamed), XmiBackend)
    backend = backends.open_backend(nafv4_path)
    try:
        assert isinstance(backend, SqlBackend)
    finally:
        backend.close()


def test_session_opens_xmi(xmi):
    session = _open(xmi)
    assert isinstance(session.backend, XmiBackend)
    assert session.get(ALPHA)["name"] == "Alpha"
    preview = session.preview()
    assert preview.changes.is_empty()
    assert preview.unwritable == []
    session.backend.close()


#: (table, key, column) -> value each op leaves, read back after the commit
EXPECTED = {
    ("t_object", ALPHA, "attr_name"): "Alpha2",
    ("t_object", ALPHA, "attr_alias"): "A2",
    ("t_attribute", LAST, "attr_name"): "renamed",
    ("t_attribute", LAST, "attr_lowerbound"): "0",
    ("t_attribute", LAST, "attr_upperbound"): "*",
    ("t_attribute", LAST, "attr_type"): "double",
    ("t_attribute", SECOND, "attr_type"): "Zeta",
    ("t_attribute", SECOND, "attr_classifier"): Ref("t_object", ZETA),
    ("t_objectproperties", WITH_NOTES, "attr_value"): "v2",
    ("t_connector", OWNS, "attr_name"): "owns2",
    ("t_connector", OWNS, "attr_notes"): "connector note 2",
    ("t_connector", OWNS, "attr_sourcerole"): "owner2",
    ("t_connector", OWNS, "attr_destrole"): "things",
    ("t_connector", OWNS, "attr_sourcecard"): "1",
    ("t_connector", OWNS, "attr_destcard"): "0..*",
    ("t_package", PROBE, "attr_name"): "probe2",
    ("t_object", PROBE, "attr_name"): "probe2",
    ("t_package", PROBE, "attr_notes"): "probe note",
    ("t_object", PROBE, "attr_note"): "probe note",
    ("t_object", NOTE, "attr_note"): "Random note, edited.",
}
#: columns EA derives from an edited one, which read back changed with it
DERIVED = {("t_connector", OWNS, "attr_top_end_label"): "+things"}


def test_every_stage3_op_commits_on_xmi(xmi):
    session = _open(xmi)
    original = session.original
    session.update_element(ALPHA, name="Alpha2", alias="A2")
    session.update_attribute(LAST, name="renamed", lower="0", upper="*", type="double")
    session.set_classifier(SECOND, ZETA)
    session.set_tag(ALPHA, "withNotes", "v2")
    session.update_connector(
        OWNS,
        name="owns2",
        notes="connector note 2",
        source_role="owner2",
        target_role="things",
        source_card="1",
        target_card="0..*",
    )
    session.update_package(PROBE, name="probe2", notes="probe note")
    session.set_note_text(NOTE, "Random note, edited.")
    assert session.preview().unwritable == []
    session.commit()

    reopened = XmiBackend(xmi).load()
    for (table, key, column), value in {**EXPECTED, **DERIVED}.items():
        assert reopened.get(table, key).values.get(column) == value, (table, key, column)
    changed = {(u.table, u.key, c): new for u in diff(original, reopened).updates for c, (_, new) in u.changes.items()}
    dates = {k: v for k, v in changed.items() if k[2] == "attr_modifieddate"}
    # stamped only on the records the ops stamp: the element, the package (both rows) and the note
    assert dates == {
        ("t_object", ALPHA, "attr_modifieddate"): STAMP,
        ("t_package", PROBE, "attr_modifieddate"): STAMP,
        ("t_object", PROBE, "attr_modifieddate"): STAMP,
        ("t_object", NOTE, "attr_modifieddate"): STAMP,
    }
    assert {k: v for k, v in changed.items() if k not in dates} == {**EXPECTED, **DERIVED}
    assert not diff(original, reopened).inserts and not diff(original, reopened).deletes


def test_preview_warns_stereotype_definition_not_written(xmi):
    """A profile-less stereotype new to the model gets a t_stereotypes row from eaedit (as EA adds one to its
    project). A package export holds no such rows (EA's own has none): the row is accepted and not written, preview
    warns naming it, and the applied stereotype (its t_xref row and Stereotype column) is written."""
    session = _open(xmi)
    session.add_stereotype(ALPHA, "Fresh")
    changes = session.changes()
    assert [i.record.table for i in changes.inserts] == ["t_stereotypes", "t_xref"]
    assert [(u.table, u.key, sorted(u.changes)) for u in changes.updates] == [
        ("t_object", ALPHA, ["attr_modifieddate", "attr_stereotype"])
    ]
    preview = session.preview()
    assert preview.unwritable == []
    assert [(w.code, w.message) for w in preview.warnings if w.code == "xmi-not-written"] == [
        (
            "xmi-not-written",
            "t_stereotypes (Fresh, Class) is not written: "
            "an XMI package export holds no project-level stereotype definitions",
        )
    ]
    # commit warns of it too, as of a provisional exporter
    with pytest.warns(UserWarning, match=r"t_stereotypes \(Fresh, Class\) is not written"):
        session.commit()
    reloaded = XmiBackend(xmi).load()
    assert reloaded.get("t_object", ALPHA).values["attr_stereotype"] == "Fresh"
    assert list(reloaded.records("t_stereotypes")) == []
    assert diff(session.original, reloaded).is_empty()


def test_qea_preview_has_no_unwritable(nafv4_path, qea_copy):
    session = _open(qea_copy(nafv4_path))
    try:
        session.update_element("{308FD88F-3514-4a20-942B-5CF2F35B042F}", name="Message2")
        assert session.preview().unwritable == []
    finally:
        session.backend.close()


@pytest.fixture
def unverified(xmi):
    xmi.write_bytes(xmi.read_bytes().replace(b'exporterID="1628"', b'exporterID="9999"', 1))
    return xmi


def test_unverified_gate_named_with_structural_changes(unverified):
    session = _open(unverified)
    session.create_element(PROBE, "Act", type="Activity")
    reasons = session.preview().unwritable
    assert any("not observed in EA" in r for r in reasons)
    assert any("not verified" in r for r in reasons)


def test_provisional_exporter_warns_in_preview(xmi):
    xmi.write_bytes(xmi.read_bytes().replace(b'exporterID="1628"', b'exporterID="1555"', 1))
    session = _open(xmi)
    session.update_element(ALPHA, name="Alpha2")
    preview = session.preview()
    assert preview.unwritable == []
    assert [w.code for w in preview.warnings] == ["provisional-exporter"]
    assert "EA15 exporter (build 1555) is provisional" in preview.warnings[0].message


def test_second_commit_after_derived_column(xmi):
    """EA derives the target end's label from its role: the baseline after a commit is the file as re-read."""
    session = _open(xmi)
    session.update_connector(OWNS, target_role="things")
    session.commit()
    assert session.original.get("t_connector", OWNS).values["attr_top_end_label"] == "+things"
    session.update_connector(OWNS, target_role="stuff")
    assert session.preview().unwritable == []
    session.commit()
    reloaded = XmiBackend(xmi).load()
    assert reloaded.get("t_connector", OWNS).values["attr_top_end_label"] == "+stuff"
    assert diff(session.original, reloaded).is_empty()
    assert session.changes().is_empty()


def test_unverified_exporter_needs_flag(unverified):
    session = _open(unverified)
    session.update_element(ALPHA, name="Alpha2")
    reasons = session.preview().unwritable
    assert len(reasons) == 1 and "not verified" in reasons[0]
    before = unverified.read_bytes()
    with pytest.raises(XmiPatchError, match="allow_unverified"):
        session.commit()
    assert unverified.read_bytes() == before

    session = _open(unverified, allow_unverified=True)
    session.update_element(ALPHA, name="Alpha2")
    assert session.preview().unwritable == []
    session.commit()
    assert XmiBackend(unverified).load().get("t_object", ALPHA).values["attr_name"] == "Alpha2"


def test_cli_apply_needs_allow_unverified(unverified, tmp_path):
    changes = tmp_path / "changes.yaml"
    op = {"op": "update_element", "at": "2026-11-14 09:30:00", "args": {"el": ALPHA, "name": "Alpha2"}}
    changes.write_text(yaml.safe_dump({"eaedit": 1, "source": "model.xmi", "author": "tester", "ops": [op]}))
    runner = CliRunner()
    refused = runner.invoke(cli, ["apply", str(unverified), str(changes)])
    assert refused.exit_code == 1, refused.output
    assert "allow_unverified" in refused.output or "--allow-unverified" in refused.output
    done = runner.invoke(cli, ["apply", "--allow-unverified", str(unverified), str(changes)])
    assert done.exit_code == 0, done.output
    assert XmiBackend(unverified).load().get("t_object", ALPHA).values["attr_name"] == "Alpha2"


def test_update_attribute_alias_xmi(xmi):
    session = _open(xmi)
    original = session.original
    session.update_attribute(LAST, alias="RA")
    assert session.preview().unwritable == []
    session.commit()
    text = xmi.read_text(encoding="windows-1252")
    start = text.index(LAST)
    assert 'value="RA"' in text[start : start + 4000]
    result = diff(original, _open(xmi).original)
    changed = {(u.table, u.key, c): new for u in result.updates for c, (_, new) in u.changes.items()}
    assert changed == {("t_attribute", LAST, "attr_style"): "RA"}
    assert not result.inserts and not result.deletes


def test_rename_class_and_retype_attribute_to_it(xmi):
    """The classifier's name the type text must agree with is its name after this change set's renames."""
    session = _open(xmi)
    original = session.original
    session.update_element(ZETA, name="Zeta2")
    session.set_classifier(SECOND, ZETA)
    assert session.preview().unwritable == []
    session.commit()
    reopened = XmiBackend(xmi).load()
    attribute = reopened.get("t_attribute", SECOND).values
    assert (attribute["attr_type"], attribute["attr_classifier"]) == ("Zeta2", Ref("t_object", ZETA))
    assert reopened.get("t_object", ZETA).values["attr_name"] == "Zeta2"
    text = xmi.read_text(encoding="windows-1252")
    # every name copy of Zeta is renamed: no name="Zeta" is left
    assert 'name="Zeta"' not in text and 'name="Zeta2"' in text
    start = text.index("EAID_0B8380EF_9ABB_4ba6_B657_27D39107F602")
    assert 'xmi:idref="EAID_2DD717E3_F3B0_46dd_BED5_79FA3C8F30D2"' in text[start : start + 3000]
    result = diff(original, reopened)
    assert not result.inserts and not result.deletes


def test_set_and_delete_tags_commit_on_xmi(tmp_path):
    """Stage 4 tags through a Session: a new element tag and attribute tag (EA's GUIDs from probe 4), a deleted
    tag and a cleared one commit, and the file re-opens with them."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    new_tag, new_attr_tag = "{C012AE52-011B-4a29-B9FE-93B7AEDE48A3}", "{D5E1E7C4-B585-47a2-809B-4311DA78C82E}"
    session = _open(path)
    session.queue_guids([new_tag])
    session.set_tag(ZETA, "newTag", "x")
    session.queue_guids([new_attr_tag])
    session.set_tag(SECOND, "newAttrTag", "1")
    session.delete_tag(ALPHA, "Bplain")
    session.set_tag(ALPHA, "aplain", None)
    assert session.preview().unwritable == []
    session.commit()
    records = XmiBackend(path).load()
    assert records.get("t_objectproperties", new_tag).values["attr_value"] == "x"
    assert records.get("t_attributetag", new_attr_tag).values["attr_elementid"] == Ref("t_attribute", SECOND)
    assert records.get("t_objectproperties", "{C93BFB97-9DA4-4d48-9D9D-B15154930D5D}") is None
    assert records.get("t_objectproperties", "{0627F263-A2A1-4072-9D6C-A347DF902C37}").values.get("attr_value") is None
    text = path.read_text(encoding="cp1252")
    assert '<thecustomprofile:newTag base_Class="EAID_2DD717E3_F3B0_46dd_BED5_79FA3C8F30D2" newTag="x"/>' in text
    assert "thecustomprofile:Bplain" not in text and 'xmi:id="Bplain"' not in text


def test_stereotypes_commit_on_xmi(tmp_path):
    """Stage 4 stereotypes through a Session: an MDG stereotype added to a class and to a package (with the tags the
    catalogue gives them), one of two removed, and a tag on a connector whose export has no valued connector tag
    (``columns`` lists the reader's columns, not only those the export carries)."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    identifier = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"
    session = _open(path)
    session.add_stereotype(ZETA, "NAFv4-Core::DataElement")
    session.add_stereotype(PROBE, "NAFv4-Core::DataModel")
    session.remove_stereotype(identifier, "idlTypedef")
    session.set_tag(OWNS, "connTag", "c")
    assert session.preview().unwritable == []
    session.commit()
    records = XmiBackend(path).load()
    assert records.get("t_object", ZETA).values["attr_stereotype"] == "DataElement"
    assert records.get("t_object", PROBE).values["attr_stereotype"] == "DataModel"
    text = path.read_text(encoding="cp1252")
    assert '<NAFv4-Core:DataElement base_Class="EAID_2DD717E3_F3B0_46dd_BED5_79FA3C8F30D2"/>' in text
    assert '<NAFv4-Core:DataModel base_Package="EAPK_6C2D8279_3CBE_4ff4_9E5E_211D1FE8EF25"/>' in text
    assert 'IDL__idlTypedef base_Class="EAID_EC587696_C9DF_4034_A8AC_17DB9476DDA3"' not in text
    assert (
        '<thecustomprofile:connTag base_Association="EAID_E3F34CDC_6714_48d4_A59B_6458D41189BC" connTag="c"/>' in text
    )


def test_attributes_commit_on_xmi(tmp_path):
    """Stage 4 attributes through a Session: new attributes typed by a primitive, by a class and by a new primitive
    (EA's GUIDs from probe 4), a deleted attribute with a tag, and a reorder commit, and the file re-opens with
    them."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    limit = "{84F30D97-157E-44a5-A3BB-5996D97693A6}"
    added_int, added_class = "{3995BBE2-4EF3-42a9-93A2-F92DDFD1A1BF}", "{D4530F76-F8F4-460f-8451-42C1101BEAE9}"
    added_new_prim = "{99AA4EB8-1E27-4b32-B32A-9D3D2FDED1AF}"
    session = _open(path)
    session.add_attribute(ZETA, "added_int", type="int", lower="0", notes="attr note", guid=added_int)
    session.add_attribute(ZETA, "added_class", type=ALPHA, guid=added_class)
    session.add_attribute(ZETA, "added_new_prim", type="float", guid=added_new_prim)
    session.delete_attribute(limit)
    session.move_attribute(LAST, 1)
    assert session.preview().unwritable == []
    session.commit()
    records = XmiBackend(path).load()
    assert records.get("t_attribute", added_class).values["attr_classifier"] == Ref("t_object", ALPHA)
    assert records.get("t_attribute", added_new_prim).values["attr_type"] == "float"
    assert records.get("t_attribute", limit) is None
    assert [records.get("t_attribute", g).values["attr_pos"] for g in (SECOND, LAST)] == [0, 1]
    text = path.read_text(encoding="cp1252")
    assert text.count('xmi:id="EAJava_float"') == 1
    assert 'base_Property="EAID_84F30D97_157E_44a5_A3BB_5996D97693A6"' not in text


def test_connectors_commit_on_xmi(tmp_path):
    """Stage 4 connectors through a Session: a new association with eaedit's defaults (a navigable target end, held
    by the source class in UML), a deleted self-association and a reconnected target commit, and the file re-opens
    with them."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    links, node_self = "{8DDC7CF1-005B-4c4f-958C-91F4DAF4B828}", "{73C21C82-3D34-46f5-A7E4-4130E050BE84}"
    node_id, name = "{8A0299CF-0289-42f6-984A-BCD72B6581B9}", "{C80FCE8A-8284-4170-8861-36ECC06D8915}"
    session = _open(path)
    session.connect(ZETA, ALPHA, type="Association", name="links", guid=links)
    session.delete_connector(node_self)
    session.reconnect(node_id, target=name)
    assert session.preview().unwritable == []
    session.commit()
    records = XmiBackend(path).load()
    new = records.get("t_connector", links).values
    assert new["attr_start_object_id"] == Ref("t_object", ZETA) and new["attr_destisnavigable"] == 1
    assert records.get("t_connector", node_self) is None
    assert records.get("t_connector", node_id).values["attr_end_object_id"] == Ref("t_object", name)
    text = path.read_text(encoding="cp1252")
    assert 'xmi:id="EAID_dstDC7CF1_005B_4c4f_958C_91F4DAF4B828"' in text  # the navigable end, in Zeta
    assert "EAID_73C21C82_3D34_46f5_A7E4_4130E050BE84" not in text


FRESH = "{32E9D5EA-185B-43ec-9465-F08A6C63E14B}"
FRESH_ENUM = "{AAFF0628-B561-4118-A477-5619E8B297D3}"
FRESH_PKG = "{967F9088-2ECC-489f-9264-0AFDDC6B9856}"
IN_FRESH = "{F72D9280-CF1B-486c-811F-37B5C9C54612}"
DATA_PKG = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}"


def test_create_elements_and_packages_commit_on_xmi(tmp_path):
    """Stage 4 elements through a Session (EA's GUIDs from probe 4): a class created with an MDG stereotype, an
    attribute, a tag and an association in one commit (all built inside the new class), an enumeration with an
    untyped literal, a package with a class, and an element created and deleted again (no change)."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    session = _open(path)
    session.create_element(PROBE, "Fresh", stereotype="NAFv4-Core::DataElement", notes="fresh note", guid=FRESH)
    session.add_attribute(FRESH, "count", type="int")
    session.set_tag(FRESH, "k", "v")
    session.connect(FRESH, ALPHA, type="Association", name="links")
    session.create_element(PROBE, "FreshEnum", type="Enumeration", guid=FRESH_ENUM)
    session.add_attribute(FRESH_ENUM, "LIT_A")
    session.create_package(PROBE, "fresh_pkg", guid=FRESH_PKG)
    session.create_element(FRESH_PKG, "InFresh", guid=IN_FRESH)
    gone = session.create_element(PROBE, "Gone")
    session.delete_element(gone.guid)
    assert session.preview().unwritable == []
    session.commit()
    records = XmiBackend(path).load()
    fresh = records.get("t_object", FRESH).values
    assert fresh["attr_stereotype"] == "DataElement" and fresh["attr_note"] == "fresh note"
    attributes = {r.values["attr_name"]: r.values for r in records.records("t_attribute")}
    assert attributes["count"]["attr_object_id"] == Ref("t_object", FRESH)
    assert attributes["LIT_A"]["attr_classifier"] == "0" and attributes["LIT_A"].get("attr_type") is None
    assert records.get("t_object", IN_FRESH).values["attr_package_id"] == Ref("t_package", FRESH_PKG)
    assert records.get("t_package", FRESH_PKG).values["attr_parent_id"] == Ref("t_package", PROBE)
    assert not [r for r in records.records("t_object") if r.values.get("attr_name") == "Gone"]
    text = path.read_text(encoding="cp1252")
    assert '<NAFv4-Core:DataElement base_Class="EAID_32E9D5EA_185B_43ec_9465_F08A6C63E14B"/>' in text
    assert '<thecustomprofile:k base_Class="EAID_32E9D5EA_185B_43ec_9465_F08A6C63E14B" k="v"/>' in text


def test_create_then_delete_element_is_no_change_on_xmi(tmp_path):
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    session = _open(path)
    created = session.create_element(PROBE, "Gone")
    session.delete_element(created.guid)
    assert session.changes().is_empty()
    session.commit()
    assert path.read_bytes() == (DATA / "nafv4-probe4-before.xmi").read_bytes()


def test_delete_and_move_elements_and_packages_commit_on_xmi(tmp_path):
    """Stage 4 deletes and moves through a Session: delete_element of Children (with its association, diagram object
    and the Part typed by it), move_element of REQ-1 and move_package of mover to data, and delete_package(doomed,
    recursive=True)."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    children, part = "{FE6E7731-F42B-46db-AFFC-CBDD49D38C53}", "{E0978C47-CD85-479b-87B5-55693D91EB09}"
    req, mover = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}", "{921CAE5B-D59B-462f-96A2-56441F73D83B}"
    doomed, doomed_class = "{786F91D1-915C-4c33-B799-0EFD78C1E04E}", "{DEEFB965-685A-48bf-A6A4-5A722CD33027}"
    session = _open(path)
    session.delete_element(children)
    session.move_element(req, DATA_PKG)
    session.move_package(mover, DATA_PKG)
    session.delete_package(doomed, recursive=True)
    assert session.preview().unwritable == []
    session.commit()
    records = XmiBackend(path).load()
    for table, key in (("t_object", children), ("t_object", doomed), ("t_package", doomed), ("t_object", doomed_class)):
        assert records.get(table, key) is None
    assert records.get("t_object", part).values.get("attr_pdata1") is None
    assert records.get("t_object", req).values["attr_package_id"] == Ref("t_package", DATA_PKG)
    assert records.get("t_package", mover).values["attr_parent_id"] == Ref("t_package", DATA_PKG)
    assert records.get("t_object", mover).values["attr_package_id"] == Ref("t_package", DATA_PKG)
    text = path.read_text(encoding="cp1252")
    assert "EAID_FE6E7731_F42B_46db_AFFC_CBDD49D38C53" not in text
    assert "DoomedClass" not in text


def _walk_create_element(session):
    session.create_element(PROBE, "Walked", guid=FRESH)


def _walk_add_attribute(session):
    session.add_attribute(ZETA, "walked_attr", type="int", guid=IN_FRESH)


def _walk_connect(session):
    session.connect(ZETA, ALPHA, type="Association", name="walks", guid=FRESH)


def _walk_set_tag(session):
    session.set_tag(ZETA, "walkTag", "x")


def _walk_delete_tag(session):
    session.delete_tag(ALPHA, "Bplain")


def _walk_add_stereotype(session):
    session.add_stereotype(ZETA, "NAFv4-Core::DataElement")


def _walk_remove_stereotype(session):
    session.remove_stereotype("{EC587696-C9DF-4034-A8AC-17DB9476DDA3}", "idlTypedef")


def _walk_move_element(session):
    session.move_element("{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}", DATA_PKG)


def _walk_move_package(session):
    session.move_package("{921CAE5B-D59B-462f-96A2-56441F73D83B}", DATA_PKG)


def _walk_reconnect(session):
    session.reconnect("{8A0299CF-0289-42f6-984A-BCD72B6581B9}", target="{C80FCE8A-8284-4170-8861-36ECC06D8915}")


def _walk_move_attribute(session):
    session.move_attribute("{031D90C7-5FAB-45c1-8CB7-061234790BB3}", 1)


def _walk_delete_element(session):
    session.delete_element("{FE6E7731-F42B-46db-AFFC-CBDD49D38C53}")


def _walk_delete_package(session):
    session.delete_package("{786F91D1-915C-4c33-B799-0EFD78C1E04E}", recursive=True)


def _walk_delete_attribute(session):
    session.delete_attribute("{84F30D97-157E-44a5-A3BB-5996D97693A6}")


def _walk_delete_connector(session):
    session.delete_connector("{73C21C82-3D34-46f5-A7E4-4130E050BE84}")


_WALK = [
    _walk_create_element,
    _walk_add_attribute,
    _walk_connect,
    _walk_set_tag,
    _walk_delete_tag,
    _walk_add_stereotype,
    _walk_remove_stereotype,
    _walk_move_element,
    _walk_move_package,
    _walk_reconnect,
    _walk_move_attribute,
    _walk_delete_element,
    _walk_delete_package,
    _walk_delete_attribute,
    _walk_delete_connector,
]


def test_every_structural_op_commits_on_xmi(tmp_path):
    """Each structural operation, alone on a fresh copy of the probe 4 export, commits; the file re-opens, and its
    records differ from the original by what the session staged. (``link_note`` is not here: it needs the note on
    a diagram, and diagrams are not read from XMI yet, so a Session refuses it.)"""
    before = DATA / "nafv4-probe4-before.xmi"
    for n, walk in enumerate(_WALK):
        path = tmp_path / f"walk{n}.xmi"
        shutil.copyfile(before, path)
        session = _open(path)
        walk(session)
        staged = session.changes()
        assert not staged.is_empty(), walk.__name__
        assert session.preview().unwritable == [], walk.__name__
        session.commit()
        assert path.read_bytes() != before.read_bytes(), walk.__name__
        reopened = _open(path)
        assert reopened.backend.load() is not None
        delta = diff(session.original, XmiBackend(path).load())
        assert delta.is_empty(), (walk.__name__, delta)
        again = diff(XmiBackend(before).load(), XmiBackend(path).load())
        assert len(again.inserts) == len(staged.inserts), walk.__name__
        assert len(again.deletes) == len(staged.deletes), walk.__name__


def test_preview_names_refused_structural_change(tmp_path):
    """An Activity element is not a kind EA was observed writing (R7): preview names it, and commit writes nothing."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    session = _open(path)
    session.create_element(PROBE, "Act", type="Activity")
    unwritable = session.preview().unwritable
    assert len(unwritable) == 1 and "Activity" in unwritable[0] and "not observed in EA" in unwritable[0], unwritable
    with pytest.raises(XmiPatchError, match="not observed in EA"):
        session.commit()
    assert path.read_bytes() == (DATA / "nafv4-probe4-before.xmi").read_bytes()


MID = "{06207E99-C2A1-4789-B474-745918A41194}"  # class Mid in probe
MOVER = "{921CAE5B-D59B-462f-96A2-56441F73D83B}"  # package mover in probe, holding Moved
MOVED = "{252E59A4-B6FF-46e5-92AD-CCF2C5692FA5}"
NAME_CLASS = "{C80FCE8A-8284-4170-8861-36ECC06D8915}"  # class Name in package types
STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"  # class Store in package data


def _probe4(tmp_path, name="model.xmi"):
    path = tmp_path / name
    shutil.copyfile(DATA / "nafv4-probe4-before.xmi", path)
    return path


def _commit(session, path):
    """Commit and check the file re-reads as the session's baseline; the UML package each id sits in after it."""
    assert session.preview().unwritable == []
    session.commit()
    assert diff(session.original, XmiBackend(path).load()).is_empty()
    return index_document(open_xmi(path))


def _eaid(guid, package=False):
    return ("EAPK_" if package else "EAID_") + guid.strip("{}").replace("-", "_")


def test_association_follows_its_moved_target_when_its_source_is_reconnected(tmp_path):
    """An association sits in its target's package: Zeta moved to data with owns reconnected from Alpha to Mid in
    one commit, owns goes to data with Zeta."""
    path = _probe4(tmp_path)
    session = _open(path)
    session.move_element(ZETA, DATA_PKG)
    session.reconnect(OWNS, source=MID)
    index = _commit(session, path)
    assert index.uml_package_of[_eaid(OWNS)] == _eaid(DATA_PKG, package=True)


def test_dependency_follows_its_moved_source_when_its_target_is_reconnected(tmp_path):
    """A dependency sits in its source's package: Alpha moved to data with its dependency reconnected to Mid, the
    dependency goes to data with Alpha. Then reconnecting both its ends (to Store in data and Name in types)
    retypes them and keeps it in Store's package."""
    path = _probe4(tmp_path)
    session = _open(path)
    dependency = session.connect(ALPHA, ZETA, type="Dependency", name="dep").guid
    _commit(session, path)
    session = _open(path)
    session.move_element(ALPHA, DATA_PKG)
    session.reconnect(dependency, target=MID)
    index = _commit(session, path)
    assert index.uml_package_of[_eaid(dependency)] == _eaid(DATA_PKG, package=True)
    session = _open(path)
    session.reconnect(dependency, source=STORE, target=NAME_CLASS)
    index = _commit(session, path)
    assert index.uml_package_of[_eaid(dependency)] == index.uml_package_of[_eaid(STORE)]
    values = XmiBackend(path).load().get("t_connector", dependency).values
    assert values["attr_start_object_id"] == Ref("t_object", STORE)
    assert values["attr_end_object_id"] == Ref("t_object", NAME_CLASS)
    text = path.read_text(encoding="cp1252")
    assert f'supplier="{_eaid(NAME_CLASS)}" client="{_eaid(STORE)}"' in text


def _package_name(path, guid):
    doc = open_xmi(path)
    index = index_document(doc)
    extended = [t for t in doc.tags if t.parent == index.ext_elements[_eaid(guid)] and t.name == "extendedProperties"]
    span = extended[0].attrs["package_name"]
    return doc.text[span.start : span.end]


def test_rename_package_and_move_element_out_of_it(tmp_path):
    """probe renamed and Zeta moved out of it in one commit: the move writes Zeta's package_name (data), the rename
    every other element's in probe."""
    path = _probe4(tmp_path)
    session = _open(path)
    session.update_package(PROBE, name="probe2")
    session.move_element(ZETA, DATA_PKG)
    _commit(session, path)
    records = XmiBackend(path).load()
    assert records.get("t_package", PROBE).values["attr_name"] == "probe2"
    assert records.get("t_object", ZETA).values["attr_package_id"] == Ref("t_package", DATA_PKG)
    assert _package_name(path, ZETA) == "data"
    assert _package_name(path, ALPHA) == "probe2"


def test_rename_package_and_move_element_into_it(tmp_path):
    """data renamed and Zeta moved into it in one commit: Zeta's package_name is data's new name."""
    path = _probe4(tmp_path)
    session = _open(path)
    session.update_package(DATA_PKG, name="data2")
    session.move_element(ZETA, DATA_PKG)
    _commit(session, path)
    assert _package_name(path, ZETA) == "data2"
    assert _package_name(path, STORE) == "data2"


def test_delete_package_after_moving_its_contents_out(tmp_path):
    """Moved taken out of mover, then mover deleted: mover's contents are judged as the change set leaves them."""
    path = _probe4(tmp_path)
    session = _open(path)
    session.move_element(MOVED, PROBE)
    session.delete_package(MOVER)
    _commit(session, path)
    records = XmiBackend(path).load()
    assert records.get("t_package", MOVER) is None
    assert records.get("t_object", MOVED).values["attr_package_id"] == Ref("t_package", PROBE)


def test_delete_element_after_reconnecting_its_connector_away(tmp_path):
    """owns reconnected from Zeta to Mid, then Zeta deleted: owns no longer links Zeta and stays."""
    path = _probe4(tmp_path)
    session = _open(path)
    session.reconnect(OWNS, target=MID)
    session.delete_element(ZETA)
    _commit(session, path)
    records = XmiBackend(path).load()
    assert records.get("t_object", ZETA) is None
    assert records.get("t_connector", OWNS).values["attr_end_object_id"] == Ref("t_object", MID)


def test_new_association_with_tag_and_stereotype_in_one_commit(tmp_path):
    path = _probe4(tmp_path)
    session = _open(path)
    connector = session.connect(ALPHA, ZETA, type="Association", name="tagged").guid
    session.set_tag(connector, "ct", "v")
    session.add_stereotype(connector, "union")
    _commit(session, path)
    records = XmiBackend(path).load()
    assert records.get("t_connector", connector).values["attr_stereotype"] == "union"
    tags = [t.values for t in records.records("t_connectortag") if t.values["attr_elementid"].key == connector]
    assert [(t["attr_property"], t["attr_value"]) for t in tags] == [("ct", "v")]
    text = path.read_text(encoding="cp1252")
    assert f'<thecustomprofile:ct base_Association="{_eaid(connector)}" ct="v"/>' in text
    assert f'<thecustomprofile:union base_Association="{_eaid(connector)}"/>' in text


def test_valued_tag_on_new_enumeration_refused(tmp_path):
    """No export shows the profile application of a tag on an Enumeration: a valued one is refused naming it; a
    valueless one (no profile application) is written."""
    path = _probe4(tmp_path)
    session = _open(path)
    enum = session.create_element(PROBE, "E", type="Enumeration").guid
    session.set_tag(enum, "valued", "v")
    (reason,) = session.preview().unwritable
    assert f"Enumeration t_object {enum}" in reason and "not evidenced" in reason
    session = _open(path)
    enum = session.create_element(PROBE, "E", type="Enumeration").guid
    session.set_tag(enum, "valueless", "")
    _commit(session, path)


# Stage 5: diagrams on an XMI export (probe 5)

CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"
OWNER = "{C087BDCE-0F76-4480-91A6-86193BF57ECA}"  # class in probe owning diagram ownerDiag
OWNER_DIAG = "{93B26D54-30A5-4bc9-8E74-DD168B66810D}"
DDOOMED = "{D99D3470-6307-437f-B9BF-BBCA5B960579}"  # package in probe with class Gone and diagram ddoomedDiag
DPKG = "{44EFCE29-2B19-427c-9116-4A3B561F1095}"  # package in probe with class InD and diagram dpkgDiag
DATA_NOTE = "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}"  # Note in data, on diagram measurement


def _probe5(tmp_path, name="model.xmi"):
    path = tmp_path / name
    shutil.copyfile(DATA / "nafv4-probe5-before.xmi", path)
    return path


def test_create_diagram_commits_on_xmi(tmp_path):
    """create_diagram writes PDATA and a "diagram properties" t_xref row the XMI cannot hold as such: PDATA's keys go
    into style1, and the t_xref row is accepted and not written, with an xmi-not-written warning."""
    path = _probe5(tmp_path)
    session = _open(path)
    guid = session.create_diagram(PROBE, "fresh", type="Logical").guid
    owned = session.create_diagram(ALPHA, "alphaOwned", type="Logical").guid
    preview = session.preview()
    assert preview.unwritable == []
    assert [w.code for w in preview.warnings].count("xmi-not-written") == 2
    with pytest.warns(UserWarning, match="diagram properties"):
        session.commit()
    records = XmiBackend(path).load()
    assert records.get("t_diagram", guid).values["attr_name"] == "fresh"
    assert records.get("t_diagram", owned).values["attr_parentid"] == Ref("t_object", ALPHA)
    assert not [r for r in records.records("t_xref") if r.values.get("attr_client") in (guid, owned)]


def test_note_on_diagram_commits_on_xmi(tmp_path):
    path = _probe5(tmp_path)
    session = _open(path)
    note = session.add_note(CANVAS, "a note").guid
    session.link_note(note, ALPHA)
    _commit(session, path)
    records = XmiBackend(path).load()
    assert records.get("t_object", note).values["attr_note"] == "a note"
    (link,) = [
        r
        for r in records.records("t_connector")
        if r.values.get("attr_connector_type") == "NoteLink"
        and Ref("t_object", note) in (r.values["attr_start_object_id"], r.values["attr_end_object_id"])
    ]
    shown = {r.values["attr_connectorid"] for r in records.records("t_diagramlinks")}
    assert Ref("t_connector", link.key) in shown


def test_diagram_owners_commit_on_xmi(tmp_path):
    """delete_element of a class owning a diagram, delete_package of a package holding one, move_package of another
    and delete_element of a lone Note each commit (D12, D13, S4)."""
    for n, walk in enumerate(
        [
            lambda s: s.delete_element(OWNER),
            lambda s: s.delete_package(DDOOMED, recursive=True),
            lambda s: s.move_package(DPKG, DATA_PKG),
            lambda s: s.delete_element(DATA_NOTE),
        ]
    ):
        path = _probe5(tmp_path, f"walk{n}.xmi")
        session = _open(path)
        walk(session)
        _commit(session, path)
    assert XmiBackend(tmp_path / "walk0.xmi").load().get("t_diagram", OWNER_DIAG) is None


def test_move_element_owning_diagram_refused_on_xmi(tmp_path):
    path = _probe5(tmp_path)
    session = _open(path)
    session.move_element(OWNER, DATA_PKG)
    unwritable = session.preview().unwritable
    assert any("owns diagrams" in r and "not observed in EA (R4)" in r for r in unwritable), unwritable


def test_diagram_walk_on_xmi(tmp_path):
    """Every diagram op on one XMI file, each committed by its own session and the file re-opened for the next: a new
    diagram, elements placed on it, a Note linked to one, an element moved, a link hidden, the diagram renamed, an
    element removed and the diagram deleted."""
    path = _probe5(tmp_path)
    found = {}

    def step(op, at=FIXED):
        session = Session.open(path, clock=lambda: at)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # create_diagram's "diagram properties" t_xref is not written
            result = op(session)
            _commit(session, path)
        return result

    found["diagram"] = step(lambda s: s.create_diagram(PROBE, "walk", type="Logical").guid)
    diagram = found["diagram"]
    step(lambda s: s.place(diagram, ALPHA, rect=(50, 50, 170, 120)))
    step(lambda s: s.place(diagram, ZETA, rect=(250, 50, 370, 120)))  # owns Alpha -> Zeta is shown with it
    found["note"] = step(lambda s: s.add_note(diagram, "walk note", rect=(50, 200, 200, 260)).guid)
    found["link"] = step(lambda s: s.link_note(found["note"], ALPHA).guid)
    step(lambda s: s.set_bounds(diagram, ALPHA, (80, 60, 230, 140)))
    step(lambda s: s.hide_connector(diagram, OWNS))
    later = datetime(2026, 11, 15, 10, 0, 0)
    step(lambda s: s.update_diagram(diagram, name="walk2", notes="walk notes"), at=later)  # stamps ModifiedDate
    records = XmiBackend(path).load()
    shown = {
        r.values["attr_object_id"].key: r.values
        for r in records.records("t_diagramobjects")
        if r.values["attr_diagram_id"] == Ref("t_diagram", diagram)
    }
    assert set(shown) == {ALPHA, ZETA, found["note"]}
    assert (shown[ALPHA]["attr_rectleft"], shown[ALPHA]["attr_recttop"]) == (80, -60)
    links = {
        r.values["attr_connectorid"].key: r.values
        for r in records.records("t_diagramlinks")
        if r.values["attr_diagramid"] == Ref("t_diagram", diagram)
    }
    assert set(links) == {OWNS, found["link"]} and links[OWNS]["attr_hidden"] == 1
    renamed = records.get("t_diagram", diagram).values
    assert (renamed["attr_name"], renamed["attr_notes"], renamed["attr_modifieddate"]) == (
        "walk2",
        "walk notes",
        "2026-11-15 10:00:00",
    )
    step(lambda s: s.remove_from_diagram(diagram, ZETA))  # owns goes with it
    records = XmiBackend(path).load()
    assert records.get("t_diagramlinks", (Ref("t_diagram", diagram), Ref("t_connector", OWNS))) is None
    step(lambda s: s.delete_diagram(diagram))  # the Note shown only there goes with it
    records = XmiBackend(path).load()
    assert records.get("t_diagram", diagram) is None and records.get("t_object", found["note"]) is None
    assert records.get("t_connector", found["link"]) is None


def test_note_on_connector_refused_on_xmi(tmp_path):
    """link_note to a connector stores the link in the Note's PDATA4 only; how EA exports that is not observed, so
    preview names it (rather than the commit's re-read failing)."""
    path = _probe5(tmp_path)
    session = _open(path)
    note = session.add_note(CANVAS, "on dep").guid
    session.link_note(note, "{02798484-F527-4a81-85D0-06A185EB58DD}")  # dep, shown on canvas
    unwritable = session.preview().unwritable
    assert any(note in r and "attr_pdata4" in r and "not observed" in r for r in unwritable), unwritable


def _diagram_named(session, name):
    (record,) = [r for r in session.working.records("t_diagram") if r.values.get("attr_name") == name]
    return record.key


@pytest.mark.parametrize("placed", [[ALPHA, ZETA, MID], [MID, ALPHA, ZETA], [ZETA, MID, ALPHA]])
def test_objects_placed_together_stack_in_placing_order_on_xmi(tmp_path, placed):
    """Objects placed in one commit all get Sequence 1: the tie goes by Instance_ID, newest in front (R3), so they
    stack in the order they were placed (the last placed in front), whatever their random DUIDs."""
    path = _probe5(tmp_path)
    session = _open(path)
    diagram = _diagram_named(session, "dpkgDiag")
    for i, element in enumerate(placed):
        session.place(diagram, element, rect=(1000 + 200 * i, 50, 1100 + 200 * i, 120))
    _commit(session, path)
    ref = Ref("t_diagram", diagram)
    rows = [r for r in XmiBackend(path).load().records("t_diagramobjects") if r.values["attr_diagram_id"] == ref]
    front = [r.values["attr_object_id"].key for r in sorted(rows, key=lambda r: r.values["attr_sequence"])]
    assert front[:3] == placed[::-1]


def test_structural_edits_commit_on_export_without_diagrams(tmp_path):
    """An export without the EXT diagrams section (none to place among or renumber): a stage 4 delete and a move
    commit and verify, and the file still has no diagrams."""
    data = (DATA / "nafv4-probe5-before.xmi").read_bytes()
    start, end = data.index(b"\t\t<diagrams>"), data.index(b"</diagrams>") + len(b"</diagrams>\n")
    path = tmp_path / "nodiagrams.xmi"
    path.write_bytes(data[:start] + data[end:])
    session = _open(path)
    assert list(session.working.records("t_diagram")) == []
    session.delete_element(OWNER)
    session.move_element("{9C5D33CB-BE08-4b54-835F-039879E88170}", DATA_PKG)  # Target, end of association toTarget
    with pytest.warns(UserWarning, match="this export has no diagrams"):
        _commit(session, path)
    records = XmiBackend(path).load()
    assert records.get("t_object", OWNER) is None
    assert records.get("t_object", "{9C5D33CB-BE08-4b54-835F-039879E88170}").values["attr_package_id"] == Ref(
        "t_package", DATA_PKG
    )
    assert b"<diagrams>" not in path.read_bytes()


TIME = "{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}"  # class Time in the xmi-formats exports, note 'ISO timestamp'


def test_no_diagrams_export_warns_in_preview(xmi_format):
    session = _open(xmi_format("t11-nodiagrams"))
    session.update_element(TIME, notes="ISO 8601 timestamp")
    preview = session.preview()
    assert preview.unwritable == []
    assert [w.code for w in preview.warnings] == ["xmi-format"]
    assert preview.warnings[0].message.startswith("this export has no diagrams")


def test_lossy_format_commit_refused(xmi_format):
    path = xmi_format("t12-uml211")
    before = path.read_bytes()
    session = _open(path)
    session.update_element(TIME, notes="ISO 8601 timestamp")
    preview = session.preview()
    assert any("edits are refused" in r for r in preview.unwritable)
    assert [w.code for w in preview.warnings] == ["xmi-format"]
    assert "XMI 2.1 with UML 2.1.1" in preview.warnings[0].message
    with pytest.raises(XmiPatchError, match="edits are refused"):
        session.commit()
    assert path.read_bytes() == before


def test_genlinks_edit_is_refused_on_xmi(xmi):
    """EA's XMI export holds a typedef's base (``genlinks``) but eaedit does not write it there: the operation refuses
    it, rather than leaving a change no commit can write."""
    identifier = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"  # typedef Identifier, genlinks Parent=string;
    session = _open(xmi)
    with pytest.raises(InvalidOperationError, match="genlinks.*not editable in an XMI export"):
        session.update_element(identifier, genlinks="Parent=long;")
    assert session.log == [] and session.changes().is_empty()
    session.update_element(identifier, notes="still editable")  # other fields are
    assert session.preview().unwritable == []


PROBE_PACKAGE = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}"
STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"


def _text_plan(session, text):
    parsed = parse(text, profile_for(session))
    assert parsed.errors == [], parsed.errors
    result = plan(session, "package", PROBE_PACKAGE, parsed.model)
    assert result.errors == [] and not result.conflicts
    return result


def test_new_typedef_with_a_base_commits_on_xmi(xmi):
    """A typedef created in the session gets its genlinks in its new-element fragment: only an element the file
    already has refuses a genlinks edit."""
    session = _open(xmi, focus=[], policy="off")
    result = _text_plan(session, render_package(session, PROBE_PACKAGE) + "\nNewTd = string\n")
    assert any(op["op"] == "update_element" and "genlinks" in op["args"] for i in result.items for op in i.ops)
    session.run("batch", ops=batch_ops(result.items))
    assert session.preview().unwritable == []
    session.commit()
    [new] = [r for r in XmiBackend(xmi).load().records("t_object") if r.values.get("attr_name") == "NewTd"]
    assert new.values["attr_genlinks"] == "Parent=string;"


@pytest.fixture
def typed_parameter(tmp_path):
    """The probe with operation compute's parameter x typed by Store (EA's form of a class-typed parameter)."""
    path = tmp_path / "model.xmi"
    path.write_bytes(
        XMI.read_bytes()
        .replace(
            b'name="x" direction="in" isStream="false" isException="false" isOrdered="false" isUnique="true"'
            b' type="EAJava_double"',
            b'name="x" direction="in" isStream="false" isException="false" isOrdered="false" isUnique="true"'
            b' type="EAID_5C0D4783_4C92_4259_913B_A97DD9F3C93C"',
            1,
        )
        .replace(
            b'<properties pos="0" type="double" const="false" ea_guid="{6639AC97-0E56-48a4-9645-DC41EC104B6C}"/>',
            b'<properties pos="0" type="Store" const="false" ea_guid="{6639AC97-0E56-48a4-9645-DC41EC104B6C}"/>',
            1,
        )
    )
    return path


def test_rename_does_not_follow_into_operations_on_xmi(typed_parameter):
    """Operation and parameter types are not writable in an XMI export: the rename follow-on leaves them, says so,
    and the rename commits."""
    # the text plan counts no operation for the rename
    session = _open(typed_parameter, focus=[], policy="off")
    text = render_package(session, PROBE_PACKAGE).replace("class Store(", "class Store2(")
    (rename,) = [i for i in _text_plan(session, text).items if i.kind == "rename"]
    assert rename.summary == "~ rename Store → Store2"
    session = _open(typed_parameter, focus=[], policy="off")
    assert session.follow_ons == 3
    [x] = [r for r in session.working.records("t_operationparams") if r.values.get("attr_name") == "x"]
    assert (x.values["attr_classifier"], x.values["attr_type"]) == (Ref("t_object", STORE), "Store")
    result = session.update_element(STORE, name="Store2")
    [warning] = [w for w in result.warnings if w.code == "type-not-followed"]
    assert warning.message == ("operation types are not writable in this XMI export; 'compute(x)' still names 'Store'")
    assert session.working.get("t_operationparams", x.key).values["attr_type"] == x.values["attr_type"]
    assert session.preview().unwritable == []
    session.commit()
    assert XmiBackend(typed_parameter).load().get("t_object", STORE).values["attr_name"] == "Store2"


@pytest.fixture
def core_xmi(tmp_path):
    path = tmp_path / "core.xmi"
    shutil.copyfile(DATA / "nafv4-core.xmi", path)
    return path


def _float_class(session):
    """A class ``float`` new in the session, in TemperatureMeasurement's package (its base is ``Parent=float;``)."""
    [typedef] = [
        r for r in session.working.records("t_object") if r.values.get("attr_name") == "TemperatureMeasurement"
    ]
    package = guid_of(session.working.resolve(typedef.values["attr_package_id"]))
    session.run("create_element", package=package, name="float", type="Class")
    return typedef, package


def test_text_rename_leaves_xmi_typedef_bases(core_xmi):
    """A typedef base in the XMI export is not writable: the text view's rename follow-on leaves it, with a plan
    warning, and the rename applies."""
    session = _open(core_xmi, focus=[], policy="off")
    typedef, package = _float_class(session)
    text = render_package(session, package)
    renamed = "\n".join("class float2:" if line == "class float:" else line for line in text.splitlines())
    parsed = parse(renamed, profile_for(session))
    assert parsed.errors == []
    result = plan(session, "package", package, parsed.model)
    assert result.errors == [] and not result.conflicts
    assert [i.summary for i in result.items] == ["~ rename float → float2"]
    assert [w.message for w in result.warnings] == [
        "typedef base 'float' of TemperatureMeasurement is not writable in this XMI export; it keeps the old name"
    ]
    session.run("batch", ops=batch_ops(result.items))
    assert session.working.get("t_object", typedef.key).values["attr_genlinks"] == typedef.values["attr_genlinks"]
    assert "Parent=float;" in typedef.values["attr_genlinks"]
    assert session.preview().unwritable == []


def test_text_typedef_base_edit_on_xmi_row_is_a_plan_error(core_xmi):
    """A typedef base typed in the text for a typedef the XMI export has is an error at that line, not a refusal at
    apply."""
    session = _open(core_xmi, focus=[], policy="off")
    [typedef] = [
        r for r in session.working.records("t_object") if r.values.get("attr_name") == "TemperatureMeasurement"
    ]
    package = guid_of(session.working.resolve(typedef.values["attr_package_id"]))
    text = render_package(session, package)
    lines = text.splitlines()
    [line] = [n for n, s in enumerate(lines, 1) if s.startswith("TemperatureMeasurement = ")]
    lines[line - 1] = lines[line - 1].replace("float", "double")
    parsed = parse("\n".join(lines), profile_for(session))
    assert parsed.errors == []
    result = plan(session, "package", package, parsed.model)
    assert [(e.line, e.message) for e in result.errors] == [
        (
            line,
            "TemperatureMeasurement: a typedef's base is not writable in this XMI export: edit it in the repository"
            " (.qea) or in EA",
        )
    ]


def test_create_message_is_refused_at_review_on_xmi(tmp_path):
    """An XMI export has no edge columns: create_message writes only the columns the model has, so it is staged and
    the preview names it (a Sequence connector is not observed in EA's export); commit writes nothing."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    session = _open(path)
    p6, asset1, asset2 = (
        "{EB2441A2-EE65-42fe-A5FD-350317D3216F}",
        "{787820BD-43DC-424c-81C3-BA7A076C417C}",
        "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}",
    )
    guid = session.create_message(p6, asset1, asset2).guid
    unwritable = session.preview().unwritable
    assert any(guid in r and "Sequence" in r and "not observed in EA" in r for r in unwritable), unwritable
    with pytest.raises(XmiPatchError, match="not observed in EA"):
        session.commit()
    assert path.read_bytes() == (DATA / "nafv4-model.xmi").read_bytes()


def test_sequence_operation_binding_is_refused_on_xmi(tmp_path):
    """Binding a message to an operation writes operation tags an XMI export's reader does not read: refused up
    front, nothing staged."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    session = _open(path)
    message = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"  # Message1 on p6
    with pytest.raises(InvalidOperationError, match="not offered in an XMI export"):
        session.set_message_operation(message, "anything")
    with pytest.raises(InvalidOperationError, match="not bound to an operation"):
        session.set_message_arguments(message, arguments="1")
    assert session.log == []


def test_class_lifelines_are_refused_on_xmi(tmp_path):
    """An XMI export's elements have no classifier columns: a lifeline from a class is refused up front."""
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    session = _open(path)
    p6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
    cls = next(r for r in session.working.records("t_object") if r.values.get("attr_object_type") == "Class")
    for op in (session.place_lifeline, session.create_instance_lifeline):
        with pytest.raises(InvalidOperationError, match="not offered in an XMI export"):
            op(p6, guid_of(cls))
    assert session.log == []
