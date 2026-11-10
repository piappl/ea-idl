"""KD-22 regression: an eaedit-built Sequence diagram stores no connector
endpoints (``PtStartX/Y``/``PtEndX/Y`` null, no ``t_diagramlinks`` rows) and
draws its lifelines as Lifeline elements (``Object_Type`` ``Sequence``).
The layout path must derive real geometry instead of emitting an empty
lifelines group and ``M 0.0,0.0 L 0.0,0.0`` message paths.

Seeded from diagram 9 ("SD3 setting node constraints") of
model_import_export/runs/realistic/realistic.qea after applying
changes/09_sequence_emcon.yaml: lifelines C2 and Node at rects
(360,40,520,640) and (600,40,760,640), five Asynchronous Messages with
SeqNo 1..5 and PDATA5 SY offsets -39..-191 step -38.
"""

import re
import shutil
import sqlite3
from xml.etree import ElementTree as ET

import pytest

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=True)

DIAGRAM = (
    9,
    4,
    0,
    "Sequence",
    "SD3 setting node constraints",
    "1.0",
    "realistic-build",
    0,
    "HideRel=0;ShowTags=0;ShowReqs=0;ShowCons=0;OpParams=1;ShowSN=0;ScalePI=0;"
    "PPgs.cx=0;PPgs.cy=0;PSize=9;ShowIcons=1;SuppCN=0;HideProps=0;HideParents=0;"
    "UseAlias=0;HideAtts=0;HideOps=0;HideStereo=0;HideEStereo=0;ShowRec=1;ShowRes=0;"
    "ShowShape=1;FormName=;",
    "{09000000-0000-4000-8000-000000000003}",
    791,
    1134,
)

# (Object_ID, Object_Type, Name, ea_guid, Note) — lifelines carry no Note; the
# note object carries the text from the add_note op.
OBJECTS = [
    (96, "Sequence", "C2", "{09000000-0000-4000-8000-000000000001}", None),
    (97, "Sequence", "Node", "{09000000-0000-4000-8000-000000000002}", None),
    (
        98,
        "Note",
        None,
        "{09000000-0000-4000-8000-000000000004}",
        "Node accepts constraints and operates in silent mode; rejects if incompatible.",
    ),
]

# t_diagramobjects rows as eaedit's place/add_note ops store them (EA Y is negative).
DIAGRAM_OBJECTS = [
    (98, -320, 820, 1180, -400, "DUID=5D1E1EA4;"),
    (96, -40, 360, 520, -640, "DUID=7C3D1007;NSL=0;BCol=-1;BFol=-1;LCol=-1;LWth=-1;HideIcon=0;"),
    (97, -40, 600, 760, -640, "DUID=E291591E;NSL=0;BCol=-1;BFol=-1;LCol=-1;LWth=-1;HideIcon=0;"),
]

# (Connector_ID, Name, Start_Object_ID, End_Object_ID, SeqNo, PDATA5) from the
# five connect ops plus their show_message order/offset args.
MESSAGES = [
    (
        81,
        "NodeStatus",
        97,
        96,
        1,
        "SX=0;SY=-39;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
        "{09000000-0000-4000-8000-000000000005}",
    ),
    (
        82,
        "NodeDescription: diesel_policy=ON, radio_emcon=essential_transmission",
        97,
        96,
        2,
        "SX=0;SY=-77;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
        "{09000000-0000-4000-8000-000000000006}",
    ),
    (
        83,
        "DynamicUpdate: diesel_policy=ON_IF_BATTERY_LOW, radio_emcon=silence",
        96,
        97,
        3,
        "SX=0;SY=-115;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
        "{09000000-0000-4000-8000-000000000007}",
    ),
    (
        84,
        "NodeDescription: diesel_policy=ON_IF_BATTERY_LOW, radio_emcon=silence",
        97,
        96,
        4,
        "SX=0;SY=-153;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
        "{09000000-0000-4000-8000-000000000008}",
    ),
    (
        85,
        "NodeDescription: diesel_policy=ON, radio_emcon=essential_transmission",
        97,
        96,
        5,
        "SX=0;SY=-191;EX=0;EY=0;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
        "{09000000-0000-4000-8000-000000000009}",
    ),
]


@pytest.fixture
def eaidl_sequence_model(tmp_path):
    """Diagram 9 of runs/realistic/realistic.qea seeded into the empty EA shell."""
    db = tmp_path / "eaidl_9.qea"
    shutil.copy("tests/data/empty.qea", db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO t_package (Package_ID, Name, Parent_ID, ea_guid) VALUES (4, 'SD3', 1, ?)",
            ("{C4DAF507-6E91-4FB4-C038-5D7F9E1F3B44}",),
        )
        connection.execute(
            "INSERT INTO t_diagram (Diagram_ID, Package_ID, ParentID, Diagram_Type, Name, Version,"
            " Author, ShowDetails, PDATA, ea_guid, cx, cy) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            DIAGRAM,
        )
        connection.executemany(
            "INSERT INTO t_object (Object_ID, Object_Type, Diagram_ID, Name, Package_ID, Note, ea_guid)"
            " VALUES (?,?,0,?,?,?,?)",
            [(oid, otype, name, 4, note, guid) for oid, otype, name, guid, note in OBJECTS],
        )
        connection.executemany(
            "INSERT INTO t_diagramobjects (Diagram_ID, Object_ID, RectTop, RectLeft, RectRight,"
            " RectBottom, Sequence, ObjectStyle) VALUES (9,?,?,?,?,?,1,?)",
            [(oid, top, left, right, bottom, style) for oid, top, left, right, bottom, style in DIAGRAM_OBJECTS],
        )
        connection.executemany(
            "INSERT INTO t_connector (Connector_ID, Name, Connector_Type, Direction, Start_Object_ID,"
            " End_Object_ID, SeqNo, PDATA1, PDATA3, PDATA4, PDATA5, DiagramID, ea_guid)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    cid,
                    name,
                    "Sequence",
                    "Source -> Destination",
                    start,
                    end,
                    seqno,
                    "Asynchronous",
                    "Call",
                    "0",
                    pdata5,
                    9,
                    guid,
                )
                for cid, name, start, end, seqno, pdata5, guid in MESSAGES
            ],
        )
        # eaedit records nothing in t_diagramlinks for sequence messages; the
        # defect is the layout path emitting zeros when it finds none.
    return db


@pytest.fixture
def rendered(eaidl_sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{eaidl_sequence_model}")
    try:
        diagram = extractor.extract_by_id(9)
    finally:
        extractor.close()
    return ET.fromstring(render_svg(diagram, style=EA_STYLE))


def test_lifelines_group_has_real_spans(rendered):
    group = rendered.find(f".//{NS}g[@id='lifelines']")
    assert group is not None
    lifelines = group.findall(f".//{NS}g[@class='lifeline']")
    assert len(lifelines) == 2
    for lifeline in lifelines:
        rect = lifeline.find(f"{NS}rect")
        assert float(rect.get("width")) > 0 and float(rect.get("height")) > 0
        line = lifeline.find(f"{NS}line")
        assert float(line.get("y2")) - float(line.get("y1")) > 100
        assert float(line.get("x1")) == float(line.get("x2"))


def test_no_degenerate_message_path(rendered):
    svg = ET.tostring(rendered, encoding="unicode")
    assert "M 0.0,0.0 L 0.0,0.0" not in svg
    for d in (path.get("d") for path in rendered.iter(f"{NS}path")):
        match = re.fullmatch(r"M ([\d.-]+),([\d.-]+) L ([\d.-]+),([\d.-]+)", d)
        if match:
            x1, _, x2, _ = map(float, match.groups())
            assert abs(x2 - x1) > 10, d


def test_messages_at_increasing_y_in_sequence_order(rendered):
    group = rendered.find(f".//{NS}g[@id='messages']")
    rows = []
    for message in group.findall(f"{NS}g"):
        path = message.find(f"{NS}path")
        match = re.fullmatch(r"M ([\d.-]+),([\d.-]+) L ([\d.-]+),([\d.-]+)", path.get("d"))
        assert match, path.get("d")
        x1, y1, x2, y2 = map(float, match.groups())
        assert y1 == y2
        rows.append((int(message.get("data-seq")), x1, y1, x2))
    assert len(rows) == 5
    assert [row[0] for row in rows] == [1, 2, 3, 4, 5]
    assert [row[2] for row in rows] == sorted({row[2] for row in rows})
    # The two lifeline centres C2=440 and Node=680 (rects 360..520 and 600..760).
    for _, x1, _, x2 in rows:
        assert {x1, x2} == {440.0, 680.0}


def test_message_labels_follow_their_line(rendered):
    group = rendered.find(f".//{NS}g[@id='messages']")
    labels = {}
    for message in group.findall(f"{NS}g"):
        text = message.find(f"{NS}text")
        assert text is not None and (text.text or "").strip()
        path = re.fullmatch(r"M [\d.-]+,([\d.-]+) L [\d.-]+,[\d.-]+", message.find(f"{NS}path").get("d"))
        labels[int(message.get("data-seq"))] = (float(text.get("x")), float(text.get("y")), float(path.group(1)))
    assert sorted(labels) == [1, 2, 3, 4, 5]
    for seq_no, (x, y, line_y) in labels.items():
        assert (x, y) != (0.0, -4.0), f"message {seq_no} still labelled at the unplaced origin"
        assert y < line_y
        assert 440.0 < x < 680.0
