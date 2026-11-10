"""Tests for saved-colour fidelity in the native EA diagram pipeline.

Covers the raw global (``t_object`` / ``t_connector`` colour column) fields,
their precedence against placement styles, the EA-detail gradient/shadow
treatment, marker clones for explicitly coloured connectors, and per-slot
label colours.
"""

import re
import shutil
import sqlite3
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLabelPosition,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
    NativeSequenceMessage,
)
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)
RESPECTLESS_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=False)
DEFAULT_STYLE = NativeDiagramStyleConfig()


def cref(red: int, green: int, blue: int) -> int:
    """Windows COLORREF (0x00BBGGRR) for an RGB triple."""
    return red | (green << 8) | (blue << 16)


def make_node(name="Message", object_type="Class", left=0, top=0, right=160, bottom=-90, **updates):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=object_type,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=updates.pop("style", NativeObjectStyle()),
        **updates,
    )


def make_diagram(nodes, connectors=(), sequence_messages=(), name="Diagram", **updates):
    return NativeDiagram(
        diagram_id=1,
        name=name,
        diagram_type=updates.pop("diagram_type", "Class"),
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        connectors=list(connectors),
        sequence_messages=list(sequence_messages),
        **updates,
    )


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


def make_connector(connector_id=7, source=1, target=2, ctype="Association", **updates):
    style = updates.pop("style", NativeLinkStyle())
    geometry = updates.pop("geometry", NativeLinkGeometry())
    return NativeDiagramConnector(
        connector_id=connector_id,
        connector_type=ctype,
        source_object_id=source,
        target_object_id=target,
        style=style,
        geometry=geometry,
        **updates,
    )


def body_rect(group):
    """The real (untagged) body rect of a node group, skipping the shadow."""
    return next(rect for rect in group.findall(NS + "rect") if rect.get("class") != "ea-node-shadow")


def markers_in(root):
    return root.findall(f".//{NS}defs/{NS}marker")


def marker_by_id(root, marker_id):
    return next(marker for marker in markers_in(root) if marker.get("id") == marker_id)


def gradient_stop(root, marker_id=""):
    return root.find(f".//{NS}linearGradient[@id='ea-fill-{marker_id}']/{NS}stop")


# ---------------------------------------------------------------------------
# Raw extraction of global colours from the database
# ---------------------------------------------------------------------------


class TestExtractorRawGlobalColours:
    @staticmethod
    def _first_placed_link(db_path):
        with sqlite3.connect(db_path) as connection:
            rows = connection.execute(
                "SELECT dl.DiagramID, dl.ConnectorID, c.Start_Object_ID, c.End_Object_ID "
                "FROM t_diagramlinks dl JOIN t_connector c ON c.Connector_ID = dl.ConnectorID "
                "ORDER BY dl.DiagramID, dl.ConnectorID"
            ).fetchall()
            for diagram_id, connector_id, start_id, end_id in rows:
                placed = connection.execute(
                    "SELECT Object_ID FROM t_diagramobjects WHERE Diagram_ID = ? AND Object_ID IN (?, ?)",
                    (diagram_id, start_id, end_id),
                ).fetchall()
                if len(placed) == 2:
                    return diagram_id, connector_id, start_id, end_id
        raise AssertionError("fixture has no link whose endpoints are both placed")

    @pytest.fixture
    def coloured_db(self, tmp_path):
        db = tmp_path / "colours.qea"
        shutil.copy(Path(__file__).parent / "data" / "nafv4.qea", db)
        diagram_id, connector_id, start_id, end_id = self._first_placed_link(db)
        with sqlite3.connect(db) as connection:
            # placement ObjectStyle stays untouched: BCol/LCol remain unset.
            connection.execute(
                "UPDATE t_object SET Backcolor=0, Bordercolor=?, Fontcolor=? WHERE Object_ID=?",
                (cref(255, 0, 0), cref(0x56, 0x34, 0x12), start_id),
            )
            connection.execute("UPDATE t_object SET Backcolor=16711680, Bordercolor=NULL WHERE Object_ID=?", (end_id,))
            connection.execute(
                "UPDATE t_connector SET LineColor=? WHERE Connector_ID=?", (cref(0x56, 0x34, 0x12), connector_id)
            )
        return db, diagram_id, connector_id, start_id, end_id

    def _extract(self, db, diagram_id):
        extractor = NativeDiagramExtractor.from_url(f"sqlite:///{db}")
        try:
            return extractor.extract_by_id(diagram_id)
        finally:
            extractor.close()

    def test_global_node_and_link_colours_are_extracted(self, coloured_db):
        db, diagram_id, connector_id, start_id, end_id = coloured_db
        diagram = self._extract(db, diagram_id)
        start = next(node for node in diagram.nodes if node.object_id == start_id)
        end = next(node for node in diagram.nodes if node.object_id == end_id)
        connector = next(conn for conn in diagram.connectors if conn.connector_id == connector_id)
        assert start.default_background_color == 0
        assert start.default_line_color == cref(255, 0, 0)
        assert start.default_font_color == cref(0x56, 0x34, 0x12)
        assert end.default_background_color == 16711680
        assert connector.default_color == cref(0x56, 0x34, 0x12)

    def test_null_is_unset_and_zero_is_black(self, coloured_db):
        db, diagram_id, _connector_id, start_id, end_id = coloured_db
        diagram = self._extract(db, diagram_id)
        end = next(node for node in diagram.nodes if node.object_id == end_id)
        start = next(node for node in diagram.nodes if node.object_id == start_id)
        assert start.default_background_color == 0  # 0 is a real colour (black), not "unset"
        assert end.default_line_color == -1  # NULL Bordercolor reads as unset
        uncoloured = next(node for node in diagram.nodes if node.object_id not in (start_id, end_id))
        assert uncoloured.default_background_color == -1

    def test_raw_placement_defaults_are_not_replaced_by_globals(self, coloured_db):
        db, diagram_id, _connector_id, start_id, _end_id = coloured_db
        diagram = self._extract(db, diagram_id)
        start = next(node for node in diagram.nodes if node.object_id == start_id)
        # The fixture stores no BCol/LCol; extraction must keep -1, not the global.
        assert start.style.background_color == -1
        assert start.style.line_color == -1
        assert start.default_background_color == 0  # stored separately, raw

    def test_uncopied_connector_default_colour_is_minus_one(self, coloured_db):
        db, diagram_id, connector_id, _start_id, _end_id = coloured_db
        diagram = self._extract(db, diagram_id)
        others = [conn for conn in diagram.connectors if conn.connector_id != connector_id]
        assert others and all(conn.default_color == -1 for conn in others)


# ---------------------------------------------------------------------------
# Placement > global > theme precedence
# ---------------------------------------------------------------------------


class TestRenderColourPrecedence:
    @pytest.mark.parametrize("placement_colour,expected", [(-1, "#0c2238"), (cref(255, 0, 0), "#ff0000")])
    def test_compact_border_honours_placement_before_global(self, placement_colour, expected):
        node = make_node(
            default_line_color=cref(12, 34, 56),
            style=NativeObjectStyle(line_color=placement_colour),
        )
        root = render(make_diagram([node]), style=NativeDiagramStyleConfig(compact_nodes=True))
        assert body_rect(root.find(f".//{NS}g[@class='node-class']")).get("stroke") == expected

    def test_state_background_honours_global_colour_without_a_gradient(self):
        node = make_node(object_type="State", default_background_color=cref(12, 34, 56))
        root = render(make_diagram([node], diagram_type="Statechart"))
        assert body_rect(root.find(f".//{NS}g[@class='node-state']")).get("fill") == "#0c2238"

    @pytest.mark.parametrize("placement_colour,global_colour", [(-1, cref(255, 0, 0)), (cref(0, 255, 0), -1)])
    def test_part_palette_optout_preserves_configured_part_background(self, placement_colour, global_colour):
        node = make_node(
            object_type="Part",
            default_background_color=global_colour,
            style=NativeObjectStyle(background_color=placement_colour),
        )
        configured = NativeDiagramStyleConfig(respect_ea_colors=False, part_bg_color="#123456", node_bg_color="#abcdef")
        root = render(make_diagram([node]), style=configured)
        assert body_rect(root.find(f".//{NS}g[@class='node-class']")).get("fill") == "#123456"

    def test_global_colours_apply_when_placement_unset(self):
        node = make_node(default_background_color=cref(0, 255, 0), default_line_color=cref(255, 0, 0))
        body = body_rect(render(make_diagram([node])).find(f".//{NS}g[@class='node-class']"))
        assert body.get("fill") == "url(#ea-fill-00ff00)"
        assert gradient_stop(render(make_diagram([node])), "00ff00").get("stop-color") == "#00ff00"
        assert body.get("stroke") == "#ff0000"

    def test_explicit_placement_beats_global(self):
        node = make_node(
            default_background_color=cref(0, 0, 255),
            default_line_color=cref(0, 255, 0),
            style=NativeObjectStyle(background_color=cref(255, 0, 0), line_color=cref(255, 0, 255)),
        )
        body = body_rect(render(make_diagram([node])).find(f".//{NS}g[@class='node-class']"))
        assert body.get("fill") == "url(#ea-fill-ff0000)"
        assert body.get("stroke") == "#ff00ff"

    def test_black_zero_global_is_rendered_as_black(self):
        node = make_node(default_background_color=0, default_line_color=0)
        body = body_rect(render(make_diagram([node])).find(f".//{NS}g[@class='node-class']"))
        assert body.get("fill") == "url(#ea-fill-000000)"
        assert body.get("stroke") == "#000000"

    def test_palette_optout_disables_saved_colours(self):
        node = make_node(
            default_background_color=cref(0, 255, 0),
            default_line_color=cref(255, 0, 0),
            style=NativeObjectStyle(background_color=cref(255, 0, 0), line_color=cref(0, 0, 255)),
        )
        root = render(make_diagram([node]), style=RESPECTLESS_STYLE)
        body = body_rect(root.find(f".//{NS}g[@class='node-class']"))
        assert body.get("fill") == "#ffffff"
        assert body.get("stroke") == RESPECTLESS_STYLE.node_border_color
        assert root.findall(f".//{NS}defs/{NS}linearGradient") == []

    def test_fragment_border_falls_back_to_config_when_opted_out(self):
        fragment = make_node(name="frag", object_type="InteractionFragment", default_line_color=cref(9, 9, 9))
        root = render(make_diagram([fragment], diagram_type="Sequence"), style=RESPECTLESS_STYLE)
        assert root.find(f".//{NS}g[@class='fragment']/{NS}rect").get("stroke") == RESPECTLESS_STYLE.node_border_color

    def test_package_border_falls_back_to_config_when_opted_out(self):
        package = make_node(name="pkg", object_type="Package", default_line_color=cref(9, 9, 9))
        root = render(make_diagram([package]), style=RESPECTLESS_STYLE)
        assert (
            body_rect(root.find(f".//{NS}g[@class='node-package']")).get("stroke")
            == RESPECTLESS_STYLE.node_border_color
        )

    def test_note_border_keeps_optout(self):
        note = make_node(name="note", object_type="Note", default_line_color=cref(9, 9, 9))
        root = render(make_diagram([note], diagram_type="Sequence"), style=RESPECTLESS_STYLE)
        polygons = root.findall(f".//{NS}g[@class='node-note']/{NS}polygon")
        assert polygons and all(p.get("stroke") == RESPECTLESS_STYLE.note_border_color for p in polygons)

    def test_note_border_honours_saved_line_colour(self):
        note = make_node(name="note", object_type="Note", style=NativeObjectStyle(line_color=cref(255, 0, 0)))
        root = render(make_diagram([note], diagram_type="Sequence"))
        polygons = root.findall(f".//{NS}g[@class='node-note']/{NS}polygon")
        assert polygons and all(p.get("stroke") == "#ff0000" for p in polygons)

    def test_interaction_frame_background_honours_saved_fill(self):
        fragment = make_node(
            name="frag", object_type="InteractionFragment", style=NativeObjectStyle(background_color=cref(10, 20, 30))
        )
        root = render(make_diagram([fragment], diagram_type="Sequence"))
        assert root.find(f".//{NS}g[@class='fragment']/{NS}rect").get("fill") == "#0a141e"

    def test_interaction_frame_default_stays_transparent(self):
        fragment = make_node(name="frag", object_type="InteractionFragment")
        root = render(make_diagram([fragment], diagram_type="Sequence"))
        assert root.find(f".//{NS}g[@class='fragment']/{NS}rect").get("fill") == "none"


# ---------------------------------------------------------------------------
# Global font colour and rich-text precedence
# ---------------------------------------------------------------------------


class TestNodeFontColour:
    @pytest.mark.parametrize("compact", [False, True])
    def test_global_font_colour_applies_to_non_detail_class_labels(self, compact):
        node = make_node(
            name="Vehicle",
            stereotype="ResourceArtifact",
            display_context="Platform",
            attributes=[NativeDiagramAttribute(name="speed", type="float")],
            default_font_color=cref(12, 34, 56),
        )
        root = render(make_diagram([node]), style=NativeDiagramStyleConfig(compact_nodes=compact))
        texts = root.findall(f".//{NS}g[@class='node-class']//{NS}text")
        labels = {text.text for text in texts}
        assert "Vehicle" in labels
        if compact:
            assert "Platform" in labels
        else:
            assert "«ResourceArtifact»" in labels
            assert "+ speed : float" in labels
        assert all(text.get("fill") == "#0c2238" for text in texts)

    def test_global_font_colour_applies_to_resource_role_header(self):
        node = make_node(
            name="sensor",
            object_type="Part",
            stereotype="ResourceRole",
            classifier_name="Radar",
            default_font_color=cref(12, 34, 56),
        )
        texts = render(make_diagram([node])).findall(f".//{NS}g[@class='node-class']/{NS}text")
        assert {text.text for text in texts} == {"«ResourceRole»", "sensor / Radar"}
        assert all(text.get("fill") == "#0c2238" for text in texts)

    def test_global_font_colour_applies_to_non_detail_lifeline_labels(self):
        node = make_node(
            name="sensor",
            object_type="Part",
            stereotype="ResourceRole",
            default_font_color=cref(12, 34, 56),
            bottom=-300,
        )
        root = render(make_diagram([node], diagram_type="Sequence"), style=DEFAULT_STYLE)
        texts = root.findall(f".//{NS}g[@class='lifeline']/{NS}text")
        assert {text.text for text in texts} == {"«ResourceRole»", "sensor"}
        assert all(text.get("fill") == "#0c2238" for text in texts)

    @pytest.mark.parametrize(
        "object_type,diagram_type,group_class",
        [("Package", "Class", "node-package"), ("State", "Statechart", "node-state")],
    )
    def test_global_font_colour_applies_to_visible_element_notes(self, object_type, diagram_type, group_class):
        node = make_node(
            name="Tracked",
            object_type=object_type,
            note_text="Visible documentation",
            style=NativeObjectStyle(extra={"Notes": "1"}),
            default_font_color=cref(12, 34, 56),
        )
        root = render(make_diagram([node], diagram_type=diagram_type))
        texts = root.findall(f".//{NS}g[@class='{group_class}']/{NS}text")
        assert "Visible documentation" in {"".join(text.itertext()) for text in texts}
        assert all(text.get("fill") == "#0c2238" for text in texts)

    def test_global_font_colour_overrides_text_fallback(self):
        node = make_node(default_font_color=cref(12, 34, 56))
        texts = render(make_diagram([node])).findall(f".//{NS}g[@class='node-class']/{NS}text")
        assert texts and all(t.get("fill") == "#0c2238" for t in texts)

    def test_rich_text_run_colour_wins_over_global_font(self):
        note = make_node(
            name="note",
            object_type="Note",
            note_text='<p>plain <font color="#123456">styled run</font></p>',
            default_font_color=cref(255, 0, 0),
        )
        root = render(make_diagram([note], diagram_type="Sequence"))
        labels = root.findall(f".//{NS}g[@class='node-note']/{NS}text")
        base = next(label for label in labels if label.get("fill") == "#ff0000")
        run = base.find(f"{NS}tspan")
        assert run is not None and run.get("fill") == "#123456"

    def test_respect_false_keeps_theme_text_colour(self):
        node = make_node(default_font_color=cref(12, 34, 56))
        texts = render(make_diagram([node]), style=RESPECTLESS_STYLE).findall(f".//{NS}g[@class='node-class']/{NS}text")
        assert texts and all(t.get("fill") == "#2c5282" for t in texts)


# ---------------------------------------------------------------------------
# Connector colours and marker clones
# ---------------------------------------------------------------------------


class TestConnectorMarkerClones:
    def _diagram(self, connectors):
        src = make_node(name="A", object_id=1, left=0, right=100, top=0, bottom=-60)
        tgt = make_node(name="B", object_id=2, left=300, right=400, top=0, bottom=-60)
        return make_diagram([src, tgt], connectors)

    def test_explicit_placement_colour_recolours_line_and_marker(self):
        conn = make_connector(style=NativeLinkStyle(color=cref(0x56, 0x34, 0x12)), direction="Source -> Destination")
        root = render(self._diagram([conn]))
        path = root.find(f".//{NS}g[@class='connector']/{NS}path")
        assert path.get("stroke") == "#563412"
        assert path.get("marker-end") == "url(#arrow-open-563412)"
        clone = marker_by_id(root, "arrow-open-563412")
        polyline = clone.find(f"{NS}polyline")
        assert polyline.get("stroke") == "#563412"
        assert polyline.get("fill") == "none"  # chevrons stay hollow
        # geometry identical to the base marker; only colours differ
        base_polyline = marker_by_id(root, "arrow-open").find(f"{NS}polyline")
        assert polyline.get("points") == base_polyline.get("points")
        assert {k: v for k, v in clone.attrib.items()} | {"id": ""} == {
            k: v for k, v in marker_by_id(root, "arrow-open").attrib.items()
        } | {"id": ""}
        # the untouched base marker keeps the theme stroke
        assert base_polyline.get("stroke") == "#69738c"

    def test_global_line_colour_drives_the_same_clone(self):
        conn = make_connector(default_color=cref(0, 0, 255), direction="Source -> Destination")
        root = render(self._diagram([conn]))
        path = root.find(f".//{NS}g[@class='connector']/{NS}path")
        assert path.get("stroke") == "#0000ff"
        assert path.get("marker-end") == "url(#arrow-open-0000ff)"

    def test_placement_beats_global_colour(self):
        conn = make_connector(
            default_color=cref(0, 0, 255),
            style=NativeLinkStyle(color=cref(255, 0, 0)),
            direction="Source -> Destination",
        )
        path = render(self._diagram([conn])).find(f".//{NS}g[@class='connector']/{NS}path")
        assert path.get("stroke") == "#ff0000"
        assert path.get("marker-end") == "url(#arrow-open-ff0000)"

    def test_generalization_clone_keeps_hollow_interior(self):
        conn = make_connector(ctype="Generalization", style=NativeLinkStyle(color=cref(0x56, 0x34, 0x12)))
        root = render(self._diagram([conn]))
        path = root.find(f".//{NS}g[@class='connector']/{NS}path")
        assert path.get("marker-end") == "url(#arrow-generalization-563412)"
        polygon = marker_by_id(root, "arrow-generalization-563412").find(f"{NS}polygon")
        assert polygon.get("stroke") == "#563412"
        assert polygon.get("fill") == "#faf1ec"  # EA-detail hollow background

    def test_filled_diamond_follows_the_line_hollow_stays(self):
        composite = make_connector(
            connector_id=11, ctype="Composition", target_is_aggregate=2, style=NativeLinkStyle(color=cref(0, 200, 100))
        )
        shared = make_connector(
            connector_id=12, ctype="Association", source_is_aggregate=1, style=NativeLinkStyle(color=cref(0, 200, 100))
        )
        root = render(self._diagram([composite, shared]))
        filled = marker_by_id(root, "diamond-filled-end-00c864").find(f"{NS}polygon")
        assert filled.get("stroke") == "#00c864" and filled.get("fill") == "#00c864"
        open_ = marker_by_id(root, "diamond-open-start-00c864").find(f"{NS}polygon")
        assert open_.get("stroke") == "#00c864" and open_.get("fill") == "#faf1ec"

    def test_clone_order_is_sorted_by_colour_not_model_order(self):
        orange = make_connector(
            connector_id=21, style=NativeLinkStyle(color=cref(0xEA, 0x7D, 0x00)), direction="Source -> Destination"
        )
        blue = make_connector(
            connector_id=22, style=NativeLinkStyle(color=cref(0, 0, 255)), direction="Source -> Destination"
        )
        ids = [marker.get("id") for marker in markers_in(render(self._diagram([orange, blue])))]
        clones = [marker_id for marker_id in ids if re.fullmatch(r"arrow-open-[0-9a-f]{6}", marker_id)]
        assert clones == ["arrow-open-0000ff", "arrow-open-ea7d00"]

    def test_uncoloured_connectors_do_not_clone(self):
        root = render(self._diagram([make_connector(direction="Source -> Destination")]))
        assert not [m for m in markers_in(root) if re.fullmatch(r"arrow-open(-start)?-[0-9a-f]{6}", m.get("id"))]

    def test_stateflow_global_colour_keeps_cancel_base_marker(self):
        src = make_node(name="s", object_type="StateNode", object_id=1, left=0, right=20, top=0, bottom=-20)
        tgt = make_node(name="t", object_type="State", object_id=2, left=300, right=400, top=0, bottom=-60)
        conn = NativeDiagramConnector(
            connector_id=31,
            connector_type="StateFlow",
            source_object_id=1,
            target_object_id=2,
            transition_event="TaskAdminActionEnum.CANCEL",
            default_color=cref(0, 255, 0),
            style=NativeLinkStyle(),
            geometry=NativeLinkGeometry(),
        )
        root = render(make_diagram([src, tgt], [conn], diagram_type="Statechart"))
        path = root.find(f".//{NS}g[@class='connector']/{NS}path")
        assert path.get("stroke") == "#00ff00"
        # legacy CANCEL selection picks the orange cancel arrow; the global
        # colour only provides the recoloured clone of that same base.
        assert path.get("marker-end") == "url(#arrow-state-cancel-00ff00)"
        assert marker_by_id(root, "arrow-state-cancel") is not None
        assert marker_by_id(root, "arrow-state-cancel-00ff00").find(f"{NS}polyline").get("stroke") == "#00ff00"

    def test_stateflow_global_red_without_event_clones_plain_state_arrow(self):
        src = make_node(name="s", object_type="State", object_id=1, left=0, right=100, top=0, bottom=-40)
        tgt = make_node(name="t", object_type="State", object_id=2, left=300, right=400, top=0, bottom=-60)
        conn = NativeDiagramConnector(
            connector_id=32,
            connector_type="StateFlow",
            source_object_id=1,
            target_object_id=2,
            transition_event="go",
            default_color=255,
            style=NativeLinkStyle(),
            geometry=NativeLinkGeometry(),
        )
        root = render(make_diagram([src, tgt], [conn], diagram_type="Statechart"))
        path = root.find(f".//{NS}g[@class='connector']/{NS}path")
        assert path.get("stroke") == "#ff0000"
        assert path.get("marker-end") == "url(#arrow-state-ff0000)"
        assert not any(marker.get("id") == "arrow-state-action-ff0000" for marker in markers_in(root))


# ---------------------------------------------------------------------------
# Label-slot CLR
# ---------------------------------------------------------------------------


class TestLabelSlotColours:
    @pytest.mark.parametrize(
        "respect,expected_top,expected_bottom", [(True, "#010203", "#040506"), (False, "#2c5282", "#2c5282")]
    )
    def test_information_flow_middle_label_colours(self, respect, expected_top, expected_bottom):
        diagram = self._association(LMT=cref(1, 2, 3), LMB=cref(4, 5, 6))
        diagram.connectors[0] = diagram.connectors[0].model_copy(
            update={"connector_type": "InformationFlow", "top_mid_label": "sensor data", "bottom_mid_label": "«flow»"}
        )
        configured = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=respect)
        fills = self._fills_by_text(render(diagram, style=configured))
        assert fills["sensor data"] == expected_top
        assert fills["«flow»"] == expected_bottom

    @pytest.mark.parametrize("respect,expected", [(True, "#010203"), (False, "#595959")])
    def test_state_flow_event_uses_top_middle_slot_colour(self, respect, expected):
        src = make_node(name="Idle", object_type="State", object_id=1, left=0, right=100, bottom=-60)
        tgt = make_node(name="Active", object_type="State", object_id=2, left=300, right=400, bottom=-60)
        connector = make_connector(
            ctype="StateFlow",
            transition_event="detected",
            geometry=NativeLinkGeometry(labels={"LMT": NativeLabelPosition(color=cref(1, 2, 3), ox=17, oy=9, cx=20)}),
        )
        diagram = make_diagram([src, tgt], [connector], diagram_type="Statechart")
        configured = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=respect)
        fills = self._fills_by_text(render(diagram, style=configured))
        assert fills["detected"] == expected

    def _association(self, **label_colours):
        geometry = NativeLinkGeometry(
            labels={
                slot: NativeLabelPosition(color=colour)
                for slot, colour in {
                    "LMT": -1,
                    "LMB": -1,
                    "LLT": -1,
                    "LLB": -1,
                    "LRT": -1,
                    "LRB": -1,
                    **label_colours,
                }.items()
            }
        )
        src = make_node(name="A", object_id=1, left=0, right=100, top=0, bottom=-60)
        tgt = make_node(name="B", object_id=2, left=300, right=400, top=0, bottom=-60)
        conn = make_connector(
            source_role="origin",
            target_role="uses",
            source_cardinality="1",
            target_cardinality="0..1",
            name="assoc",
            stereotype="facet",
            geometry=geometry,
            style=NativeLinkStyle(),
        )
        return make_diagram([src, tgt], [conn])

    def _fills_by_text(self, root):
        fills = {}
        for group in root.findall(f".//{NS}g[@class='connector']"):
            for text in group.findall(f"{NS}text"):
                fills[text.text] = text.get("fill")
        return fills

    def test_per_slot_clr_is_honoured(self):
        root = render(
            self._association(
                **{
                    "LMT": cref(1, 2, 3),
                    "LLT": cref(4, 5, 6),
                    "LLB": cref(7, 8, 9),
                    "LRT": cref(10, 11, 12),
                    "LRB": cref(13, 14, 15),
                    "LMB": cref(16, 17, 18),
                }
            )
        )
        fills = self._fills_by_text(root)
        assert fills["assoc"] == "#010203"
        assert fills["+origin"] == "#040506"
        assert fills["1"] == "#070809"
        assert fills["+uses"] == "#0a0b0c"
        assert fills["0..1"] == "#0d0e0f"
        assert fills["\u00abfacet\u00bb"] == "#101112"

    def test_negative_clr_falls_back_to_the_palette(self):
        fills = self._fills_by_text(render(self._association()))
        assert fills["assoc"] == "#595959"
        assert fills["+origin"] == "#595959"

    def test_respect_false_disables_slot_clr(self):
        root = render(self._association(LMT=cref(1, 2, 3)), style=RESPECTLESS_STYLE)
        assert self._fills_by_text(root)["assoc"] == "#2c5282"


# ---------------------------------------------------------------------------
# Sequence message colours
# ---------------------------------------------------------------------------


class TestSequenceMessageColours:
    def _diagram(self, message):
        lifeline = make_node(name="A", object_type="Part", left=0, right=100, top=0, bottom=-300)
        other = make_node(name="B", object_type="Part", object_id=2, left=300, right=400, top=0, bottom=-300)
        return make_diagram([lifeline, other], sequence_messages=[message], diagram_type="Sequence")

    def _message(self, **updates):
        return NativeSequenceMessage(
            connector_id=31,
            name="go()",
            source_object_id=1,
            target_object_id=2,
            start_x=50,
            start_y=-100,
            end_x=350,
            end_y=-100,
            **updates,
        )

    def test_saved_message_colour_recolours_arrow(self):
        root = render(self._diagram(self._message(color=cref(0xEA, 0x7D, 0x00))))
        path = root.find(f".//{NS}g[@class='seq-message']/{NS}path")
        assert path.get("stroke") == "#ea7d00"
        assert path.get("marker-end") == "url(#arrow-sequence-ea7d00)"
        polygon = marker_by_id(root, "arrow-sequence-ea7d00").find(f"{NS}polygon")
        assert polygon.get("stroke") == "#ea7d00" and polygon.get("fill") == "#ea7d00"

    def test_return_message_uses_the_return_clone(self):
        root = render(self._diagram(self._message(color=255, is_return=True)))
        path = root.find(f".//{NS}g[@class='seq-message']/{NS}path")
        assert path.get("stroke") == "#ff0000"
        assert path.get("marker-end") == "url(#arrow-sequence-return-ff0000)"
        polyline = marker_by_id(root, "arrow-sequence-return-ff0000").find(f"{NS}polyline")
        assert polyline.get("stroke") == "#ff0000" and polyline.get("fill") == "none"

    def test_labels_use_the_black_default_ink(self):
        root = render(self._diagram(self._message(color=cref(0xEA, 0x7D, 0x00))))
        labels = root.findall(f".//{NS}g[@class='seq-message']/{NS}text")
        assert labels and all(t.get("fill") == "#000000" for t in labels)

    def test_uncoloured_message_keeps_the_default_marker(self):
        root = render(self._diagram(self._message()))
        path = root.find(f".//{NS}g[@class='seq-message']/{NS}path")
        assert path.get("marker-end") == "url(#arrow-sequence)"
        assert not [m for m in markers_in(root) if re.fullmatch(r"arrow-sequence(-return)?-[0-9a-f]{6}", m.get("id"))]


# ---------------------------------------------------------------------------
# Theme gradients, shadows and the extended EA-detail palette
# ---------------------------------------------------------------------------


class TestThemeGradientsAndShadows:
    def test_stereotype_bodies_get_one_gradient_with_ea_stops(self):
        node = make_node(name="elt", stereotype="DataElement")
        root = render(make_diagram([node]))
        body = body_rect(root.find(f".//{NS}g[@class='node-class']"))
        assert body.get("fill") == "url(#ea-fill-ef7d00)"
        assert root.findall(f".//{NS}rect[@class='ea-theme-gradient']") == []  # no overlay rects
        gradients = root.findall(f".//{NS}defs/{NS}linearGradient")
        assert len(gradients) == 1
        gradient = gradients[0]
        assert gradient.get("id") == "ea-fill-ef7d00"
        assert gradient.get("x1") == "0%" and gradient.get("x2") == "100%" and gradient.get("y1") == gradient.get("y2")
        stops = gradient.findall(f"{NS}stop")
        assert [(s.get("offset"), s.get("stop-color")) for s in stops] == [
            ("0%", "#ef7d00"),
            ("20%", "#ef7d00"),
            ("100%", "#cf6c00"),
        ]

    def test_white_bodies_exclude_gradients(self):
        root = render(make_diagram([make_node()]))
        assert root.findall(f".//{NS}defs/{NS}linearGradient") == []
        assert body_rect(root.find(f".//{NS}g[@class='node-class']")).get("fill") == "#ffffff"

    def test_unused_gradients_and_clones_are_not_emitted(self):
        # A node painted elsewhere in the same module must not leak defs: the
        # isolated render below has no gradient even though another render
        # used the same colour moments before (see TestIsolation).
        root = render(make_diagram([make_node()]))
        assert root.find(f".//{NS}defs/{NS}linearGradient") is None

    def test_detail_card_shadow_is_a_direct_rect_before_the_body(self):
        root = render(make_diagram([make_node()]))
        group = root.find(f".//{NS}g[@class='node-class']")
        children = list(group)
        shadow = next(index for index, child in enumerate(children) if child.get("class") == "ea-node-shadow")
        assert children[shadow].tag == NS + "rect"
        assert children[shadow + 1] is body_rect(group)  # no wrapper group, painted first
        shadow_rect = children[shadow]
        body = body_rect(group)
        assert float(shadow_rect.get("x")) == float(body.get("x")) + 3
        assert float(shadow_rect.get("y")) == float(body.get("y")) + 3
        assert shadow_rect.get("width") == body.get("width") and shadow_rect.get("height") == body.get("height")
        assert shadow_rect.get("fill") == "#d1d1d1" and shadow_rect.get("stroke") == "none"

    def test_activity_and_action_shadows_match_corner_radius(self):
        activity = make_node(name="act", object_type="Activity", object_id=1, left=0, right=140, top=0, bottom=-50)
        action = make_node(name="run", object_type="Action", object_id=2, left=200, right=340, top=0, bottom=-50)
        root = render(make_diagram([activity, action], diagram_type="Custom"))
        shadows = root.findall(f".//{NS}rect[@class='ea-node-shadow']")
        assert len(shadows) == 2
        assert {(s.get("rx"), s.get("fill"), float(s.get("x"))) for s in shadows} == {
            ("13", "#bababa", 3.0),
            ("11", "#bababa", 203.0),
        }

    def test_default_style_adds_no_shadows_or_gradients(self):
        node = make_node(stereotype="DataElement")
        root = render(make_diagram([node], diagram_type="Custom"), style=DEFAULT_STYLE)
        assert root.findall(f".//{NS}rect[@class='ea-node-shadow']") == []
        assert root.findall(f".//{NS}defs/{NS}linearGradient") == []
        assert body_rect(root.find(f".//{NS}g[@class='node-class']")).get("fill") == "#ffffff"

    def test_respect_false_adds_no_shadows(self):
        root = render(make_diagram([make_node()]), style=RESPECTLESS_STYLE)
        assert root.findall(f".//{NS}rect[@class='ea-node-shadow']") == []

    def test_proxy_and_statemachine_symbols_stay_shadowless(self):
        proxy = make_node(name="p", object_type="ProxyConnector", object_id=1)
        machine = make_node(name="stm", object_type="StateMachine", object_id=2, stereotype="ResourceStateDescription")
        root = render(make_diagram([proxy, machine]))
        assert root.findall(f".//{NS}rect[@class='ea-node-shadow']") == []
        state_machine_group = next(
            group for group in root.findall(f".//{NS}g[@class='node-class']") if group.get("data-object-id") == "2"
        )
        # The rounded state-machine symbol uses its profile fill without a shadow.
        assert body_rect(state_machine_group).get("fill") == "url(#ea-fill-ef7d00)"
        assert body_rect(state_machine_group).get("rx") == "20"
        assert root.find(f".//{NS}defs/{NS}linearGradient[@id='ea-fill-ef7d00']") is not None

    def test_lifeline_head_is_graded_without_disturbing_the_head(self):
        lifeline = make_node(
            name="A", object_type="Part", stereotype="ResourceRole", left=0, right=100, top=0, bottom=-300
        )
        other = make_node(name="B", object_type="Part", object_id=2, left=300, right=400, top=0, bottom=-300)
        root = render(make_diagram([lifeline, other], diagram_type="Sequence"))
        head = root.find(f".//{NS}g[@class='lifeline']/{NS}rect[@stroke='#9a8484']")
        assert head.get("fill") == "url(#ea-fill-ff9b37)"
        assert root.findall(f".//{NS}rect[@class='ea-theme-gradient']") == []
        assert gradient_stop(root, "ff9b37").get("stop-color") == "#ff9b37"

    def test_package_body_is_graded_tab_stays_flat(self):
        package = make_node(
            name="pkg",
            object_type="Package",
            stereotype="ArchitecturalDescription",
            left=0,
            right=200,
            top=0,
            bottom=-80,
        )
        rects = render(make_diagram([package])).find(f".//{NS}g[@class='node-package']").findall(NS + "rect")
        assert rects[0].get("fill") == "#ffd618"  # tab keeps the base fill
        assert rects[1].get("fill") == "url(#ea-fill-ffd618)"

    @pytest.mark.parametrize(
        ("stereotype", "hex_base"),
        [
            ("OperationalActivity", "66b2e4"),
            ("OperationalPerformer", "66b2e4"),
            ("ArchitecturalDescription", "ffd618"),
            ("View", "ffd618"),
            ("Viewpoint", "ffd618"),
            ("ResourceStateDescription", "ef7d00"),
        ],
    )
    def test_extended_ea_detail_stereotype_palette(self, stereotype, hex_base):
        root = render(make_diagram([make_node(stereotype=stereotype)]))
        body = body_rect(root.find(f".//{NS}g[@class='node-class']"))
        assert body.get("fill") == f"url(#ea-fill-{hex_base})"
        assert gradient_stop(root, hex_base).get("stop-color") == f"#{hex_base}"

    def test_stereotype_gradient_blue_stops_match_reference(self):
        root = render(make_diagram([make_node(name="ie", stereotype="InformationElement")]))
        stops = root.find(f".//{NS}defs/{NS}linearGradient").findall(f"{NS}stop")
        assert stops[0].get("stop-color") == "#66b2e4"
        assert stops[-1].get("stop-color") == "#4ba4df"


# ---------------------------------------------------------------------------
# Render isolation, determinism and model integrity
# ---------------------------------------------------------------------------


class _ReentrantStyle:
    """Delegates to a real style but renders a different diagram mid-flight."""

    def __init__(self, config, inner_diagram):
        self._config = config
        self._inner_diagram = inner_diagram
        self._fired = False

    @property
    def connector_color(self):
        if not self._fired:
            self._fired = True
            render_svg(self._inner_diagram, style=self._config)
        return self._config.connector_color

    def __getattr__(self, name):
        return getattr(self._config, name)


def _orange_diagram():
    node = make_node(name="warm", object_id=5, stereotype="DataElement")
    conn = make_connector(connector_id=9, source=5, target=5, direction="Source -> Destination")
    return make_diagram([node], [conn], name="Warm")


def _blue_diagram():
    node = make_node(name="cool", object_id=6, default_background_color=cref(0, 0, 255))
    plain = make_node(name="plain", object_id=7, left=500, right=660, top=0, bottom=-90)
    conn = make_connector(
        connector_id=10, source=6, target=6, style=NativeLinkStyle(color=255), direction="Source -> Destination"
    )
    # uncoloured association: paints via style.connector_color (the reentrancy hook)
    uncoloured = make_connector(connector_id=11, source=6, target=7, direction="Source -> Destination")
    return make_diagram([node, plain], [uncoloured, conn], name="Cool")


class TestIsolation:
    def test_nested_render_cannot_leak_colour_state_into_the_outer_render(self):
        outer = _blue_diagram()
        isolated = render_svg(outer, style=EA_STYLE)
        reentrant = _ReentrantStyle(EA_STYLE, _orange_diagram())
        interleaved = render_svg(outer, style=reentrant)
        assert reentrant._fired  # the nested render really ran mid-flight
        assert "ea-fill-ef7d00" not in interleaved  # inner colours left no trace
        assert interleaved == isolated

    def test_two_coloured_renders_do_not_share_defs(self):
        blue = render_svg(_blue_diagram(), style=EA_STYLE)
        orange = render_svg(_orange_diagram(), style=EA_STYLE)
        assert "ea-fill-0000ff" in blue and "ea-fill-ef7d00" not in blue
        assert "ea-fill-ef7d00" in orange and "ea-fill-0000ff" not in orange
        assert "arrow-open-ff0000" in blue and "arrow-open-ff0000" not in orange


class TestNoMutation:
    def test_rendering_does_not_mutate_the_model(self):
        node = make_node(default_background_color=cref(0, 255, 0))
        conn = make_connector(
            style=NativeLinkStyle(color=255), geometry=NativeLinkGeometry(labels={"LMT": NativeLabelPosition(color=5)})
        )
        message = NativeSequenceMessage(connector_id=9, source_object_id=1, target_object_id=1, color=1)
        diagram = make_diagram([node], [conn], [message])
        before = diagram.model_dump()
        render_svg(diagram, style=EA_STYLE)
        assert diagram.model_dump() == before

    def test_rendering_is_deterministic(self):
        first = make_node(name="A", object_id=1, left=0, right=100, top=0, bottom=-60, default_line_color=255)
        second = make_node(name="B", object_id=2, left=300, right=400, top=0, bottom=-60)
        conn = make_connector(style=NativeLinkStyle(color=cref(0, 0, 255)), direction="Source -> Destination")
        diagram = make_diagram([first, second], [conn])
        assert render_svg(diagram, style=EA_STYLE) == render_svg(diagram, style=EA_STYLE)
