"""Connector stereotype label anchoring for EA-detail rendering.

Synthetic NativeDiagram fixtures only: no extractor, database or reference
model dependencies. EA rectangle coordinates (SVG y = -EA y), direct
diagonals routed with edge_style=2.
"""

from xml.etree import ElementTree as ET

import pytest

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
from eaidl.native_diagram_svg import ea_text_width, render_svg

NS = "{http://www.w3.org/2000/svg}"
DETAIL = NativeDiagramStyleConfig(ea_detail_nodes=True)

# Source class: EA (0,-300)-(100,-360) -> SVG (0,300,100,60), centre (50,330).
SRC = NativeDiagramNode(
    object_id=1,
    name="Src",
    object_type="Class",
    rect_left=0,
    rect_top=-300,
    rect_right=100,
    rect_bottom=-360,
    style=NativeObjectStyle(),
)


def box(object_id, left, ea_top, right, ea_bottom):
    return NativeDiagramNode(
        object_id=object_id,
        name=f"T{object_id}",
        object_type="Class",
        rect_left=left,
        rect_top=ea_top,
        rect_right=right,
        rect_bottom=ea_bottom,
        style=NativeObjectStyle(),
    )


TARGETS = {
    "up-right": box(2, 400, -100, 500, -160),
    "down-right": box(2, 400, -500, 500, -560),
    "up-right-diagonal": box(2, 200, -100, 300, -160),
    "up-left-diagonal": box(2, -200, -100, -100, -160),
    "down-left-diagonal": box(2, -200, -500, -100, -560),
    "horizontal": box(2, 400, -300, 500, -360),
    "vertical": box(2, 0, -500, 100, -560),
    "predominantly-vertical": box(2, 70, -700, 170, -760),
}


def render(
    target,
    ctype="Dependency",
    stereotype="refine",
    edge_style=2,
    waypoints=(),
    labels=None,
    style=DETAIL,
    feature_end=None,
):
    conn = NativeDiagramConnector(
        connector_id=1,
        connector_type=ctype,
        stereotype=stereotype,
        source_object_id=SRC.object_id,
        target_object_id=target.object_id,
        direction="Source -> Destination",
        source_feature_guid="feature" if feature_end == "source" else None,
        target_feature_guid="feature" if feature_end == "target" else None,
        geometry=NativeLinkGeometry(
            edge_style=edge_style, waypoints=[list(w) for w in waypoints], labels=dict(labels or {})
        ),
        style=NativeLinkStyle(),
    )
    diagram = NativeDiagram(
        diagram_id=1,
        name="labels",
        canvas_width=1200,
        canvas_height=1200,
        nodes=[SRC, target],
        connectors=[conn],
    )
    root = ET.fromstring(render_svg(diagram, style=style))
    return root.find(f".//{NS}g[@data-connector-id='1']")


def points(group):
    d = group.find(NS + "path").get("d")
    return [tuple(float(v) for v in part.split(",")) for part in d[2:].split(" L ")]


def labels_of(group):
    return {t.text: t for t in group.findall(NS + "text")}


def midpoint_of_two_point_route(group):
    pts = points(group)
    assert len(pts) == 2
    return (pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2


AFFECTED_TYPES = ["Dependency"]


@pytest.mark.parametrize("ctype", AFFECTED_TYPES)
@pytest.mark.parametrize(
    "direction", ["up-right", "down-right", "up-right-diagonal", "up-left-diagonal", "down-left-diagonal"]
)
def test_direct_diagonal_stereotype_label_is_centered(ctype, direction):
    group = render(TARGETS[direction], ctype=ctype, labels={"LMB": NativeLabelPosition(cx=80)})
    label = labels_of(group)["«refine»"]
    mid = midpoint_of_two_point_route(group)
    assert float(label.get("x")) == pytest.approx(mid[0] - 80 / 2 + 1)
    assert float(label.get("y")) == pytest.approx(mid[1] + 12)


@pytest.mark.parametrize("ox,oy", [(5, -3), (-51, -15), (0, 12), (6, 0)])
def test_explicit_offsets_preserve_existing_diagonal_anchor(ox, oy):
    group = render(
        TARGETS["up-right"],
        ctype="Dependency",
        labels={"LMB": NativeLabelPosition(cx=80, cy=14, ox=ox, oy=oy)},
    )
    label = labels_of(group)["«refine»"]
    mid = midpoint_of_two_point_route(group)
    assert float(label.get("x")) == pytest.approx(mid[0] + 1 + ox)
    assert group.find(f"{NS}rect[@class='connector-label-background']") is None
    assert float(label.get("y")) == pytest.approx(mid[1] + 12 + oy)


def test_measured_width_fallback_without_lmb_slot():
    group = render(TARGETS["down-right"], ctype="Dependency")
    label = labels_of(group)["«refine»"]
    mid = midpoint_of_two_point_route(group)
    width = ea_text_width("«refine»", 10)
    assert float(label.get("x")) == pytest.approx(mid[0] - width / 2 + 1)
    assert float(label.get("y")) == pytest.approx(mid[1] + 12)


def test_hidden_lmb_slot_suppresses_stereotype_label():
    group = render(TARGETS["up-right"], labels={"LMB": NativeLabelPosition(cx=80, hidden=True)})
    assert labels_of(group) == {}


def test_horizontal_two_point_label_stays_centered():
    group = render(TARGETS["horizontal"], ctype="Abstraction", labels={"LMB": NativeLabelPosition(cx=80)})
    label = labels_of(group)["«refine»"]
    pts = points(group)
    assert len(pts) == 2 and pts[0][1] == pts[1][1]
    mid = midpoint_of_two_point_route(group)
    assert float(label.get("x")) == pytest.approx(mid[0] - 40 + 1)
    assert float(label.get("y")) == pytest.approx(mid[1] + 12)


@pytest.mark.parametrize("direction", ["vertical", "predominantly-vertical"])
def test_vertical_routes_keep_start_anchor_at_midpoint(direction):
    group = render(TARGETS[direction], labels={"LMB": NativeLabelPosition(cx=80)})
    label = labels_of(group)["«refine»"]
    mid = midpoint_of_two_point_route(group)
    assert float(label.get("x")) == pytest.approx(mid[0] + 1)
    assert float(label.get("y")) == pytest.approx(mid[1] + 12)


def test_routed_generalization_labels_first_vertical_trunk():
    group = render(
        TARGETS["up-right"],
        ctype="Generalization",
        edge_style=3,
        waypoints=[(20, -260), (450, -260)],
        labels={"LMB": NativeLabelPosition(cx=90, ox=2, oy=4)},
    )
    pts = points(group)
    assert len(pts) == 4 and pts[0][0] == pts[1][0]
    label = labels_of(group)["«refine»"]
    assert float(label.get("x")) == pytest.approx(pts[0][0] + 3 + 2)
    assert float(label.get("y")) == pytest.approx((pts[0][1] + pts[1][1]) / 2 - 2 + 4)


def test_routed_dependency_labels_source_row():
    group = render(
        TARGETS["up-right"],
        ctype="Dependency",
        edge_style=3,
        waypoints=[(200, -330), (450, -330)],
        labels={"LMB": NativeLabelPosition(cx=40, ox=-6, oy=1)},
    )
    pts = points(group)
    assert len(pts) == 4 and pts[0][1] == pts[1][1]
    label = labels_of(group)["«refine»"]
    assert float(label.get("x")) == pytest.approx((pts[0][0] + pts[-1][0]) / 2 - 1 - 6)
    assert float(label.get("y")) == pytest.approx(pts[0][1] + 13 + 1)


def test_generic_mode_has_no_connector_stereotype_label():
    conn = NativeDiagramConnector(
        connector_id=1,
        connector_type="Dependency",
        stereotype="refine",
        source_object_id=SRC.object_id,
        target_object_id=TARGETS["up-right"].object_id,
        geometry=NativeLinkGeometry(edge_style=2),
        style=NativeLinkStyle(),
    )
    diagram = NativeDiagram(
        diagram_id=1,
        name="generic",
        canvas_width=1200,
        canvas_height=1200,
        nodes=[SRC, TARGETS["up-right"]],
        connectors=[conn],
    )
    root = ET.fromstring(render_svg(diagram))
    group = root.find(f".//{NS}g[@data-connector-id='1']")
    assert labels_of(group) == {}


@pytest.mark.parametrize("direction", ["horizontal", "up-right-diagonal", "up-left-diagonal"])
def test_centered_labels_mask_connector_ink_without_covering_text(direction):
    style = NativeDiagramStyleConfig(ea_detail_nodes=True, canvas_bg_color="#f0f0e0")
    group = render(TARGETS[direction], labels={"LMB": NativeLabelPosition(cx=5)}, style=style)
    background = group.find(f"{NS}rect[@class='connector-label-background']")
    assert background is not None
    label = labels_of(group)["«refine»"]
    assert background.get("fill") == "#f0f0e0"
    assert background.get("stroke") == "none"
    assert float(background.get("x")) < float(label.get("x"))
    assert float(background.get("x")) + float(background.get("width")) > float(label.get("x")) + ea_text_width(
        label.text, 10
    )
    assert float(background.get("y")) <= float(label.get("y")) - 8
    assert float(background.get("y")) + float(background.get("height")) >= float(label.get("y")) + 2
    children = list(group)
    assert children.index(group.find(NS + "path")) < children.index(background) < children.index(label)


@pytest.mark.parametrize("direction", ["vertical", "predominantly-vertical"])
def test_vertical_label_background_behavior_is_unchanged(direction):
    group = render(TARGETS[direction], labels={"LMB": NativeLabelPosition(cx=80)})
    assert group.find(f"{NS}rect[@class='connector-label-background']") is None


@pytest.mark.parametrize("ctype", ["Abstraction", "Generalization", "Usage"])
@pytest.mark.parametrize("direction", ["up-right-diagonal", "up-left-diagonal"])
def test_other_connector_types_keep_diagonal_labels_at_existing_anchor(ctype, direction):
    group = render(TARGETS[direction], ctype=ctype, labels={"LMB": NativeLabelPosition(cx=80)})
    label = labels_of(group)["«refine»"]
    mid = midpoint_of_two_point_route(group)
    assert float(label.get("x")) == pytest.approx(mid[0] + 1)
    assert float(label.get("y")) == pytest.approx(mid[1] + 12)
    assert group.find(f"{NS}rect[@class='connector-label-background']") is None


@pytest.mark.parametrize("feature_end", ["source", "target"])
@pytest.mark.parametrize("direction", ["up-right-diagonal", "horizontal"])
def test_feature_linked_labels_preserve_positions_and_backgrounds(feature_end, direction):
    group = render(TARGETS[direction], feature_end=feature_end, labels={"LMB": NativeLabelPosition(cx=80)})
    label = labels_of(group)["«refine»"]
    mid = midpoint_of_two_point_route(group)
    expected_x = mid[0] - 40 + 1 if direction == "horizontal" else mid[0] + 1
    assert float(label.get("x")) == pytest.approx(expected_x)
    assert float(label.get("y")) == pytest.approx(mid[1] + 12)
    assert group.find(f"{NS}rect[@class='connector-label-background']") is None
