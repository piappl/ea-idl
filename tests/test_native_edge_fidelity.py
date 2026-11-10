"""KD-20 regression: stored EDGE=2 StateFlows without waypoints render as
orthogonal elbow routes, not midpoint chords.

Reference rasters (4817 ids 795, 793, 794) show EA drawing long diagonal
StateFlow transitions with empty Path as single-elbow orthogonal routes,
while same-row EDGE=2 pairs keep the straight route of _ea_straight_route,
EDGE=4 StateFlows keep their direct chord, and curved arcs (Style Mode=10)
keep their bezier.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)


def make_node(name, object_type, left, top, right, bottom, object_id, **updates):
    return NativeDiagramNode(
        object_id=object_id,
        name=name,
        object_type=object_type,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=updates.pop("style", NativeObjectStyle()),
        **updates,
    )


def make_diagram(nodes, connectors):
    return NativeDiagram(
        diagram_id=1,
        name="Diagram",
        diagram_type="Statechart",
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        connectors=list(connectors),
        sequence_messages=[],
    )


def connector_path(root, connector_id):
    group = root.find(f".//{NS}g[@data-connector-id='{connector_id}']")
    assert group is not None
    return group.find(f"{NS}path").get("d")


def path_points(d):
    assert d.startswith("M ") and " C " not in d
    return [(float(x), float(y)) for x, y in (pair.split(",") for pair in d[2:].replace(" L ", " ").split(" "))]


def segments_are_axis_aligned(points):
    return all(abs(a[0] - b[0]) < 0.01 or abs(a[1] - b[1]) < 0.01 for a, b in zip(points, points[1:]))


def stateflow(geometry, source_id=1, target_id=2, style=None):
    return NativeDiagramConnector(
        connector_id=7,
        connector_type="StateFlow",
        source_object_id=source_id,
        target_object_id=target_id,
        style=style or NativeLinkStyle(),
        geometry=geometry,
    )


def diagonal_states():
    src = make_node("CANCELLED", "State", left=0, top=0, right=120, bottom=-70, object_id=1)
    tgt = make_node("DEAD", "State", left=420, top=-340, right=540, bottom=-410, object_id=2)
    return src, tgt


class TestEdge2OrthogonalElbow:
    def test_diagonal_edge2_stateflow_renders_orthogonal_polyline(self):
        # SX=60 puts the source anchor on the right border, as on 4817 id
        # 795 link 10750 (CANCELLED -> Final); EX/EY=0 leave the target at
        # its centre.
        src, tgt = diagonal_states()
        conn = stateflow(NativeLinkGeometry(edge_style=2, source_x=60, source_y=0, end_x=0, end_y=0))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        points = path_points(connector_path(root, 7))
        assert len(points) >= 3
        assert segments_are_axis_aligned(points)

    def test_diagonal_edge2_stateflow_elbow_follows_dominant_axis(self):
        src, tgt = diagonal_states()
        conn = stateflow(NativeLinkGeometry(edge_style=2, source_x=60, source_y=0, end_x=0, end_y=0))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        points = path_points(connector_path(root, 7))
        if len(points) == 3:
            first, elbow, last = points
            if abs(first[0] - last[0]) >= abs(first[1] - last[1]):
                assert abs(elbow[0] - last[0]) < 0.01
                assert abs(elbow[1] - first[1]) < 0.01
            else:
                assert abs(elbow[0] - first[0]) < 0.01
                assert abs(elbow[1] - last[1]) < 0.01

    def test_small_offset_edge2_into_pseudo_state_renders_orthogonal(self):
        # 4817 id 795 FAILED -> Final style: modest |dx| into a StateNode,
        # source anchor on the right border, chord steep enough that EA
        # still routes it as a right-then-down L instead of a diagonal.
        src = make_node("FAILED", "State", left=0, top=0, right=120, bottom=-70, object_id=1)
        tgt = make_node("Final", "StateNode", left=210, top=-140, right=230, bottom=-160, object_id=2, ntype=4)
        conn = stateflow(NativeLinkGeometry(edge_style=2, source_x=60, source_y=0))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        points = path_points(connector_path(root, 7))
        assert len(points) >= 3
        assert segments_are_axis_aligned(points)

    def test_edge2_with_waypoints_keeps_stored_route(self):
        src, tgt = diagonal_states()
        conn = stateflow(NativeLinkGeometry(edge_style=2, waypoints=[[260, -200]]))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        assert len(path_points(connector_path(root, 7))) == 3

    def test_facing_shallow_edge2_chord_stays_straight(self):
        # 4817 id 580 RECALLED -> Final style: anchors face each other and
        # the chord is shallow, so EA keeps the direct route despite EDGE=2.
        src = make_node("RECALLED", "State", left=0, top=0, right=120, bottom=-70, object_id=1)
        tgt = make_node("DEAD", "State", left=320, top=-110, right=440, bottom=-180, object_id=2)
        conn = stateflow(NativeLinkGeometry(edge_style=2, source_x=60, source_y=0, end_x=-60, end_y=0))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        assert len(path_points(connector_path(root, 7))) == 2

    def test_edge2_feature_link_keeps_chord(self):
        src, tgt = diagonal_states()
        conn = stateflow(
            NativeLinkGeometry(edge_style=2),
            style=NativeLinkStyle(),
        )
        conn = conn.model_copy(update={"source_feature_guid": "{A1B2}"})
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        assert len(path_points(connector_path(root, 7))) == 2

    def test_edge2_curved_arc_mode10_stays_bezier(self):
        src, tgt = diagonal_states()
        conn = stateflow(NativeLinkGeometry(edge_style=2), style=NativeLinkStyle(mode=10))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        assert " C " in connector_path(root, 7)


class TestEdge2StraightAndEdge4Unaffected:
    def test_same_row_edge2_pair_still_renders_straight(self):
        src = make_node("A", "State", left=0, top=0, right=100, bottom=-40, object_id=1)
        tgt = make_node("B", "State", left=400, top=0, right=500, bottom=-40, object_id=2)
        conn = stateflow(NativeLinkGeometry(edge_style=2))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        points = path_points(connector_path(root, 7))
        assert len(points) == 2
        assert abs(points[0][1] - points[1][1]) < 0.01

    def test_edge4_stateflow_diagonal_stays_chord(self):
        src, tgt = diagonal_states()
        conn = stateflow(NativeLinkGeometry(edge_style=4))
        root = ET.fromstring(render_svg(make_diagram([src, tgt], [conn]), style=EA_STYLE))
        assert len(path_points(connector_path(root, 7))) == 2
