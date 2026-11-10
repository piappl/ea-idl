"""KD-08 regression: «View» class cards carry the NAFv4 stereotype icon
(top-right) and the interface pill glyph (bottom-right); «Viewpoint» cards,
cards with hide_icon set, and too-small cards carry neither.

Reference geometry (1320px raster / 1.34 px-per-EA-unit, 382x64 card):
- badge icon ≈ 13x15 EA, right inset 6, top inset 4.5 from the card corners;
- interface pill ≈ 24x7 EA, right inset ~5, vertical centre ~14 above the
  card bottom, two hollow ellipses joined by a short line.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramNode,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=True)

TOLERANCE = 1.0


def make_node(
    name="ViewCard",
    stereotype="View",
    left=100,
    top=-160,
    right=482,
    bottom=-224,
    style=None,
    **updates,
):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=updates.pop("object_type", "Class"),
        stereotype=stereotype,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=style or NativeObjectStyle(),
        **updates,
    )


def render(nodes):
    diagram = NativeDiagram(
        diagram_id=1,
        name="KD08",
        diagram_type="Class",
        canvas_width=1000,
        canvas_height=800,
        nodes=nodes,
    )
    return ET.fromstring(render_svg(diagram, style=EA_STYLE))


def node_group(root, object_id):
    group = root.find(f".//{NS}g[@data-object-id='{object_id}']")
    assert group is not None, f"node group {object_id} missing"
    return group


def body_rect(group):
    rects = [
        r for r in group.findall(f"{NS}rect") if float(r.get("width", 0)) > 0 and r.get("class") != "ea-node-shadow"
    ]
    assert rects, "node group has no body rect"
    return max(rects, key=lambda r: float(r.get("width", 0)) * float(r.get("height", 0)))


def glyph_group(group, class_name):
    found = [g for g in group.iter(f"{NS}g") if g.get("class") == class_name]
    assert len(found) == 1, f"expected exactly one {class_name} group, found {len(found)}"
    return found[0]


def group_bbox(group):
    lefts, tops, rights, bottoms = [], [], [], []
    for element in group:
        if element.tag == f"{NS}rect":
            x, y = float(element.get("x")), float(element.get("y"))
            lefts.append(x)
            rights.append(x + float(element.get("width")))
            tops.append(y)
            bottoms.append(y + float(element.get("height")))
        elif element.tag == f"{NS}ellipse":
            cx, cy = float(element.get("cx")), float(element.get("cy"))
            lefts.append(cx - float(element.get("rx")))
            rights.append(cx + float(element.get("rx")))
            tops.append(cy - float(element.get("ry")))
            bottoms.append(cy + float(element.get("ry")))
        elif element.tag == f"{NS}line":
            for suffix in ("1", "2"):
                lefts.append(float(element.get(f"x{suffix}")))
                rights.append(float(element.get(f"x{suffix}")))
                tops.append(float(element.get(f"y{suffix}")))
                bottoms.append(float(element.get(f"y{suffix}")))
    assert lefts, f"group {group.get('class')} has no measurable geometry"
    return min(lefts), min(tops), max(rights), max(bottoms)


def assert_within_card(bbox, rect):
    rx, ry = float(rect.get("x")), float(rect.get("y"))
    rw, rh = float(rect.get("width")), float(rect.get("height"))
    left, top, right, bottom = bbox
    assert (
        left >= rx - TOLERANCE and right <= rx + rw + TOLERANCE
    ), f"glyph spills horizontally: {bbox} vs card {rect.attrib}"
    assert (
        top >= ry - TOLERANCE and bottom <= ry + rh + TOLERANCE
    ), f"glyph spills vertically: {bbox} vs card {rect.attrib}"


class TestKD08ViewGlyphs:
    def test_view_card_carries_badge_and_pill(self):
        node = make_node()
        root = render([node])
        group = node_group(root, node.object_id)
        badge = glyph_group(group, "ea-view-badge")
        pill = glyph_group(group, "ea-view-pill")
        assert badge.find(f"{NS}rect") is not None, "badge has no icon plate"
        assert pill.findall(f"{NS}ellipse") and pill.find(f"{NS}line") is not None, "pill needs two ellipses + line"

    def test_badge_is_top_right_pill_is_bottom_right(self):
        node = make_node()
        root = render([node])
        group = node_group(root, node.object_id)
        rect = body_rect(group)
        rx, ry = float(rect.get("x")), float(rect.get("y"))
        rw, rh = float(rect.get("width")), float(rect.get("height"))
        mid_y = ry + rh / 2
        badge_box = group_bbox(glyph_group(group, "ea-view-badge"))
        pill_box = group_bbox(glyph_group(group, "ea-view-pill"))
        assert_within_card(badge_box, rect)
        assert_within_card(pill_box, rect)
        assert badge_box[3] < mid_y, f"badge {badge_box} not above the card mid-line {mid_y}"
        assert pill_box[1] > mid_y, f"pill {pill_box} not below the card mid-line {mid_y}"
        assert badge_box[2] > rx + rw * 0.7, f"badge {badge_box} not near the right edge"
        assert pill_box[2] > rx + rw * 0.7, f"pill {pill_box} not near the right edge"

    def test_badge_and_pill_follow_measured_insets(self):
        node = make_node()
        root = render([node])
        group = node_group(root, node.object_id)
        rect = body_rect(group)
        rx, ry = float(rect.get("x")), float(rect.get("y"))
        rw, rh = float(rect.get("width")), float(rect.get("height"))
        badge_box = group_bbox(glyph_group(group, "ea-view-badge"))
        pill_box = group_bbox(glyph_group(group, "ea-view-pill"))
        assert abs((rx + rw) - badge_box[2] - 6) <= TOLERANCE, f"badge right inset {badge_box}"
        assert abs(badge_box[1] - (ry + 4.5)) <= TOLERANCE, f"badge top inset {badge_box}"
        assert abs((rx + rw) - pill_box[2] - 5) <= 2.5, f"pill right inset {pill_box}"
        assert abs(pill_box[1] - (ry + rh - 14)) <= TOLERANCE + pill_box[3] - pill_box[1], f"pill centre {pill_box}"

    def test_viewpoint_card_gets_no_glyphs(self):
        node = make_node(name="VpCard", stereotype="Viewpoint")
        root = render([node])
        group = node_group(root, node.object_id)
        assert [g for g in group.iter(f"{NS}g") if g.get("class") == "ea-view-badge"] == []
        assert [g for g in group.iter(f"{NS}g") if g.get("class") == "ea-view-pill"] == []

    def test_hide_icon_suppresses_glyphs(self):
        node = make_node(style=NativeObjectStyle(hide_icon=True))
        root = render([node])
        group = node_group(root, node.object_id)
        assert [g for g in group.iter(f"{NS}g") if g.get("class") in ("ea-view-badge", "ea-view-pill")] == []

    def test_small_view_card_gets_no_glyphs(self):
        node = make_node(left=100, top=-160, right=140, bottom=-140)
        assert (node.rect_right - node.rect_left) == 40 and (node.rect_bottom - node.rect_top) == 20
        root = render([node])
        group = node_group(root, node.object_id)
        assert [g for g in group.iter(f"{NS}g") if g.get("class") in ("ea-view-badge", "ea-view-pill")] == []
