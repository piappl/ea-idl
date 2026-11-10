"""Statechart pseudo-state and caption fidelity tests.

Locks the EA-faithful pseudo-state shapes (initial disc, final ring+dot,
choice diamond, plain-circle fallback), the label-slot caption rotation,
and the saved-connector-colour-over-event-fallback precedence.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLabelPosition,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import (
    render_svg,
)

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)
PSEUDO_INK = "#9a8484"
PSEUDO_FILL = "#cce2a0"


def cref(red: int, green: int, blue: int) -> int:
    """Windows COLORREF (0x00BBGGRR) for an RGB triple."""
    return red | (green << 8) | (blue << 16)


def make_node(name="", object_type="StateNode", ntype=0, left=100, top=-100, right=120, bottom=-120, **updates):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=object_type,
        ntype=ntype,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=updates.pop("style", NativeObjectStyle()),
        **updates,
    )


def make_diagram(nodes, connectors=(), diagram_type="Statechart"):
    return NativeDiagram(
        diagram_id=1,
        name="Diagram",
        diagram_type=diagram_type,
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        connectors=list(connectors),
        sequence_messages=[],
    )


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


def node_group(root, object_id):
    return root.find(f".//{NS}g[@data-object-id='{object_id}']")


def state_nodes(ntype, name=""):
    return make_node(name=name, object_type="StateNode", ntype=ntype, object_id=1)


class TestPseudoStateShapes:
    def test_initial_is_solid_disc(self):
        diagram = make_diagram([state_nodes(3, "Initial")])
        root = render(diagram)
        group = node_group(root, 1)
        ellipses = group.findall(NS + "ellipse")
        assert len(ellipses) == 1
        assert ellipses[0].get("fill") == PSEUDO_INK
        assert ellipses[0].get("stroke") == PSEUDO_INK
        assert "#bec661" not in ET.tostring(root).decode()

    def test_final_is_ring_with_green_inner_disc(self):
        diagram = make_diagram([state_nodes(4, "Final")])
        root = render(diagram)
        group = node_group(root, 1)
        ellipses = group.findall(NS + "ellipse")
        assert len(ellipses) == 2
        ring, dot = ellipses
        assert ring.get("fill") == "none"
        assert ring.get("stroke") == PSEUDO_INK
        assert dot.get("fill") == PSEUDO_FILL
        assert "#bec661" not in ET.tostring(root).decode()

    def test_choice_is_diamond(self):
        diagram = make_diagram([state_nodes(11, "Approved?")])
        root = render(diagram)
        group = node_group(root, 1)
        assert group.findall(NS + "ellipse") == []
        polygons = group.findall(NS + "polygon")
        assert len(polygons) == 1
        assert len(polygons[0].get("points").split()) == 4
        assert polygons[0].get("fill") == PSEUDO_FILL
        assert polygons[0].get("stroke") == PSEUDO_INK

    def test_unknown_ntype_falls_back_to_plain_circle_without_olive(self):
        diagram = make_diagram([state_nodes(0, "weird")])
        root = render(diagram)
        group = node_group(root, 1)
        ellipses = group.findall(NS + "ellipse")
        assert len(ellipses) == 1
        assert ellipses[0].get("fill") == "#ffffff"
        assert ellipses[0].get("stroke") == PSEUDO_INK
        assert "#bec661" not in ET.tostring(root).decode()

    def test_name_fallback_matches_ntype_shapes(self):
        initial = node_group(render(make_diagram([state_nodes(0, "Initial")])), 1)
        assert len(initial.findall(NS + "ellipse")) == 1
        assert initial.find(NS + "ellipse").get("fill") == PSEUDO_INK
        final = node_group(render(make_diagram([state_nodes(0, "terminate")])), 1)
        assert len(final.findall(NS + "ellipse")) == 2
        assert final.findall(NS + "ellipse")[1].get("fill") == PSEUDO_FILL
        choice = node_group(render(make_diagram([state_nodes(0, "Approved?")])), 1)
        assert len(choice.findall(NS + "polygon")) == 1


class TestCaptionRotation:
    def _transition_diagram(self, rotation):
        src = make_node("A", "State", left=0, top=0, right=100, bottom=-40, object_id=1)
        tgt = make_node("B", "State", left=300, top=0, right=400, bottom=-40, object_id=2)
        conn = NativeDiagramConnector(
            connector_id=9,
            connector_type="StateFlow",
            source_object_id=1,
            target_object_id=2,
            transition_event="go",
            style=NativeLinkStyle(),
            geometry=NativeLinkGeometry(labels={"LMT": NativeLabelPosition(ox=10, oy=-5, rotation=rotation)}),
        )
        return make_diagram([src, tgt], [conn])

    def _caption(self, root):
        return next(text for text in root.iter(NS + "text") if text.text == "go")

    def test_rotated_slot_emits_rotate_transform(self):
        root = render(self._transition_diagram(45))
        caption = self._caption(root)
        assert caption.get("transform").startswith("rotate(45")

    def test_unrotated_slot_emits_no_transform(self):
        root = render(self._transition_diagram(0))
        assert self._caption(root).get("transform") is None


class TestConnectorColourPrecedence:
    def _stateflow(self, default_color, event):
        src = make_node("A", "State", left=0, top=0, right=100, bottom=-40, object_id=1)
        tgt = make_node("B", "State", left=300, top=0, right=400, bottom=-40, object_id=2)
        conn = NativeDiagramConnector(
            connector_id=11,
            connector_type="StateFlow",
            source_object_id=1,
            target_object_id=2,
            transition_event=event,
            default_color=default_color,
            style=NativeLinkStyle(),
            geometry=NativeLinkGeometry(),
        )
        root = render(make_diagram([src, tgt], [conn]))
        return root.find(f".//{NS}g[@class='connector']/{NS}path")

    def test_saved_colour_wins_over_event_fallback(self):
        path = self._stateflow(cref(255, 69, 0), "TaskAdminActionEnum.START")
        assert path.get("stroke") == "#ff4500"

    def test_unsaved_colour_falls_back_to_theme_slate(self):
        path = self._stateflow(-1, "go")
        assert path.get("stroke") == "#69738c"


class TestStateFlowAnchorEndpoints:
    """Saved SX/SY/EX/EY endpoints beat the centre-chord heuristics unless
    the staleness guard rejects them (deeply interior or outside > 4px)."""

    def _geometry(self, **offsets):
        return NativeLinkGeometry(edge_style=1, **offsets)

    def _path_d(self, geometry):
        src = make_node("A", "State", left=0, top=0, right=100, bottom=-40, object_id=1)
        tgt = make_node("Final", "StateNode", ntype=4, left=300, top=-110, right=320, bottom=-130, object_id=2)
        conn = NativeDiagramConnector(
            connector_id=21,
            connector_type="StateFlow",
            source_object_id=1,
            target_object_id=2,
            style=NativeLinkStyle(),
            geometry=geometry,
        )
        root = render(make_diagram([src, tgt], [conn]))
        return root.find(f".//{NS}g[@class='connector']/{NS}path").get("d")

    def _baseline_d(self):
        return self._path_d(self._geometry())

    def test_border_anchor_is_used_verbatim_instead_of_chord(self):
        # src centre (50,20): SX=50 SY=5 -> (100,15) on the right border,
        # tgt centre (310,120): EX=-10 EY=0 -> (300,120) on the left border.
        # Both differ from the rect midpoints the chord would produce.
        d = self._path_d(self._geometry(source_x=50, source_y=5, end_x=-10, end_y=0))
        assert d.startswith("M 100.0,15.0")
        assert d.endswith("L 300.0,120.0")
        assert d != self._baseline_d()

    def test_stale_interior_anchor_falls_back_to_baseline(self):
        # (60,20) sits 20px inside the box: stale, so the existing >140px
        # clip-chord endpoint must survive untouched.
        d = self._path_d(self._geometry(source_x=10, source_y=0, end_x=0, end_y=0))
        assert d == self._baseline_d()

    def test_out_of_tolerance_anchor_falls_back(self):
        # (130,20) is 30px outside the right border -> stale, rejected; the
        # existing >140px clip-chord endpoint (which overrides any _edge_points
        # result for this connector) is what the baseline also draws.
        d = self._path_d(self._geometry(source_x=80, source_y=0, end_x=0, end_y=0))
        assert d == self._baseline_d()

    def test_zero_or_absent_anchors_unchanged(self):
        assert self._path_d(self._geometry(source_x=0, source_y=0, end_x=0, end_y=0)) == self._baseline_d()
        assert self._path_d(self._geometry()) == self._baseline_d()

    def test_mixed_guard_keeps_other_endpoint_on_existing_path(self):
        stale_only = self._geometry(source_x=0, source_y=0, end_x=5, end_y=0)
        mixed = self._geometry(source_x=50, source_y=5, end_x=5, end_y=0)
        expected_end = self._path_d(stale_only).split(" L ")[1]
        d = self._path_d(mixed)
        assert d.startswith("M 100.0,15.0")
        assert d.split(" L ")[1] == expected_end


class TestPseudoStateEaPalette:
    """EA renders default pseudo-state ink in brown-grey with light-green
    accent fills; an explicitly saved border colour still wins."""

    def test_final_default_ink_is_brown_grey_with_green_dot(self):
        root = render(make_diagram([state_nodes(4, "Final")]))
        group = node_group(root, 1)
        ring, dot = group.findall(NS + "ellipse")
        assert ring.get("stroke") == "#9a8484"
        assert dot.get("fill") == "#cce2a0"

    def test_choice_diamond_is_green_filled(self):
        root = render(make_diagram([state_nodes(11, "Approved?")]))
        group = node_group(root, 1)
        diamond = group.find(NS + "polygon")
        assert diamond.get("fill") == "#cce2a0"
        assert diamond.get("stroke") == "#9a8484"

    def test_initial_disc_takes_brown_grey_ink(self):
        root = render(make_diagram([state_nodes(3, "Initial")]))
        disc = node_group(root, 1).find(NS + "ellipse")
        assert disc.get("fill") == "#9a8484"
        assert disc.get("stroke") == "#9a8484"

    def test_explicit_saved_border_colour_wins_over_palette(self):
        node = make_node(
            name="Final", object_type="StateNode", ntype=4, style=NativeObjectStyle(line_color=cref(255, 0, 0))
        )
        root = render(make_diagram([node]))
        group = node_group(root, 1)
        ring, dot = group.findall(NS + "ellipse")
        assert ring.get("stroke") == "#ff0000"
        assert dot.get("fill") == "#ff0000"
        serialised = ET.tostring(group).decode()
        assert "#ff0000" in serialised
        assert "#9a8484" not in serialised


class TestPseudoStateEaDefaultPalette:
    """KD-17 regression: with colours stored −1 the EA pseudo-state palette
    (#9a8484 ink / #cce2a0 accent) must render; a placement-stamped border
    colour — including EA's generic dimgray default stamp (LCol=6908265)
    that the reference raster honours, stanag4817 584 — wins over it."""

    def test_stored_minus_one_pseudo_states_use_ea_palette(self):
        root = render(make_diagram([state_nodes(3, "Initial")]))
        disc = node_group(root, 1).find(NS + "ellipse")
        assert disc.get("fill") == PSEUDO_INK
        assert disc.get("stroke") == PSEUDO_INK
        root = render(make_diagram([make_node(name="Final", object_type="StateNode", ntype=4)]))
        ring, dot = node_group(root, 1).findall(NS + "ellipse")
        assert ring.get("stroke") == PSEUDO_INK
        assert dot.get("fill") == PSEUDO_FILL

    def test_placement_dimgray_default_stamp_wins_over_palette(self):
        dimgray = NativeObjectStyle(line_color=cref(105, 105, 105))
        root = render(make_diagram([make_node(name="Initial", object_type="StateNode", ntype=3, style=dimgray)]))
        disc = node_group(root, 1).find(NS + "ellipse")
        assert disc.get("fill") == "#696969"
        assert disc.get("stroke") == "#696969"
        root = render(make_diagram([make_node(name="Final", object_type="StateNode", ntype=4, style=dimgray)]))
        ring, dot = node_group(root, 1).findall(NS + "ellipse")
        assert ring.get("stroke") == "#696969"
        assert dot.get("fill") == "#696969"
