"""Fidelity tests for EA ShowDetails diagram metadata in the native export.

Extraction is verified against copies of ``tests/data/nafv4.qea`` (the original
fixture is hash-checked); rendering is verified against synthetic diagrams so
no reference source database is required.
"""

import hashlib
import shutil
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_model import NativeDiagram, NativeDiagramNode, NativeObjectStyle
from eaidl.native_diagram_svg import _ea_text_width, render_svg

FIXTURE = Path(__file__).parent / "data" / "nafv4.qea"
SVG = "{http://www.w3.org/2000/svg}"
EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)
DEFAULT_STYLE = NativeDiagramStyleConfig()


def _copy(tmp_path):
    db = tmp_path / "copy.qea"
    shutil.copyfile(FIXTURE, db)
    return db


def _extract(db_path, diagram_id, mutate=None):
    if mutate is not None:
        con = sqlite3.connect(db_path)
        mutate(con)
        con.commit()
        con.close()
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{db_path}")
    try:
        return extractor.extract_by_id(diagram_id)
    finally:
        extractor.close()


def _fixture_hash():
    return hashlib.sha256(FIXTURE.read_bytes()).hexdigest()


def _node(oid=1, left=200, top=-200, right=320, bottom=-320, name="Widget"):
    return NativeDiagramNode(
        object_id=oid,
        name=name,
        object_type="Class",
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=NativeObjectStyle(),
    )


def _diagram(**updates):
    fields = {
        "diagram_id": 1,
        "name": "Diagram",
        "diagram_type": "Class",
        "canvas_width": 100,
        "canvas_height": 100,
        "nodes": [_node()],
    }
    fields.update(updates)
    return NativeDiagram(**fields)


def _detail_group(svg):
    return ET.fromstring(svg).find(f"{SVG}g[@id='ea-diagram-details']")


def _frame_rect(svg):
    rect = ET.fromstring(svg).find(f".//{SVG}g[@id='ea-page-frame']/{SVG}rect")
    return (
        float(rect.get("x")),
        float(rect.get("y")),
        float(rect.get("x")) + float(rect.get("width")),
        float(rect.get("y")) + float(rect.get("height")),
    )


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


class TestExtraction:
    def test_defaults_and_populated_row(self, tmp_path):
        # Diagram 3 stores ShowDetails=0, Version='1.0', Author='mmacias',
        # Package_ID=8 ('message', backed by a Package object stereotyped
        # DataModel).
        diagram = _extract(_copy(tmp_path), 3)
        assert diagram.show_details is False
        assert diagram.version == "1.0"
        assert diagram.author == "mmacias"
        assert diagram.package_name == "message"
        assert diagram.package_stereotype == "DataModel"

    def test_showdetails_flags_and_custom_version(self, tmp_path):
        db = _copy(tmp_path)

        def con_update(con, sql):
            con.execute(sql)

        diagram = _extract(db, 3, lambda con: con_update(con, "update t_diagram set ShowDetails=1 where Diagram_ID=3"))
        assert diagram.show_details is True

        diagram = _extract(
            db, 3, lambda con: con_update(con, "update t_diagram set ShowDetails=NULL where Diagram_ID=3")
        )
        assert diagram.show_details is False

        diagram = _extract(
            db,
            3,
            lambda con: con_update(con, "update t_diagram set ShowDetails=0, Version='2.5' where Diagram_ID=3"),
        )
        assert diagram.show_details is False
        assert diagram.version == "2.5"
        assert diagram.author == "mmacias"

    def test_owner_package_uses_diagram_package_id(self, tmp_path):
        db = _copy(tmp_path)
        con = sqlite3.connect(db)
        node_owner_names = {
            row[0]
            for row in con.execute(
                "select distinct p.Name from t_diagramobjects d"
                " join t_object o on o.Object_ID = d.Object_ID"
                " join t_package p on p.Package_ID = o.Package_ID"
                " where d.Diagram_ID = 3"
            )
        }
        con.close()
        # Diagram 3's displayed nodes live in 'message' and 'data'; repointing
        # the diagram row at 'types' (11) must not follow node ownership.
        assert node_owner_names == {"message", "data"}
        diagram = _extract(db, 3, lambda con: con.execute("update t_diagram set Package_ID=11 where Diagram_ID=3"))
        assert diagram.package_name == "types"
        assert diagram.package_stereotype == "DataModel"

    def test_missing_backing_package_object(self, tmp_path):
        db = _copy(tmp_path)

        def mutate(con):
            con.execute("update t_diagram set Package_ID=9 where Diagram_ID=3")
            con.execute("delete from t_object where Object_Type='Package' and PDATA1='9'")

        diagram = _extract(db, 3, mutate)
        assert diagram.package_name == "data"
        assert diagram.package_stereotype is None

    def test_missing_package_row(self, tmp_path):
        db = _copy(tmp_path)
        diagram = _extract(db, 3, lambda con: con.execute("update t_diagram set Package_ID=99999 where Diagram_ID=3"))
        assert diagram.package_name is None
        assert diagram.package_stereotype is None

    def test_deleted_owner_package_ignores_orphan_backing_object(self, tmp_path):
        db = _copy(tmp_path)
        diagram = _extract(db, 3, lambda con: con.execute("delete from t_package where Package_ID=8"))
        assert diagram.package_name is None
        assert diagram.package_stereotype is None

    def test_custom_metadata_comes_from_owner_and_diagram(self, tmp_path):
        def mutate(con):
            con.execute("update t_diagram set Package_ID=11, Author='Custom author', Version='4.2' where Diagram_ID=3")
            con.execute("update t_package set Name='Custom owner' where Package_ID=11")
            con.execute(
                "update t_object set Stereotype='Custom stereotype' where Object_Type='Package' and PDATA1='11'"
            )

        diagram = _extract(_copy(tmp_path), 3, mutate)
        assert (diagram.author, diagram.version) == ("Custom author", "4.2")
        assert (diagram.package_name, diagram.package_stereotype) == ("Custom owner", "Custom stereotype")

    def test_original_fixture_unchanged(self, tmp_path):
        before = _fixture_hash()
        db = _copy(tmp_path)
        _extract(
            db,
            3,
            lambda con: con.execute(
                "update t_diagram set ShowDetails=1, Version='9.9', Package_ID=404 where Diagram_ID=3"
            ),
        )
        assert _fixture_hash() == before


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


class TestRendering:
    def test_enabled_rows_values_and_style(self):
        diagram = _diagram(
            show_details=True,
            name="TopLevel",
            version="2.5",
            author="alice",
            package_name="data",
            package_stereotype="DataModel",
        )
        group = _detail_group(render_svg(diagram, style=EA_STYLE))
        assert group is not None
        texts = group.findall(f"{SVG}text")
        assert len(texts) == 8
        expected = [
            ("40", "29", "Name:"),
            ("80", "29", "TopLevel"),
            ("40", "40", "Package:"),
            ("80", "40", "«DataModel» data"),
            ("40", "51", "Version:"),
            ("80", "51", "2.5"),
            ("40", "62", "Author:"),
            ("80", "62", "alice"),
        ]
        for element, (x, y, text) in zip(texts, expected):
            assert (element.get("x"), element.get("y"), element.text) == (x, y, text)
            assert element.get("font-family") == EA_STYLE.font_family
            assert element.get("font-size") == "9.6"
            assert element.get("font-weight") == "normal"
            assert element.get("fill") == "#0000ff"

    def test_package_value_without_stereotype(self):
        diagram = _diagram(show_details=True, package_name="data", package_stereotype=None)
        group = _detail_group(render_svg(diagram, style=EA_STYLE))
        assert group.findall(f"{SVG}text")[3].text == "data"

    def test_missing_values_empty_labels_still_present(self):
        diagram = _diagram(show_details=True, author=None, version=None, package_name=None)
        group = _detail_group(render_svg(diagram, style=EA_STYLE))
        texts = group.findall(f"{SVG}text")
        labels = [t.text or "" for t in texts if t.get("x") == "40"]
        assert labels == ["Name:", "Package:", "Version:", "Author:"]
        assert [text or "" for text in (t.text for t in texts if t.get("x") == "80")] == ["Diagram", "", "", ""]

    def test_xml_escaping(self):
        tricky = 'A<&B>"quote"'
        diagram = _diagram(show_details=True, name=tricky)
        svg = render_svg(diagram, style=EA_STYLE)
        assert "A&lt;&amp;B&gt;" in svg
        assert _detail_group(svg).findall(f"{SVG}text")[1].text == tricky

    def test_group_is_not_editable(self):
        diagram = _diagram(show_details=True, package_name="data", package_stereotype="DataModel")
        group = _detail_group(render_svg(diagram, style=EA_STYLE))
        assert set(group.attrib) == {"id"}
        assert "data-" not in ET.tostring(group, encoding="unicode")

    def test_default_mode_ignores_metadata(self):
        diagram = _diagram(show_details=True, version="1.0", author="a", package_name="p", package_stereotype="s")
        svg = render_svg(diagram, style=DEFAULT_STYLE)
        assert _detail_group(svg) is None
        assert svg == render_svg(diagram.model_copy(update={"show_details": False}), style=DEFAULT_STYLE)

    def test_statechart_ignores_metadata(self):
        diagram = _diagram(
            diagram_type="Statechart",
            show_details=True,
            version="1.0",
            author="a",
            package_name="p",
            package_stereotype="s",
        )
        svg = render_svg(diagram, style=EA_STYLE)
        assert _detail_group(svg) is None
        assert svg == render_svg(diagram.model_copy(update={"show_details": False}), style=EA_STYLE)

    def test_disabled_svg_is_byte_identical_despite_metadata(self):
        with_values = _diagram(
            show_details=False,
            version="2.5",
            author="alice",
            package_name="data",
            package_stereotype="DataModel",
        )
        without_values = _diagram(show_details=False)
        assert render_svg(with_values, style=EA_STYLE) == render_svg(without_values, style=EA_STYLE)

    def test_frame_extends_for_long_metadata_without_clipping(self):
        long_package = "ExtremelyLongOwningPackageName" * 3
        diagram = _diagram(
            show_details=True,
            name="N",
            version="1.0",
            author="a",
            package_name=long_package,
            package_stereotype="DataModel",
        )
        svg = render_svg(diagram, style=EA_STYLE)
        frame_x, frame_y, frame_right, _ = _frame_rect(svg)
        # Metadata bounds (left 40, top 17) beat the node bounds (200, 200)
        # before the fixed 29/34 page margins are applied.
        assert frame_x == 40 - 29
        assert frame_y == 17 - 34
        value_width = _ea_text_width(f"«DataModel» {long_package}", 9.6)
        assert frame_right - 44 >= 80 + value_width
        # Nodes keep their stored position.
        assert f'x="{200}"' in svg or f'x="{200.0}"' in svg

    def test_anchor_stays_fixed_when_nodes_move(self):
        diagram = _diagram(show_details=True, package_name="data", package_stereotype="DataModel")
        moved = diagram.model_copy(
            update={
                "nodes": [
                    _node(left=700, top=-700, right=820, bottom=-820),
                ]
            }
        )
        static_svg, moved_svg = (render_svg(d, style=EA_STYLE) for d in (diagram, moved))
        # The frame follows the nodes, but the metadata block does not.
        assert _frame_rect(static_svg) != _frame_rect(moved_svg)

        def dumped(g):
            return sorted((tuple(sorted(el.attrib.items())), el.text) for el in g.iter() if el.tag == f"{SVG}text")

        assert dumped(_detail_group(static_svg)) == dumped(_detail_group(moved_svg))

    def test_render_does_not_mutate_input(self):
        diagram = _diagram(show_details=True, version="1.0", author="a", package_name="p", package_stereotype="s")
        before = diagram.model_dump()
        render_svg(diagram, style=EA_STYLE)
        assert diagram.model_dump() == before
