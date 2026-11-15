"""Diagrams read from EA's extension (EXT ``diagrams/diagram``) into t_diagram, t_diagramobjects and t_diagramlinks."""

import re
import warnings
from pathlib import Path

import pytest

from eacore.backends import XmiBackend
from eacore.backends.sql import load_file
from eacore.changes import ChangeSet, Update
from eacore.records import Ref
from eacore.xmi.codec import decode_attr
from eacore.xmi.document import open_xmi
from eacore.xmi.diagrams import diagram_style1, parse_style1
from eacore.xmi.forms import FORMS
from eacore.xmi.reader import read_records

DATA = Path(__file__).parents[2] / "data"
PROBE = DATA / "nafv4-probe-core.xmi"
BEFORE5 = DATA / "nafv4-probe5-before.xmi"
AFTER5 = DATA / "nafv4-probe5-after.xmi"
P6 = DATA / "nafv4-probe5-p6.xmi"

MEASUREMENT = "{DF6FF28D-89B1-4165-AD65-040096D438B0}"
CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"
ALPHA_OWNED = "{091CB7E7-83A3-4414-B803-83E496516CBF}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
DEP = "{02798484-F527-4a81-85D0-06A185EB58DD}"
P6_DIAGRAM = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
FRAGMENT = "{1D767722-FAF4-4264-A66D-A8AED18CC004}"  # InteractionFragment1 on p6
MESSAGES = (
    "{DFC8864D-8C70-4576-9254-D5FE6F86143E}",
    "{CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39}",
    "{D0DF914E-4850-404c-98F5-D518EDDF0EFF}",
)
#: t_diagram columns whose .qea value the XMI cannot reproduce (see test_parity.KNOWN_GAPS)
DIAGRAM_GAPS = {"attr_pdata"}
#: diagram fields the reader locates, by table, with their form
LOCATED = {
    "t_diagram": {
        "attr_name": "text",
        "attr_notes": "note",
        "attr_author": "text",
        "attr_version": "text",
        "attr_styleex": "text",
        "attr_cx": "style1_DocSize.cx",
        "attr_orientation": "style1_Orientation",
        "attr_scale": "style1_Zoom",
    },
    "t_diagramobjects": {
        "attr_rectleft": "rect_left",
        "attr_recttop": "rect_top_negated",
        "attr_rectright": "rect_right",
        "attr_rectbottom": "rect_bottom_negated",
        "attr_objectstyle": "text",
    },
    "t_diagramlinks": {
        "attr_hidden": "link_hidden",
        "attr_geometry": "link_geometry",
        "attr_style": "link_style",
        "attr_path": "link_path",
    },
}


def _read(path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return read_records(open_xmi(path))


def _on(rs, table, diagram):
    column = "attr_diagramid" if table == "t_diagramlinks" else "attr_diagram_id"
    return [r for r in rs.records(table) if r.values.get(column) == Ref("t_diagram", diagram)]


def _edited(tmp_path, src, old, new, count=1):
    """A copy of ``src`` with ``old`` replaced by ``new`` (``count`` times), bytes otherwise as EA wrote them."""
    data = src.read_bytes()
    assert data.count(old) >= count, old
    out = tmp_path / src.name
    out.write_bytes(data.replace(old, new, count))
    return out


@pytest.fixture(scope="module")
def probe():
    return _read(PROBE)


def test_measurement_diagram_matches_qea(probe):
    rs, _ = probe
    qea = load_file(DATA / "nafv4-probe.qea")
    mine, theirs = rs.get("t_diagram", MEASUREMENT), qea.get("t_diagram", MEASUREMENT)
    columns = (mine.values.keys() | theirs.values.keys()) - DIAGRAM_GAPS
    assert {c: mine.values.get(c) for c in columns} == {c: theirs.values.get(c) for c in columns}
    assert mine.rid == theirs.rid == 4  # Diagram_ID is model/@localID
    objects = {r.key: r.values for r in _on(rs, "t_diagramobjects", MEASUREMENT)}
    expected = {r.key: r.values for r in _on(qea, "t_diagramobjects", MEASUREMENT)}
    assert len(objects) == 4 and objects.keys() == expected.keys()
    for key, values in objects.items():
        for column in ("attr_object_id", "attr_rectleft", "attr_recttop", "attr_rectright", "attr_rectbottom"):
            assert values[column] == expected[key][column], (key, column)
        assert values["attr_objectstyle"] == expected[key]["attr_objectstyle"]
    note = next(v for v in objects.values() if v["attr_objectstyle"] == "DUID=503B69B0;")
    assert note["attr_recttop"] == -97
    # the .qea has 4 links; EA leaves out the one whose source (SOID C52111B5) is not on the diagram (F4)
    links = {r.key: r.values for r in _on(rs, "t_diagramlinks", MEASUREMENT)}
    qea_links = {r.key: r.values for r in _on(qea, "t_diagramlinks", MEASUREMENT)}
    assert len(links) == 3 and len(qea_links) == 4 and links.keys() < qea_links.keys()
    for key, values in links.items():
        assert values["attr_geometry"] == qea_links[key]["attr_geometry"]
        assert values["attr_style"] == qea_links[key]["attr_style"]
        assert values["attr_hidden"] == 0
        assert values.get("attr_path") is None


def test_api_made_objects_read_with_invented_duids():
    rs, _ = _read(BEFORE5)
    objects = _on(rs, "t_diagramobjects", CANVAS)
    assert len(objects) == 4
    assert all(re.fullmatch(r"DUID=[0-9A-F]{8};", r.values["attr_objectstyle"]) for r in objects)
    assert all(r.key == (Ref("t_diagram", CANVAS), r.values["attr_objectstyle"][5:13]) for r in objects)
    links = _on(rs, "t_diagramlinks", CANVAS)
    # owns and dep (made through the API), and the Generalization Mid->Alpha, which the .qea does not show
    # on canvas but EA's export writes a link for (both ends are on it)
    assert len(links) == 3
    for link in links:
        assert link.values["attr_geometry"] == "SX=0;SY=0;EX=0;EY=0;"
        assert link.values.get("attr_style") is None
        assert link.values["attr_hidden"] == 0


def test_element_owned_diagram_has_parent():
    rs, _ = _read(AFTER5)
    diagram = rs.get("t_diagram", ALPHA_OWNED)
    assert diagram.values["attr_parentid"] == Ref("t_object", ALPHA)
    assert diagram.values["attr_tpos"] == 0
    assert _on(rs, "t_diagramobjects", ALPHA_OWNED) == []
    assert _on(rs, "t_diagramlinks", ALPHA_OWNED) == []


def test_package_diagram_parent_is_zero(probe):
    rs, _ = probe
    assert rs.get("t_diagram", MEASUREMENT).values["attr_parentid"] == 0


def test_hidden_link():
    rs, _ = _read(AFTER5)
    link = rs.get("t_diagramlinks", (Ref("t_diagram", CANVAS), Ref("t_connector", DEP)))
    assert link.values["attr_hidden"] == 1
    assert link.values.get("attr_style") is None


def test_message_links_without_connectors():
    rs, _ = _read(P6)
    links = _on(rs, "t_diagramlinks", P6_DIAGRAM)
    assert len(links) == 4
    messages = [r for r in links if r.values["attr_connectorid"].key in MESSAGES]
    assert len(messages) == 3
    # the message connectors are not in a package export (D5): the references leave it, as stage 2 reads them
    for link in messages:
        assert rs.resolve(link.values["attr_connectorid"]) is None
    # the fragment's PDATA1 is the sequence diagram it sits on
    assert rs.get("t_object", FRAGMENT).values["attr_pdata1"] == Ref("t_diagram", P6_DIAGRAM)


def test_sequence_messages_have_their_diagram():
    rs, _ = _read(DATA / "nafv4-model.xmi")
    diagram = Ref("t_diagram", P6_DIAGRAM)
    assert rs.resolve(diagram) is not None
    for key in MESSAGES:
        assert rs.get("t_connector", key).values["attr_diagramid"] == diagram


def test_no_diagrams_section(tmp_path):
    data = BEFORE5.read_bytes()
    start, end = data.index(b"\t\t<diagrams>"), data.index(b"</diagrams>") + len(b"</diagrams>\r\n")
    copy = tmp_path / "nodiagrams.xmi"
    copy.write_bytes(data[:start] + data[end:])
    rs, _ = _read(copy)
    for table in ("t_diagram", "t_diagramobjects", "t_diagramlinks"):
        assert list(rs.records(table)) == []
    assert rs.records("t_object")


@pytest.mark.parametrize(
    "name", ["nafv4-core.xmi", "nafv4-probe-core.xmi", "nafv4-probe5-after.xmi", "nafv4-model.xmi"]
)
def test_diagram_fields_are_located(name):
    doc = open_xmi(DATA / name)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rs, source = read_records(doc)
    for table, columns in LOCATED.items():
        records = list(rs.records(table))
        assert records, table
        for record in records:
            for column, form in columns.items():
                (loc,) = source[(table, record.key, column)]
                assert loc.form == form
                tag = doc.tags[loc.tag_index]
                if not loc.present:
                    assert loc.attr not in tag.attrs
                    assert record.values.get(column) is None
                    continue
                span = tag.attrs[loc.attr]
                text = decode_attr(doc.text[span.start : span.end])
                assert FORMS[form].read(text) == record.values.get(column), (table, record.key, column)
                # writing the value read gives the text back: the attribute round-trips
                assert FORMS[form].write(record.values.get(column), text) == text, (table, record.key, column)


def test_instance_ids_are_unique(probe):
    rs, _ = probe
    for table in ("t_diagramobjects", "t_diagramlinks"):
        rids = [r.rid for r in rs.records(table)]
        assert None not in rids and len(rids) == len(set(rids))


def test_sequence_is_seqno(probe):
    rs, _ = probe
    objects = sorted(_on(rs, "t_diagramobjects", MEASUREMENT), key=lambda r: r.values["attr_sequence"])
    assert [r.values["attr_objectstyle"][:13] for r in objects] == [
        "DUID=503B69B0",
        "DUID=797012BF",
        "DUID=6E58A217",
        "DUID=17F8CDBA",
    ]
    assert [r.values["attr_sequence"] for r in objects] == [1, 2, 3, 4]


# style1


def _style1s():
    for path in sorted(DATA.glob("*.xmi")):
        yield from re.findall(r'<style1 value="([^"]*)"', path.read_text(encoding="cp1252"))


def test_style1_columns():
    text = next(_style1s())
    assert parse_style1(text) == {
        "attr_attpri": 1,
        "attr_attpro": 1,
        "attr_attpub": 1,
        "attr_locked": 0,
        "attr_showborder": 1,
        "attr_showforeign": 1,
        "attr_showpackagecontents": 1,
        "attr_cx": 776,
        "attr_cy": 1126,
        "attr_showdetails": 0,
        "attr_orientation": "P",
        "attr_scale": 100,
    }


def test_style1_is_lossless_for_its_columns():
    for text in _style1s():
        values = parse_style1(text)
        assert parse_style1(diagram_style1(values)) == values
    changed = dict(values, attr_cx=1234, attr_orientation="L", attr_locked=1)
    assert parse_style1(diagram_style1(changed)) == changed


def test_style1_of_a_new_diagram_is_eas():
    """canvas was made through EA's API: diagram_style1 writes its style1 as EA did."""
    text = BEFORE5.read_text(encoding="cp1252")
    canvas = re.search(r'name="canvas".*?<style1 value="([^"]*)"', text, re.S).group(1)
    assert diagram_style1(parse_style1(canvas)) == canvas


# Review Focus


def test_object_whose_subject_is_outside_the_export(tmp_path):
    outside = b"EAID_00000000_0000_0000_0000_000000000001"
    copy = _edited(
        tmp_path,
        PROBE,
        b'subject="EAID_145A428A_6EBC_4dc8_80B3_3CF43A35FAE8" seqno="1"',
        b'subject="' + outside + b'" seqno="1"',
    )
    rs, _ = _read(copy)
    note = rs.get("t_diagramobjects", (Ref("t_diagram", MEASUREMENT), "503B69B0"))
    assert note.values["attr_object_id"] == Ref("t_object", "{00000000-0000-0000-0000-000000000001}")
    assert rs.resolve(note.values["attr_object_id"]) is None
    # an unrelated write leaves it as it was
    backend = XmiBackend.for_file(copy)
    records = backend.load()
    key = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"  # Zeta
    old = records.get("t_object", key).values.get("attr_note")
    out = tmp_path / "out.xmi"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend.apply(ChangeSet(updates=[Update("t_object", key, {"attr_note": (old, "unrelated")})]), out)
    line = re.compile(rb'[^\n]*subject="' + outside + rb'"[^\n]*\n')
    assert line.findall(out.read_bytes()) == line.findall(copy.read_bytes()) != []


def test_same_element_twice_on_one_diagram(tmp_path):
    # the Note's subject on the second object too: two objects of one element, two DUIDs
    copy = _edited(
        tmp_path,
        PROBE,
        b'subject="EAID_36EEA3C1_759D_4fa0_8719_20CE3C0B2E7B" seqno="2"',
        b'subject="EAID_145A428A_6EBC_4dc8_80B3_3CF43A35FAE8" seqno="2"',
    )
    rs, _ = _read(copy)
    note = Ref("t_object", "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}")
    twice = [r for r in _on(rs, "t_diagramobjects", MEASUREMENT) if r.values["attr_object_id"] == note]
    assert sorted(r.key[1] for r in twice) == ["503B69B0", "797012BF"]


def test_bent_link_path_round_trips(tmp_path):
    """A bend in EA's form (``$`` between points, the .qea's ``;``) reads as the .qea Path and writes back exactly."""
    copy = _edited(
        tmp_path,
        PROBE,
        b'Path=;" subject="EAID_EF4094F6_11EA_41fc_A13F_DE68FC152674"',
        b'Path=1:2$3:4$;" subject="EAID_EF4094F6_11EA_41fc_A13F_DE68FC152674"',
    )
    doc = open_xmi(copy)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rs, source = read_records(doc)
    key = (Ref("t_diagram", MEASUREMENT), Ref("t_connector", "{EF4094F6-11EA-41fc-A13F-DE68FC152674}"))
    link = rs.get("t_diagramlinks", key)
    assert link.values["attr_path"] == "1:2;3:4;"
    assert link.values["attr_geometry"].endswith("IRHS=;ILHS=;")
    for column in ("attr_path", "attr_geometry"):
        (loc,) = source[("t_diagramlinks", key, column)]
        span = doc.tags[loc.tag_index].attrs[loc.attr]
        text = decode_attr(doc.text[span.start : span.end])
        assert FORMS[loc.form].write(link.values[column], text) == text


def test_path_with_semicolons_is_not_read(tmp_path):
    """``Path=1,2;3,4;`` is not EA's form (EA writes a bend's ``;`` as ``$``): Path is left out with a warning and
    refused; the geometry before it still reads."""
    copy = _edited(
        tmp_path,
        PROBE,
        b'Path=;" subject="EAID_EF4094F6_11EA_41fc_A13F_DE68FC152674"',
        b'Path=1,2;3,4;" subject="EAID_EF4094F6_11EA_41fc_A13F_DE68FC152674"',
    )
    with pytest.warns(UserWarning, match="Path"):
        rs, source = read_records(open_xmi(copy))
    key = (Ref("t_diagram", MEASUREMENT), Ref("t_connector", "{EF4094F6-11EA-41fc-A13F-DE68FC152674}"))
    link = rs.get("t_diagramlinks", key)
    assert "attr_path" not in link.values
    assert ("t_diagramlinks", key, "attr_path") in source.refused
    assert link.values["attr_geometry"].endswith("IRHS=;ILHS=;")


def test_eas_bent_paths_read_as_the_qea_holds_them():
    """probe5 before: EA writes the .qea Path ``391:-283;391:-353;`` as ``Path=391:-283$391:-353$;``."""
    rs, _ = _read(BEFORE5)
    qea = load_file(DATA / "nafv4-probe5-before.qea")
    paths = {r.key: r.values["attr_path"] for r in qea.records("t_diagramlinks") if r.values.get("attr_path")}
    assert len(paths) == 4
    assert {key: rs.get("t_diagramlinks", key).values.get("attr_path") for key in paths} == paths
