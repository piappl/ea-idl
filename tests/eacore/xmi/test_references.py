"""The reference check after a write (``eacore.xmi.references``): what the re-read of records cannot see."""

import shutil
from collections import Counter
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError
from eacore.changes import ChangeSet, Delete, Insert
from eacore.records import Record, Ref
from eacore.xmi import structure
from eacore.xmi.document import open_xmi
from eacore.xmi.plan_context import Context
from eacore.xmi.references import References, check_references, scan_references

DATA = Path(__file__).parents[2] / "data"
BEFORE = DATA / "nafv4-probe4-before.xmi"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # association Alpha -> Zeta, Zeta's only connector
NEW_TAG = "{C012AE52-011B-4a29-B9FE-93B7AEDE48A3}"


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "before.xmi"
    shutil.copyfile(BEFORE, path)
    return path


def _delete_zeta(src, dest):
    backend = XmiBackend.for_file(src)
    changes = ChangeSet(deletes=[Delete("t_object", ZETA), Delete("t_connector", OWNS)])
    assert backend.check(changes) == []
    return backend.apply(changes, dest)


def test_the_exports_resolve_as_they_are():
    refs = scan_references(open_xmi(BEFORE))
    assert check_references(refs, refs) == []
    assert refs.apps == refs.pairs  # every thecustomprofile pair is applied, every APP has its pair


def test_a_planner_dropping_a_links_removal_fails(src, tmp_path, monkeypatch):
    """Zeta deleted with its association: if Alpha's ``links`` entry were left, it would name Zeta. The records
    re-read the same; the reference check refuses the write."""
    _delete_zeta(src, tmp_path / "planned.xmi")  # as planned, it writes
    monkeypatch.setattr(structure._Connectors, "remove_link", lambda self, ctx, entry, what: None)
    with pytest.raises(XmiPatchError, match=r"<links/Association end> names EAID_2DD717E3"):
        _delete_zeta(src, tmp_path / "out.xmi")
    assert not (tmp_path / "out.xmi").exists()


def test_a_planner_leaving_an_app_fails(src, tmp_path, monkeypatch):
    """A new valued tag's APP whose owner id is wrong dangles: refused, nothing written."""
    original = Context.add_app

    def misplaced(self, name, meta, owner_id, attrs, **kwargs):
        return original(self, name, meta, "EAID_nowhere", attrs, **kwargs)

    monkeypatch.setattr(Context, "add_app", misplaced)
    backend = XmiBackend.for_file(src)
    tag = Record(
        "t_objectproperties",
        NEW_TAG,
        {"attr_object_id": Ref("t_object", ZETA), "attr_property": "t", "attr_value": "v", "attr_ea_guid": NEW_TAG},
    )
    with pytest.raises(XmiPatchError, match=r"<thecustomprofile:t base_Class> names EAID_nowhere"):
        backend.apply(ChangeSet(inserts=[Insert(tag)]), tmp_path / "o.xmi")
    assert not (tmp_path / "o.xmi").exists()


def test_a_profile_pair_out_of_step_with_its_apps_fails(src, tmp_path, monkeypatch):
    """A PROFILE pair added with no APP of its stereotype and metaclass (the APP given another base) fails."""
    original = Context.add_app

    def other_base(self, name, meta, owner_id, attrs, **kwargs):
        original(self, name, meta, owner_id, attrs, **kwargs)
        self._apps_added[(name, "Property")] += 1  # the planner believes a second APP needs a pair on Property
        self._profile_tag.setdefault((name, "Property"), True)

    monkeypatch.setattr(Context, "add_app", other_base)
    backend = XmiBackend.for_file(src)
    tag = Record(
        "t_objectproperties",
        NEW_TAG,
        {"attr_object_id": Ref("t_object", ZETA), "attr_property": "t", "attr_value": "v", "attr_ea_guid": NEW_TAG},
    )
    with pytest.raises(XmiPatchError, match=r"stereotype t on Property is added with no profile application"):
        backend.apply(ChangeSet(inserts=[Insert(tag)]), tmp_path / "o.xmi")


def test_an_app_left_without_its_pair_fails():
    before = References(ids={"x"}, apps={("s", "Class")}, pairs={("s", "Class")})
    after = References(ids={"x"}, apps={("s", "Class")}, pairs=set())
    assert check_references(before, after) == [
        "profile applications of s on Class are left without their thecustomprofile stereotype"
    ]
    # a pair removed with its last APP is fine
    assert check_references(before, References(ids={"x"})) == []


def test_a_new_reference_to_an_already_missing_id_fails():
    """References are counted: one more reference to an id that was already missing is reported."""
    ref = ("<type xmi:idref>", "EAID_gone")
    before = References(ids={"x"}, refs=Counter({ref: 1}))
    assert check_references(before, References(ids={"x"}, refs=Counter({ref: 1}))) == []
    assert check_references(before, References(ids={"x"}, refs=Counter({ref: 2}))) == [
        "<type xmi:idref> names EAID_gone, which is not in the output"
    ]
    assert check_references(before, References(ids={"x"})) == []  # fewer is fine


def _ext_connectors(tmp_path, *connectors):
    """An export whose EXT ``connectors`` hold the given (id, ea_type) and whose UML has none of them."""
    body = "".join(f'<connector xmi:idref="{i}"><properties ea_type="{t}"/></connector>' for i, t in connectors)
    path = tmp_path / "c.xmi"
    path.write_text(
        '<?xml version="1.0" encoding="windows-1252"?>\n'
        '<xmi:XMI xmlns:xmi="http://schema.omg.org/spec/XMI/2.1" xmi:version="2.1"'
        ' xmlns:uml="http://schema.omg.org/spec/UML/2.1">'
        '<xmi:Documentation exporter="Enterprise Architect"/><xmi:Extension><connectors>'
        f"{body}</connectors></xmi:Extension></xmi:XMI>\n",
        encoding="cp1252",
    )
    return open_xmi(path)


def test_only_a_notelink_ext_connector_is_an_existing_id(tmp_path):
    """A NoteLink has no UML element, so its EXT connector is its one id; an Association's is not, and a diagram
    link naming an Association whose UML element was dropped is still dangling."""
    refs = scan_references(_ext_connectors(tmp_path, ("EAID_note", "NoteLink"), ("EAID_assoc", "Association")))
    assert "EAID_note" in refs.ids
    assert "EAID_assoc" not in refs.ids
