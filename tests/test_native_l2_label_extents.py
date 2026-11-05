"""Visible operational labels must fit inside their export viewport."""

from xml.etree import ElementTree as ET

import pytest

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeConveyedItem,
    NativeDiagram,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLabelPosition,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import _expand_ea_flow_label_frame, _ea_information_flow_lines, render_svg

NS = "{http://www.w3.org/2000/svg}"


def model(hidden=False, stereotype="OperationalExchange"):
    nodes = [
        NativeDiagramNode(
            object_id=i,
            name=f"Node{i}",
            object_type="Class",
            rect_left=x,
            rect_right=x + 100,
            rect_top=-100,
            rect_bottom=-180,
            style=NativeObjectStyle(),
        )
        for i, x in [(1, 0), (2, 200)]
    ]
    conn = NativeDiagramConnector(
        connector_id=7,
        connector_type="InformationFlow",
        stereotype=stereotype,
        source_object_id=1,
        target_object_id=2,
        name="Payload",
        top_mid_label="Payload",
        hidden=hidden,
        style=NativeLinkStyle(),
        geometry=NativeLinkGeometry(labels={"LMT": NativeLabelPosition(cx=100, oy=500)}),
    )
    return NativeDiagram(
        diagram_id=1, name="Labels", nodes=nodes, connectors=[conn], canvas_width=600, canvas_height=600
    )


def artificial_root(x=125, y=130):
    root = ET.Element("svg", viewBox="0 0 120 120", width="120", height="120")
    ET.SubElement(root, "rect", x="0", y="0", width="120", height="120", fill="white")
    frame = ET.SubElement(root, "g", id="ea-page-frame")
    ET.SubElement(frame, "rect", x="10", y="10", width="90", height="90")
    group = ET.SubElement(root, "g", **{"data-connector-id": "7"})
    ET.SubElement(group, "path", d="M 0,0 L 10,10", stroke="blue")
    ET.SubElement(group, "text", x=str(x), y=str(y), **{"font-size": "10", "text-anchor": "middle"}).text = "Payload"
    return root, group


def test_frame_and_viewport_expand_without_moving_content_or_mutating_metadata():
    native = model()
    before = native.model_dump()
    root, group = artificial_root()
    protected = ET.tostring(group)
    _expand_ea_flow_label_frame(root, native)
    frame = root.find("./g[@id='ea-page-frame']/rect")
    right = float(frame.get("x")) + float(frame.get("width"))
    bottom = float(frame.get("y")) + float(frame.get("height"))
    assert right > 125 and bottom == 145
    x, y, w, h = map(float, root.get("viewBox").split())
    assert x == y == 0 and x + w >= right + 6 and y + h >= bottom + 6
    assert float(root.find("rect").get("width")) == w
    assert float(root.find("rect").get("height")) == h
    assert ET.tostring(group) == protected and native.model_dump() == before
    once = ET.tostring(root)
    _expand_ea_flow_label_frame(root, native)
    assert ET.tostring(root) == once


@pytest.mark.parametrize("reason", ["inside", "hidden", "other-profile", "missing-frame"])
def test_frame_is_unchanged_when_no_visible_operational_label_exceeds_it(reason):
    native = model(
        hidden=reason == "hidden", stereotype="ResourceExchange" if reason == "other-profile" else "OperationalExchange"
    )
    root, _ = artificial_root(x=50 if reason == "inside" else 125, y=50 if reason == "inside" else 130)
    if reason == "missing-frame":
        root.remove(root.find("./g[@id='ea-page-frame']"))
    before = ET.tostring(root)
    _expand_ea_flow_label_frame(root, native)
    assert ET.tostring(root) == before


def test_rendered_saved_bottom_label_is_inside_expanded_page():
    native = model()
    before = native.model_dump()
    root = ET.fromstring(render_svg(native, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    label = root.find(f".//{NS}g[@data-connector-id='7']/{NS}text")
    frame = root.find(f"./{NS}g[@id='ea-page-frame']/{NS}rect")
    bottom = float(frame.get("y")) + float(frame.get("height"))
    assert float(label.get("y")) + 3 < bottom
    vx, vy, w, h = map(float, root.get("viewBox").split())
    assert vy + h >= bottom + 6
    assert native.model_dump() == before
    native.connectors[0].geometry.labels["LMT"].hidden = True
    hidden = ET.fromstring(render_svg(native, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    hidden_frame = hidden.find(f"./{NS}g[@id='ea-page-frame']/{NS}rect")
    assert float(hidden_frame.get("height")) < float(frame.get("height"))
    assert (
        root.find(f".//{NS}g[@data-connector-id='7']/{NS}path").attrib
        == hidden.find(f".//{NS}g[@data-connector-id='7']/{NS}path").attrib
    )


def test_integer_saved_label_width_allows_small_glyph_rounding_difference():
    conn = model().connectors[0]
    conn.name = None
    conn.top_mid_label = "Transfer of TacCon"
    conn.conveyed_items = [NativeConveyedItem(ea_guid="{ITEM}", name="Transfer of TacCon")]
    conn.geometry.labels["LMT"].cx = 75
    assert _ea_information_flow_lines(conn, False) == ["Transfer of TacCon"]
    conn.geometry.labels["LMT"].cx = 40
    assert len(_ea_information_flow_lines(conn, False)) > 1


def test_multi_item_lists_keep_saved_width_to_avoid_neighbour_collisions():
    conn = model().connectors[0]
    conn.name = None
    conn.conveyed_items = [
        NativeConveyedItem(ea_guid="{FIRST}", name="First"),
        NativeConveyedItem(ea_guid="{SECOND}", name="Second"),
    ]
    conn.geometry.labels["LMT"].cx = 51
    assert _ea_information_flow_lines(conn, False) == ["First,", "Second"]
