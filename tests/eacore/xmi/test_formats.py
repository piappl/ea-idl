"""open_xmi recognises every format EA16 exports: XMI/UML versions, type-11 options, refused formats."""

import re
import shutil
import warnings
from pathlib import Path

import pytest

from eacore.backends import XmiBackend, XmiPatchError, is_xmi, open_backend
from eacore.changes import ChangeSet, Delete, Insert, Update
from eacore.records import Record, Ref
from eacore.xmi.document import UnsupportedXmiError, open_xmi
from eacore.xmi.layout import compact, indent, is_unformatted
from eacore.xmi.reader import read_records

TYPE_11 = Path(__file__).parents[2] / "data" / "nafv4-probe5-after.xmi"


@pytest.mark.parametrize(
    "name, xmi, uml",
    [
        ("t10-uml20", "2.1", "2.0"),
        ("t12-uml211", "2.1", "2.1.1"),
        ("t15-uml23", "2.1", "2.3"),
        ("t16-xmi24", "2.4", "2.4"),
        ("t17-xmi241", "2.4.1", "2.4.1"),
        ("t22-xmi25", "2.5", "2.5"),
        ("t25-xmi251", "2.5", "2.5.1"),
    ],
)
def test_versions(xmi_format, name, xmi, uml):
    info = open_xmi(xmi_format(name)).info
    assert (info.xmi_version, info.uml_version, info.options) == (xmi, uml, frozenset())


def test_type_11():
    info = open_xmi(TYPE_11).info
    assert (info.xmi_version, info.uml_version, info.options) == ("2.1", "2.1", frozenset())


@pytest.mark.parametrize(
    "name, options",
    [
        ("t11-nodiagrams", {"no-diagrams"}),
        ("t11-stubs", {"stubs"}),
        ("t11-noext", {"no-extensions"}),
        ("t11-unformatted", set()),
        ("t11-png", set()),
    ],
)
def test_options(xmi_format, name, options):
    assert open_xmi(xmi_format(name)).info.options == frozenset(options)


@pytest.mark.parametrize(
    "name, named",
    [
        ("t00-xmi11", "XMI 1.1"),
        ("t01-rose", "XMI 1.1 for Rose"),
        ("t02-xmi10", "XMI 1.0"),
        ("t04-xmi12", "XMI 1.2"),
        ("t09-mof", "XMI 1.2"),
        ("t20-bpmn", "BPMN 2.0"),
        ("t21-xpdl", "XPDL"),
        ("t24-native", "EA native XML"),
    ],
)
def test_refused_formats(xmi_format, name, named):
    with pytest.raises(UnsupportedXmiError, match=re.escape(f"{named} is not supported")) as exc:
        open_xmi(xmi_format(name))
    assert "export the package as XMI 2.1" in str(exc.value)


def test_plain_xmi_11_is_not_named_for_rose(xmi_format):
    with pytest.raises(UnsupportedXmiError) as exc:
        open_xmi(xmi_format("t00-xmi11"))
    assert "Rose" not in str(exc.value)


def test_unknown_uml_namespace_refused(tmp_path):
    # the type-11 fixture with its UML namespace replaced by one EA has not been seen to write
    path = tmp_path / "future.xmi"
    path.write_bytes(
        TYPE_11.read_bytes().replace(
            b'xmlns:uml="http://schema.omg.org/spec/UML/2.1"',
            b'xmlns:uml="http://www.omg.org/spec/UML/20991231"',
            1,
        )
    )
    with pytest.raises(UnsupportedXmiError, match="http://www.omg.org/spec/UML/20991231"):
        open_xmi(path)


_XMI_21 = "http://schema.omg.org/spec/XMI/2.1"
_UML_21 = "http://schema.omg.org/spec/UML/2.1"


def _minimal(tmp_path, xmi_ns=_XMI_21, uml_ns: str | None = _UML_21) -> Path:
    """An EA-documented XMI 2.1 root with an empty model and no xmi:Extension, in ``xmi_ns`` and ``uml_ns``."""
    uml = f' xmlns:uml="{uml_ns}"' if uml_ns else ""
    path = tmp_path / "minimal.xmi"
    path.write_text(
        f'<?xml version="1.0" encoding="windows-1252"?>\n<xmi:XMI xmi:version="2.1"{uml} xmlns:xmi="{xmi_ns}">'
        '<xmi:Documentation exporter="Enterprise Architect" exporterVersion="6.5" exporterID="1628"/>'
        '<uml:Model xmlns:uml="http://schema.omg.org/spec/UML/2.1" name="EA_Model"/></xmi:XMI>',
        encoding="windows-1252",
    )
    return path


def test_root_without_extension_has_no_extensions_and_no_diagrams(tmp_path):
    assert open_xmi(_minimal(tmp_path)).info.options == {"no-extensions", "no-diagrams"}


def test_xmi_root_in_unknown_namespace_refused(tmp_path):
    with pytest.raises(UnsupportedXmiError, match=re.escape("<{http://example.org/XMI/9.9}XMI> is not supported")):
        open_xmi(_minimal(tmp_path, xmi_ns="http://example.org/XMI/9.9"))


def test_root_without_uml_namespace_refused(tmp_path):
    with pytest.raises(UnsupportedXmiError, match=re.escape("UML namespace (none) is not supported")):
        open_xmi(_minimal(tmp_path, uml_ns=None))


@pytest.mark.parametrize("name", ["t00-xmi11", "t20-bpmn", "t24-native"])
def test_open_backend_sends_any_xml_to_the_xmi_backend(xmi_format, name):
    # an XML file EA wrote in a format eacore refuses is named as such, not read as a bad database
    path = xmi_format(name)
    assert is_xmi(path)
    with pytest.raises(UnsupportedXmiError, match="is not supported"):
        open_backend(path).load()


def test_open_backend_names_xmi_11(xmi_format):
    with pytest.raises(UnsupportedXmiError, match="XMI 1.1 is not supported"):
        open_backend(xmi_format("t00-xmi11")).load()


@pytest.mark.parametrize("head", [b"<?xml", b"\xef\xbb\xbf<?xml", b"\xef\xbb\xbf \r\n\t<root", b"\n<x"])
def test_is_xmi_sniffs_xml(tmp_path, head):
    path = tmp_path / "f"
    path.write_bytes(head + b' version="1.0"?>')
    assert is_xmi(path)


@pytest.mark.parametrize("head", [b"SQLite format 3\x00", b"", b"\xef\xbb\xbf", b"PK\x03\x04"])
def test_is_xmi_rejects_non_xml(tmp_path, head):
    path = tmp_path / "f"
    path.write_bytes(head)
    assert not is_xmi(path)


def test_is_xmi_rejects_the_repository(nafv4_path):
    assert not is_xmi(nafv4_path)


# Read parity and writes (probe 6, V1-V4, O2, O4)

CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
PROBE_NOTE = "{C6B855CE-BCE9-40b2-ABFF-96286AE87703}"
FLEXIBLE = "{94C34A94-F3BE-4b45-93DA-124E424CDD55}"  # FlexibleName: one attribute, no tags
DPKG = "{44EFCE29-2B19-427c-9116-4A3B561F1095}"
NEW_ATTRIBUTE = "{6F0C2B7E-3D41-4A8E-9C55-1B2E7D9A4F10}"
#: the two operation parameters whose Kind ``in`` the 2.x variants other than 11 do not carry (EA's import loses it
#: too: probe 6, I2)
KIND_IN = {"{6639AC97-0E56-48a4-9645-DC41EC104B6C}", "{CA168C35-9858-4028-910E-0A1E40F1107B}"}

_DUID = re.compile(r"DUID=[0-9A-F]{8}")


def _read(path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the format warnings of the variants
        return read_records(open_xmi(path))[0]


def _comparable(records):
    """Every table's records by key, but ``t_diagramobjects`` as a sorted list of values with the DUID masked: EA
    invents the DUIDs of API-made diagram objects on every export, so they key nothing across exports."""
    tables = {t: {r.key: r.values for r in records.records(t)} for t in records.tables()}
    objects = [
        {c: _DUID.sub("DUID=?", v) if c == "attr_objectstyle" and v else v for c, v in r.values.items()}
        for r in records.records("t_diagramobjects")
    ]
    tables["t_diagramobjects"] = sorted(objects, key=repr)
    return tables


@pytest.mark.parametrize(
    "name", ["t10-uml20", "t12-uml211", "t15-uml23", "t16-xmi24", "t17-xmi241", "t22-xmi25", "t25-xmi251"]
)
def test_read_parity(xmi_format, name):
    """Every 2.x variant reads the records type 11 gives, but for the Kind ``in`` the variants do not carry."""
    expected = _comparable(_read(TYPE_11))
    got = _comparable(_read(xmi_format(name)))
    for key in KIND_IN:
        assert expected["t_operationparams"][key].pop("attr_kind") == "in"
        assert got["t_operationparams"][key].get("attr_kind") is None
    assert sorted(got) == sorted(expected)
    for table in expected:
        assert got[table] == expected[table], table


def _object(records, element):
    (record,) = [
        r
        for r in records.records("t_diagramobjects")
        if r.values["attr_diagram_id"] == Ref("t_diagram", CANVAS)
        and r.values["attr_object_id"] == Ref("t_object", element)
    ]
    return record


def _update(record, **new):
    return Update(record.table, record.key, {c: (record.values.get(c), v) for c, v in new.items()})


def _new_attribute():
    """A new ``int`` attribute on Zeta, as an eaedit ``Session`` builds it."""
    row = {
        "attr_ea_guid": NEW_ATTRIBUTE,
        "attr_name": "n",
        "attr_object_id": Ref("t_object", ZETA),
        "attr_stereotype": None,
        "attr_notes": None,
        "attr_type": "int",
        "attr_pos": 0,
        "attr_lowerbound": "1",
        "attr_upperbound": "1",
        "attr_iscollection": 0,
        "attr_isordered": 0,
        "attr_isstatic": 0,
        "attr_default": None,
        "attr_scope": "Public",
        "attr_containment": "Not Specified",
        "attr_allowduplicates": 0,
        "attr_const": 0,
        "attr_derived": "0",
        "attr_length": 0,
        "attr_precision": 0,
        "attr_scale": 0,
        "attr_classifier": "0",
    }
    return Insert(Record("t_attribute", NEW_ATTRIBUTE, row))


def _edits(records):
    """A note change, a new attribute and a diagram object move."""
    note = records.get("t_object", PROBE_NOTE)
    return ChangeSet(
        inserts=[_new_attribute()],
        updates=[
            _update(note, attr_note="probe note, edited"),
            _update(_object(records, ALPHA), attr_rectleft=90, attr_rectright=240),
        ],
    )


def _delete(records):
    """FlexibleName's only attribute, with its CustomProperties row: its parent element is left empty."""
    (attribute,) = [
        r for r in records.records("t_attribute") if r.values["attr_object_id"] == Ref("t_object", FLEXIBLE)
    ]
    xrefs = [r for r in records.records("t_xref") if r.values.get("attr_client") == attribute.key]
    return ChangeSet(deletes=[Delete("t_attribute", attribute.key), *[Delete("t_xref", r.key) for r in xrefs]])


def _move(records):
    """Zeta from probe (under core) to dpkg (under data, one level deeper): its elements are cut and re-indented."""
    values = records.get("t_object", ZETA).values
    return ChangeSet(
        updates=[
            Update(
                "t_object",
                ZETA,
                {
                    "attr_package_id": (values["attr_package_id"], Ref("t_package", DPKG)),
                    "attr_modifieddate": (values["attr_modifieddate"], "2026-11-15 10:11:12"),
                },
            )
        ]
    )


def _write(path, out, build):
    """``build``'s change set applied through ``XmiBackend`` to ``path``, written to ``out`` and re-read."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        changes = build(backend.load())
        assert backend.check(changes) == []
        backend.apply(changes, out)
    return _read(out)


def _both(xmi_format, tmp_path, build):
    """The same change set written to the unformatted export and to the formatted type-11 one: both re-read."""
    formatted = tmp_path / "formatted.xmi"
    shutil.copyfile(TYPE_11, formatted)
    got = _write(xmi_format("t11-unformatted"), tmp_path / "unformatted-out.xmi", build)
    expected = _write(formatted, tmp_path / "formatted-out.xmi", build)
    # written as EA writes it: still the whole model on the line after the declaration
    assert (tmp_path / "unformatted-out.xmi").read_bytes().count(b"\n") == 1
    return got, expected


def test_unformatted_edits(xmi_format, tmp_path):
    """An unformatted export (all of it on one line) takes the same edits as a formatted one and reads back alike."""
    got, expected = _both(xmi_format, tmp_path, _edits)
    assert got.get("t_object", PROBE_NOTE).values["attr_note"] == "probe note, edited"
    assert got.get("t_attribute", NEW_ATTRIBUTE).values["attr_name"] == "n"
    assert _object(got, ALPHA).values["attr_rectleft"] == 90
    assert _comparable(got) == _comparable(expected)


def test_unformatted_delete(xmi_format, tmp_path):
    got, expected = _both(xmi_format, tmp_path, _delete)
    assert [r for r in got.records("t_attribute") if r.values["attr_object_id"] == Ref("t_object", FLEXIBLE)] == []
    assert _comparable(got) == _comparable(expected)


def test_unformatted_move_across_depth(xmi_format, tmp_path):
    got, expected = _both(xmi_format, tmp_path, _move)
    assert got.get("t_object", ZETA).values["attr_package_id"] == Ref("t_package", DPKG)
    assert _comparable(got) == _comparable(expected)


def test_unformatted_line_break_refused_by_check_and_apply(xmi_format, tmp_path, monkeypatch):
    """A change set whose text would keep a line break in an unformatted export: ``check`` names it and ``apply``
    raises, writing nothing (no planner fragment does so today, so ``compact`` is made to report one)."""
    path = xmi_format("t11-unformatted")
    before = path.read_bytes()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        changes = _edits(backend.load())
        monkeypatch.setattr("eacore.backends.xmi.compact", lambda text, root: None)
        (reason,) = backend.check(changes)
        assert "line break into an unformatted export" in reason
        with pytest.raises(XmiPatchError, match="line break into an unformatted export"):
            backend.apply(changes)
    assert path.read_bytes() == before


def test_unformatted_layout_round_trips(xmi_format):
    doc = open_xmi(xmi_format("t11-unformatted"))
    assert is_unformatted(doc.text, doc.tags)
    text = indent(doc.text, doc.tags)
    assert compact(text, doc.tags[0].start) == doc.text
    # the indented copy is laid out as the formatted export: a tag per line, one tab per depth
    assert text.count("\n") == TYPE_11.read_text(encoding="cp1252").count("\n")
    formatted = open_xmi(TYPE_11)
    assert not is_unformatted(formatted.text, formatted.tags)


def test_unformatted_line_break_in_value_position_refused():
    assert compact("<?xml?>\n<r>\n\t<a>x\ny</a>\n</r>", 8) is None


def test_png_move_keeps_image_keys(xmi_format, tmp_path):
    """A PNG export's diagram objects carry ``imgL;imgT;imgR;imgB`` (probe 6, O4): a move rewrites ``Left/Top/Right/
    Bottom`` and keeps the image keys as they were."""
    path = xmi_format("t11-png")
    canvas_alpha = re.compile(
        r'<element geometry="([^"]*)" subject="EAID_E56D4E40_2434_4220_9F64_EB3D947560B1" seqno="\d+" style="DUID=([0-9A-F]{8});'
    )

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = XmiBackend(path)
        alpha = _object(backend.load(), ALPHA)
        duid = alpha.key[1]
        (before,) = [g for g, d in canvas_alpha.findall(path.read_text(encoding="cp1252")) if d == duid]
        assert before == "Left=80;Top=50;Right=230;Bottom=146;imgL=48;imgT=63;imgR=252;imgB=194;"
        out = backend.apply(
            ChangeSet(updates=[_update(alpha, attr_rectleft=90, attr_recttop=-60)]), tmp_path / "out.xmi"
        )

    (after,) = [g for g, d in canvas_alpha.findall(out.read_text(encoding="cp1252")) if d == duid]
    assert after == "Left=90;Top=60;Right=230;Bottom=146;imgL=48;imgT=63;imgR=252;imgB=194;"
    moved = _read(out).get("t_diagramobjects", alpha.key).values
    assert (moved["attr_rectleft"], moved["attr_recttop"], moved["attr_rectright"], moved["attr_rectbottom"]) == (
        90,
        -60,
        230,
        -146,
    )
