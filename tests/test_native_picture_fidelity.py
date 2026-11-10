"""KD-09 regression: Boundary picture embedding and Text/NType=82 preview tiles.

MIP diagrams place pictures as ``t_diagramobjects`` Boundary rows whose
``ObjectStyle`` carries ``ImageID=<n>`` pointing at a ``t_image`` row, and
nested-diagram preview thumbnails as ``Text`` objects with ``NType=82`` whose
``t_object.PDATA1`` is the target ``t_diagram.Diagram_ID``.  EA renders the
picture inside the boundary frame (contain-fit) honouring the ``ROT`` style
token, and the thumbnail as a bordered tile containing a scaled preview of the
child diagram.  The extractor must hydrate ``picture_data`` only for PNG/JPEG
blobs (EA ``ENHMetafile`` blobs are skipped), decode ``ImageID=0`` as "no
picture", and leave every other node untouched.
"""

import sqlite3
import struct
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"
TEST_DB = Path(__file__).parent / "data" / "nafv4.qea"

# Tables the extractor touches while resolving a diagram with pictures.
SCHEMA_TABLES = (
    "t_diagram",
    "t_diagramlinks",
    "t_diagramobjects",
    "t_object",
    "t_attribute",
    "t_connector",
    "t_objectproperties",
    "t_package",
    "t_xref",
    "t_image",
)

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=True)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# EMF header magic (ENHMETAFILE record type 1) — deliberately neither PNG nor JPEG.
EMF_BYTES = struct.pack("<II", 1, 88) + b"\x00" * 80


def make_png():
    """Minimal valid 1x1 RGB PNG built with struct/zlib (no network, no PIL)."""

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")  # filter 0 + one RGB pixel
    return PNG_MAGIC + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def build_fixture_db(tmp_path, boundary_style="DUID=AAAA1111;ImageID=777;"):
    """EA-schema fixture: one Custom diagram carrying (a) a Boundary with
    ``ImageID=777`` backed by a real PNG ``t_image`` row, (b) two Text/NType=82
    thumbnails targeting diagrams 201/202, (c) a plain control class, plus (d)
    an EMF-backed Boundary (ImageID=888, ENHMetafile) and (e) a Boundary with
    ``ImageID=0``.  ``boundary_style`` overrides the picture boundary's stored
    ObjectStyle (rotation test)."""
    db_path = tmp_path / "picture.qea"
    source = sqlite3.connect(TEST_DB)
    db = sqlite3.connect(db_path)
    try:
        for (table,) in source.execute("select name from sqlite_master where type='table' order by name"):
            if table in SCHEMA_TABLES:
                sql = source.execute("select sql from sqlite_master where name=?", (table,)).fetchone()[0]
                db.execute(sql)
        db.execute("insert into t_package (Package_ID, Name) values (1, 'KD09')")
        db.execute(
            "insert into t_diagram (Diagram_ID, Package_ID, Diagram_Type, Name, cx, cy, ShowForeign)"
            " values (1, 1, 'Custom', 'KD09', 1000, 800, 1)"
        )
        db.execute(
            "insert into t_image (ImageID, Name, Type, Image) values (777, 'pic', 'Bitmap', ?)",
            (make_png(),),
        )
        db.execute(
            "insert into t_image (ImageID, Name, Type, Image) values (888, 'emf', 'ENHMetafile', ?)",
            (EMF_BYTES,),
        )
        rows = (
            # (Object_ID, Name, Object_Type, NType, PDATA1, ObjectStyle, rect L,T,R,B)
            (10, "PicFrame", "Boundary", 0, None, boundary_style, (100, -100, 300, -300)),
            (11, "EmfFrame", "Boundary", 0, None, "DUID=BBBB2222;ImageID=888;", (400, -100, 560, -260)),
            (12, "NoImageFrame", "Boundary", 0, None, "DUID=CCCC3333;ImageID=0;", (700, -100, 820, -220)),
            (13, "ThumbA", "Text", 82, "201", "DUID=DDDD4444;", (100, -400, 340, -560)),
            (14, "ThumbB", "Text", 82, "202", "DUID=EEEE5555;", (400, -400, 640, -560)),
            (15, "ControlClass", "Class", 0, None, "DUID=FFFF6666;HideIcon=0;", (700, -400, 900, -560)),
        )
        for object_id, name, object_type, ntype, pdata1, style, (left, top, right, bottom) in rows:
            db.execute(
                "insert into t_object (Object_ID, Name, Object_Type, Package_ID, NType, PDATA1, ea_guid)"
                " values (?, ?, ?, 1, ?, ?, ?)",
                (object_id, name, object_type, ntype, pdata1, "{OBJ-%d}" % object_id),
            )
            db.execute(
                "insert into t_diagramobjects (Diagram_ID, Object_ID, RectLeft, RectTop, RectRight,"
                " RectBottom, Sequence, ObjectStyle) values (1, ?, ?, ?, ?, ?, ?, ?)",
                (object_id, left, top, right, bottom, object_id, style),
            )
        # Child diagrams previewed by the two NType=82 tiles, one class each.
        for diagram_id, diagram_name, object_id, child_name in (
            (201, "NestedA", 30, "AlphaA"),
            (202, "NestedB", 31, "BetaB"),
        ):
            db.execute(
                "insert into t_diagram (Diagram_ID, Package_ID, Diagram_Type, Name, cx, cy, ShowForeign)"
                " values (?, 1, 'Class', ?, 800, 600, 1)",
                (diagram_id, diagram_name),
            )
            db.execute(
                "insert into t_object (Object_ID, Name, Object_Type, Package_ID, ea_guid) values (?, ?, 'Class', 1, ?)",
                (object_id, child_name, "{OBJ-%d}" % object_id),
            )
            db.execute(
                "insert into t_diagramobjects (Diagram_ID, Object_ID, RectLeft, RectTop, RectRight,"
                " RectBottom, Sequence, ObjectStyle) values (?, ?, 40, -40, 240, -140, 1, ?)",
                (diagram_id, object_id, "DUID=OBJ%02d;HideIcon=0;" % object_id),
            )
        db.commit()
    finally:
        db.close()
        source.close()
    return db_path


def extract(db_path, diagram_id=1):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{Path(db_path).as_posix()}")
    try:
        return extractor.extract_by_id(diagram_id)
    finally:
        extractor.close()


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


def classed_groups(root, class_name):
    return [g for g in root.iter(f"{NS}g") if g.get("class") == class_name]


def picture_group(root, object_id):
    found = [g for g in classed_groups(root, "ea-picture") if g.get("data-object-id") == str(object_id)]
    assert len(found) == 1, f"expected one ea-picture group for {object_id}, found {len(found)}"
    return found[0]


def element_bbox(elements):
    lefts, tops, rights, bottoms = [], [], [], []
    for el in elements:
        x, y = float(el.get("x")), float(el.get("y"))
        lefts.append(x)
        tops.append(y)
        rights.append(x + float(el.get("width")))
        bottoms.append(y + float(el.get("height")))
    assert lefts, "no measurable geometry"
    return min(lefts), min(tops), max(rights), max(bottoms)


class TestKD09PictureExtraction:
    def test_boundary_picture_hydrates_png_blob_and_image_id(self, tmp_path):
        diagram = extract(build_fixture_db(tmp_path))
        node = next(n for n in diagram.nodes if n.object_id == 10)
        assert node.style.image_id == 777
        assert node.picture_data is not None and node.picture_data.startswith(PNG_MAGIC)
        # The token also stays in extra (stanag4817 no-op guarantee).
        assert node.style.extra.get("ImageID") == "777"

    def test_emf_blob_is_skipped(self, tmp_path):
        diagram = extract(build_fixture_db(tmp_path))
        node = next(n for n in diagram.nodes if n.object_id == 11)
        assert node.style.image_id == 888
        assert node.picture_data is None

    def test_image_id_zero_decodes_to_none(self, tmp_path):
        diagram = extract(build_fixture_db(tmp_path))
        node = next(n for n in diagram.nodes if n.object_id == 12)
        assert node.style.image_id is None
        assert node.picture_data is None

    def test_ntype82_text_nodes_carry_nested_diagrams(self, tmp_path):
        diagram = extract(build_fixture_db(tmp_path))
        thumbnails = [n for n in diagram.nodes if n.nested_diagram is not None]
        assert sorted(n.object_id for n in thumbnails) == [13, 14]
        by_id = {n.object_id: n for n in thumbnails}
        assert by_id[13].nested_diagram.diagram_id == 201
        assert by_id[13].nested_diagram.name == "NestedA"
        assert by_id[14].nested_diagram.diagram_id == 202
        assert by_id[14].nested_diagram.name == "NestedB"
        assert all(n.object_type == "Text" and n.ntype == 82 for n in thumbnails)
        # The control class carries neither picture nor thumbnail.
        control = next(n for n in diagram.nodes if n.object_id == 15)
        assert control.nested_diagram is None and control.picture_data is None


class TestKD09Rendering:
    def test_svg_carries_exactly_one_picture_and_two_thumbnails(self, tmp_path):
        diagram = extract(build_fixture_db(tmp_path))
        svg = render_svg(diagram, style=EA_STYLE)
        root = ET.fromstring(svg)
        assert len(classed_groups(root, "ea-picture")) == 1
        assert len(classed_groups(root, "ea-diagram-thumbnail")) == 2
        images = list(root.iter(f"{NS}image"))
        assert len(images) == 1
        # The single data URI is mirrored on href and xlink:href by the renderer.
        assert svg.count("data:image/png;base64,") == 2
        assert images[0].get("href").startswith("data:image/png;base64,")
        assert images[0].get("{http://www.w3.org/1999/xlink}href") == images[0].get("href")

    def test_picture_inset_within_boundary_frame(self, tmp_path):
        root = render(extract(build_fixture_db(tmp_path)))
        group = picture_group(root, 10)
        frame = group.find(f"{NS}g/{NS}rect") if group.find(f"{NS}g") is not None else group.find(f"{NS}rect")
        assert frame is not None, "picture group has no boundary frame rect"
        image = group.find(f".//{NS}image")
        assert image is not None
        frame_box = element_bbox([frame])
        image_box = element_bbox([image])
        assert (
            frame_box[0] <= image_box[0] and image_box[2] <= frame_box[2]
        ), f"image {image_box} spills frame {frame_box} horizontally"
        assert (
            frame_box[1] <= image_box[1] and image_box[3] <= frame_box[3]
        ), f"image {image_box} spills frame {frame_box} vertically"
        uri = image.get("href")
        assert uri.startswith("data:image/png;base64,")

    def test_emf_boundary_renders_no_image_element(self, tmp_path):
        root = render(extract(build_fixture_db(tmp_path)))
        emf_group = root.find(f".//{NS}g[@data-object-id='11']")
        assert emf_group is None or list(emf_group.iter(f"{NS}image")) == []

    def test_each_thumbnail_contains_nested_content(self, tmp_path):
        root = render(extract(build_fixture_db(tmp_path)))
        tiles = classed_groups(root, "ea-diagram-thumbnail")
        assert sorted(g.get("data-object-id") for g in tiles) == ["13", "14"]
        for tile in tiles:
            assert tile.find(f"{NS}rect") is not None, "thumbnail has no border tile"
            nested_nodes = tile.find(f".//{NS}g[@class='nested-nodes']")
            nested_connectors = tile.find(f".//{NS}g[@class='nested-connectors']")
            assert nested_nodes is not None and nested_connectors is not None
            assert nested_nodes.find(f"{NS}g") is not None, "nested-nodes has no rendered child node"
        # Each tile clips its child viewport with an object-scoped clip id.
        for oid in ("13", "14"):
            assert root.find(f".//{NS}clipPath[@id='ea-nested-clip-{oid}']") is not None


class TestKD09PictureRotation:
    def test_rot_token_extracts_rotation_and_emits_rotate_transform(self, tmp_path):
        diagram = extract(build_fixture_db(tmp_path, boundary_style="DUID=AAAA1111;ImageID=777;ROT=90;"))
        node = next(n for n in diagram.nodes if n.object_id == 10)
        assert node.picture_rotation == 90.0
        group = picture_group(render(diagram), 10)
        inner = group.find(f"{NS}g")
        assert inner is not None, "rotated picture group has no rotate wrapper"
        transform = inner.get("transform")
        assert transform.startswith("rotate(")
        assert float(transform[len("rotate(") :].split(",")[0]) == 90.0

    def test_no_rot_token_emits_no_rotate_transform(self, tmp_path):
        diagram = extract(build_fixture_db(tmp_path))
        node = next(n for n in diagram.nodes if n.object_id == 10)
        assert node.picture_rotation == 0.0
        group = picture_group(render(diagram), 10)
        assert all("rotate(" not in (el.get("transform") or "") for el in group.iter(f"{NS}g"))


class TestKD09NoOpOnPlainNodes:
    def test_control_node_and_diagram_free_of_picture_markup(self, tmp_path):
        root = render(extract(build_fixture_db(tmp_path)))
        control = root.find(f".//{NS}g[@class='node-class'][@data-object-id='15']")
        assert control is not None, "control class node group missing"
        assert classed_groups(control, "ea-picture") == []
        assert classed_groups(control, "ea-diagram-thumbnail") == []
        # Whole-diagram tally is unchanged by the control: one picture, two tiles.
        assert len(classed_groups(root, "ea-picture")) == 1
        assert len(classed_groups(root, "ea-diagram-thumbnail")) == 2
