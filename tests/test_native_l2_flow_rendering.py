"""L2 contained exchange anchors and authoritative conveyed-label presentation."""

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
from eaidl.native_diagram_svg import (
    _ea_contained_flow_route,
    _ea_information_flow_lines,
    ea_text_width,
    render_svg,
)

NS = "{http://www.w3.org/2000/svg}"
DETAIL = NativeDiagramStyleConfig(ea_detail_nodes=True)


def box(oid, left, top, width, height, parent=0):
    return NativeDiagramNode(
        object_id=oid,
        parent_object_id=parent,
        name=f"Node {oid}",
        object_type="Class",
        rect_left=left,
        rect_top=-top,
        rect_right=left + width,
        rect_bottom=-top - height,
        style=NativeObjectStyle(),
    )


def flow(src=1, tgt=2, **updates):
    return NativeDiagramConnector(
        connector_id=7,
        connector_type=updates.pop("connector_type", "InformationFlow"),
        stereotype=updates.pop("stereotype", "OperationalExchange"),
        source_object_id=src,
        target_object_id=tgt,
        geometry=updates.pop(
            "geometry",
            NativeLinkGeometry(
                source_x=0,
                source_y=0,
                end_x=0,
                end_y=0,
                labels={"LMT": NativeLabelPosition(cx=600, ox=35, oy=11)},
            ),
        ),
        style=NativeLinkStyle(),
        **updates,
    )


def payload(name="Track", stereotype="InformationElement", **updates):
    return NativeConveyedItem(ea_guid="{PAYLOAD}", name=name, stereotype=stereotype, **updates)


def rendered(conn, nodes=None, style=DETAIL, **updates):
    diagram = NativeDiagram(
        diagram_id=1,
        name="Exchange",
        canvas_width=600,
        canvas_height=600,
        nodes=nodes or [box(1, 0, 100, 100, 80), box(2, 200, 100, 100, 80)],
        connectors=[conn],
        **updates,
    )
    before = diagram.model_dump()
    root = ET.fromstring(render_svg(diagram, style=style))
    assert diagram.model_dump() == before
    return root.find(f".//{NS}g[@data-connector-id='7']")


def labels(group):
    return group.findall(NS + "text")


def texts(group):
    return [label.text for label in labels(group)]


def points(group):
    return [tuple(map(float, point.split(","))) for point in group.find(NS + "path").get("d")[2:].split(" L ")]


def architecture():
    return box(1, 0, 0, 500, 500).model_copy(update={"stereotype": "OperationalArchitecture"})


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "edge,expected",
    [
        (1, [(130, 0), (130, 50)]),
        (2, [(500, 70), (200, 70)]),
        (3, [(130, 500), (130, 130)]),
        (4, [(0, 70), (100, 70)]),
    ],
)
def test_container_edge_selects_boundary_in_both_directions(reverse, edge, expected):
    outer, child = architecture(), box(2, 100, 50, 100, 80)
    src, tgt = (child, outer) if reverse else (outer, child)
    # Parent offsets deliberately disagree; only the child end controls attachment.
    conn = flow(
        src.object_id,
        tgt.object_id,
        geometry=NativeLinkGeometry(
            edge_style=edge,
            source_x=-20 if reverse else 97,
            source_y=20 if reverse else -99,
            end_x=97 if reverse else -20,
            end_y=-99 if reverse else 20,
        ),
    )
    assert _ea_contained_flow_route(src, tgt, conn, []) == (list(reversed(expected)) if reverse else expected)


def test_container_route_does_not_require_immediate_model_ownership():
    outer, child = architecture(), box(2, 100, 50, 100, 80, parent=17)
    conn = flow(geometry=NativeLinkGeometry(edge_style=3, end_x=-20))
    # Bottom wins despite the child's position near the architecture's top.
    assert _ea_contained_flow_route(outer, child, conn, []) == [(130, 500), (130, 130)]


@pytest.mark.parametrize("edge,expected", [(1, [(200, 0), (200, 50)]), (4, [(0, 130), (100, 130)])])
def test_container_along_side_offset_is_clamped_to_child(edge, expected):
    conn = flow(geometry=NativeLinkGeometry(edge_style=edge, end_x=999, end_y=-999))
    assert _ea_contained_flow_route(architecture(), box(2, 100, 50, 100, 80), conn, []) == expected


@pytest.mark.parametrize(
    "change",
    [
        "bend",
        "peer",
        "outside",
        "same-bounds",
        "missing-offset",
        "invalid-edge",
        "wrong-profile",
        "wrong-object-type",
        "source-feature",
        "target-feature",
        "association",
    ],
)
def test_container_route_bypasses_nonmatching_or_authored_routes(change):
    outer, child = architecture(), box(2, 100, 50, 100, 80)
    conn = flow(geometry=NativeLinkGeometry(edge_style=1, source_x=37, end_x=-20))
    waypoints = []
    if change == "bend":
        waypoints = [(130, 30)]
    elif change == "peer":
        outer = box(1, 0, 0, 100, 80)
    elif change == "outside":
        child.rect_right = 501
    elif change == "same-bounds":
        child = box(2, 0, 0, 500, 500)
    elif change == "missing-offset":
        conn.geometry.end_x = None
    elif change == "invalid-edge":
        conn.geometry.edge_style = 5
    elif change == "wrong-profile":
        outer.stereotype = "ResourceArchitecture"
    elif change == "wrong-object-type":
        outer.object_type = "Part"
    elif change == "source-feature":
        conn.source_feature_guid = "{FEATURE}"
    elif change == "target-feature":
        conn.target_feature_guid = "{FEATURE}"
    else:
        conn.connector_type = "Association"
    assert _ea_contained_flow_route(outer, child, conn, waypoints) is None


def test_container_route_is_applied_only_in_ea_detail_rendering():
    nodes = [architecture(), box(2, 100, 50, 100, 80)]
    conn = flow(geometry=NativeLinkGeometry(edge_style=1, source_x=-20, source_y=20, end_x=-20, end_y=20))
    assert points(rendered(conn, nodes)) == [(130, 0), (130, 50)]
    assert points(rendered(conn, nodes, style=NativeDiagramStyleConfig())) != [(130, 0), (130, 50)]


def test_peer_horizontal_route_remains_unchanged():
    assert points(rendered(flow())) == [(100, 140), (200, 140)]


def test_named_payloads_are_separate_name_and_square_bracket_paragraphs():
    conn = flow(name="Identification result", conveyed_items=[payload("Mine"), payload("NOMBO")])
    before = conn.model_dump()
    assert _ea_information_flow_lines(conn, False) == ["Identification result", "[Mine, NOMBO]"]
    assert conn.model_dump() == before


def test_unnamed_payloads_are_ordered_comma_joined_and_use_all_stereotypes():
    conn = flow(conveyed_items=[payload("Track", stereotypes=["InformationElement", "Secondary"]), payload("Task")])
    assert _ea_information_flow_lines(conn, False) == ["Track, Task"]
    assert _ea_information_flow_lines(conn, True) == ["«InformationElement,Secondary» Track, «InformationElement» Task"]


@pytest.mark.parametrize("items", [[], [payload("Track"), payload(None)]])
def test_empty_or_unresolved_payloads_keep_complete_raw_cache(items):
    conn = flow(name="Produce", top_mid_label="Authored cache {«InformationElement» Track}", conveyed_items=items)
    assert _ea_information_flow_lines(conn, False) == ["Authored cache {«InformationElement» Track}"]


def test_payload_wrap_uses_saved_width_and_rendered_baselines_are_thirteen_apart():
    conn = flow(conveyed_items=[payload("Mission Planning"), payload("Task Execution")])
    conn.geometry.labels["LMT"].cx = 50
    lines = _ea_information_flow_lines(conn, False)
    assert len(lines) > 1
    assert " ".join(lines) == "Mission Planning, Task Execution"
    assert all(ea_text_width(line, 10) <= 50 for line in lines)
    drawn = labels(rendered(conn, hide_element_stereotypes=True))
    assert [label.text for label in drawn] == lines
    assert [float(label.get("y")) for label in drawn] == [147 + 13 * index for index in range(len(lines))]


@pytest.mark.parametrize("element_hidden", [False, True])
@pytest.mark.parametrize("connector_hidden", [False, True])
def test_element_and_connector_stereotype_flags_are_independent(element_hidden, connector_hidden):
    conn = flow(name="Produce", conveyed_items=[payload()], bottom_mid_label="«OperationalExchange»")
    drawn = texts(rendered(conn, hide_element_stereotypes=element_hidden, hide_connector_stereotypes=connector_hidden))
    assert drawn[:2] == ["Produce", "[Track]" if element_hidden else "[«InformationElement» Track]"]
    assert ("«OperationalExchange»" in drawn) is (not connector_hidden)


def test_hidden_lmt_and_exact_stereotype_bottom_are_suppressed_independently():
    conn = flow(name="Produce", conveyed_items=[payload()], bottom_mid_label="«OperationalExchange»")
    conn.geometry.labels["LMT"].hidden = True
    assert texts(rendered(conn, hide_connector_stereotypes=False)) == ["«OperationalExchange»"]
    assert texts(rendered(conn, hide_connector_stereotypes=True)) == []
    conn.bottom_mid_label = "«Authored semantic label»"
    assert texts(rendered(conn, hide_connector_stereotypes=True)) == ["«Authored semantic label»"]
    conn.geometry.labels["LMB"] = NativeLabelPosition(hidden=True)
    assert texts(rendered(conn)) == []


@pytest.mark.parametrize("name,expected_x", [("Produce", 150), (None, 185)])
def test_named_labels_ignore_stale_ox_unnamed_labels_keep_offset_and_both_use_oy(name, expected_x):
    conn = flow(name=name, conveyed_items=[payload()])
    drawn = labels(rendered(conn, hide_element_stereotypes=True))
    assert float(drawn[0].get("x")) == expected_x
    assert float(drawn[0].get("y")) == 147


def test_other_information_flow_profiles_keep_the_existing_raw_label_presentation():
    conn = flow(stereotype="ResourceExchange", name="Produce", conveyed_items=[payload()], top_mid_label="Cached text")
    assert texts(rendered(conn)) == ["Cached text"]
    assert texts(rendered(conn, style=NativeDiagramStyleConfig())) == []
