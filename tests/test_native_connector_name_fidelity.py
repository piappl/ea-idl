"""Association connector name labels and coincident-link separation.

Synthetic NativeDiagram fixtures only: no extractor, database or reference
model dependencies. EA rectangle coordinates (SVG y = -EA y), horizontal
straight routes on a shared row with edge_style=2.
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
from eaidl.native_diagram_svg import render_svg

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

# Target class: EA (400,-300)-(500,-360) -> SVG (400,300,100,60), centre (450,330).
TARGET = NativeDiagramNode(
    object_id=2,
    name="Tgt",
    object_type="Class",
    rect_left=400,
    rect_top=-300,
    rect_right=500,
    rect_bottom=-360,
    style=NativeObjectStyle(),
)


def connector(
    connector_id,
    ctype="Association",
    name=None,
    edge_style=2,
    waypoints=(),
    labels=None,
):
    return NativeDiagramConnector(
        connector_id=connector_id,
        connector_type=ctype,
        name=name,
        source_object_id=SRC.object_id,
        target_object_id=TARGET.object_id,
        geometry=NativeLinkGeometry(
            edge_style=edge_style,
            waypoints=[list(w) for w in waypoints],
            labels=dict(labels or {}),
        ),
        style=NativeLinkStyle(),
    )


def render(connectors, style=DETAIL):
    diagram = NativeDiagram(
        diagram_id=1,
        name="names",
        canvas_width=1200,
        canvas_height=1200,
        nodes=[SRC, TARGET],
        connectors=list(connectors),
    )
    root = ET.fromstring(render_svg(diagram, style=style))
    return root.find(f".//{NS}g[@data-connector-id='{connectors[0].connector_id}']")


def group_of(root, connector_id):
    return root.find(f".//{NS}g[@data-connector-id='{connector_id}']")


def points(group):
    d = group.find(NS + "path").get("d")
    return [tuple(float(v) for v in part.split(",")) for part in d[2:].split(" L ")]


def labels_of(group):
    return {t.text: t for t in group.findall(NS + "text")}


def route_midpoint(group):
    pts = points(group)
    assert len(pts) == 2
    return (pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2


def test_association_name_without_slot_renders_at_route_midpoint():
    group = render([connector(1, name="data")])
    label = labels_of(group)["data"]
    mid = route_midpoint(group)
    assert float(label.get("x")) == pytest.approx(mid[0])
    assert float(label.get("y")) == pytest.approx(mid[1] - 4)
    assert label.get("text-anchor") == "middle"


def test_association_name_with_visible_slot_uses_slot_offsets_once():
    slot = NativeLabelPosition(ox=10, oy=6)
    group = render([connector(1, name="data", labels={"LMT": slot})])
    texts = [t for t in group.findall(NS + "text") if t.text == "data"]
    assert len(texts) == 1
    mid = route_midpoint(group)
    assert float(texts[0].get("x")) == pytest.approx(mid[0] + 10)
    assert float(texts[0].get("y")) == pytest.approx(mid[1] - 4 + 6)


def test_hidden_lmt_slot_suppresses_association_name():
    group = render([connector(1, name="data", labels={"LMT": NativeLabelPosition(hidden=True)})])
    assert labels_of(group) == {}


def test_empty_association_name_emits_no_text():
    group = render([connector(1, name="   ")])
    assert labels_of(group) == {}


def test_coincident_associations_separate_laterally_and_keep_names():
    root = ET.fromstring(
        render_svg(
            NativeDiagram(
                diagram_id=1,
                name="twolinks",
                canvas_width=1200,
                canvas_height=1200,
                nodes=[SRC, TARGET],
                connectors=[connector(1, name="alpha"), connector(2, name="beta")],
            ),
            style=DETAIL,
        )
    )
    first = group_of(root, 1)
    second = group_of(root, 2)
    d1 = first.find(NS + "path").get("d")
    d2 = second.find(NS + "path").get("d")
    assert d1 != d2
    assert labels_of(first)["alpha"] is not None
    assert labels_of(second)["beta"] is not None
    p1, p2 = points(first), points(second)
    # Horizontal chord: the 8 px lateral separation is a pure vertical shift
    # that keeps each stroke parallel and each label on its own stroke.
    assert p2[0][0] == pytest.approx(p1[0][0])
    assert p2[0][1] - p1[0][1] == pytest.approx(8)
    assert float(labels_of(second)["beta"].get("y")) - float(labels_of(first)["alpha"].get("y")) == pytest.approx(8)


def diagram_of(connectors):
    return ET.fromstring(
        render_svg(
            NativeDiagram(
                diagram_id=1,
                name="pair",
                canvas_width=1200,
                canvas_height=1200,
                nodes=[SRC, TARGET],
                connectors=list(connectors),
            ),
            style=DETAIL,
        )
    )


def test_unnamed_coincident_associations_stay_fused():
    root = diagram_of([connector(1), connector(2)])
    d1 = group_of(root, 1).find(NS + "path").get("d")
    d2 = group_of(root, 2).find(NS + "path").get("d")
    assert d1 == d2


def test_coincident_non_associations_are_never_offset():
    root = diagram_of([connector(1, ctype="StateFlow", name="on click"), connector(2, ctype="Dependency", name="uses")])
    solo_flow = render([connector(1, ctype="StateFlow", name="on click")])
    solo_dep = render([connector(1, ctype="Dependency", name="uses")])
    assert group_of(root, 1).find(NS + "path").get("d") == solo_flow.find(NS + "path").get("d")
    assert group_of(root, 2).find(NS + "path").get("d") == solo_dep.find(NS + "path").get("d")


def test_coincident_associations_with_equal_names_stay_fused():
    root = diagram_of([connector(1, name="data"), connector(2, name="data")])
    d1 = group_of(root, 1).find(NS + "path").get("d")
    d2 = group_of(root, 2).find(NS + "path").get("d")
    assert d1 == d2


def test_single_link_geometry_is_unchanged_by_the_prepass():
    solo = render([connector(1, name="data")])
    root = ET.fromstring(
        render_svg(
            NativeDiagram(
                diagram_id=1,
                name="pair",
                canvas_width=1200,
                canvas_height=1200,
                nodes=[SRC, TARGET],
                connectors=[connector(1, name="data"), connector(9, ctype="Generalization", edge_style=4)],
            ),
            style=DETAIL,
        )
    )
    paired = group_of(root, 1)
    assert paired.find(NS + "path").get("d") == solo.find(NS + "path").get("d")


def test_waypoint_routed_links_are_not_offset():
    routed = [(300, -330), (350, -330)]
    solo = render([connector(1, ctype="Dependency", edge_style=3, waypoints=routed)])
    solo_d = solo.find(NS + "path").get("d")
    root = ET.fromstring(
        render_svg(
            NativeDiagram(
                diagram_id=1,
                name="routed",
                canvas_width=1200,
                canvas_height=1200,
                nodes=[SRC, TARGET],
                connectors=[
                    connector(1, ctype="Dependency", edge_style=3, waypoints=routed),
                    connector(2, ctype="Dependency", edge_style=3, waypoints=routed),
                ],
            ),
            style=DETAIL,
        )
    )
    for connector_id in (1, 2):
        assert group_of(root, connector_id).find(NS + "path").get("d") == solo_d


def test_non_association_name_without_slot_still_emits_no_text():
    group = render([connector(1, ctype="Dependency", name="carries")])
    assert "carries" not in labels_of(group)
