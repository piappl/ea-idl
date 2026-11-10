"""Synthetic regression cases for the November native-renderer review."""

import re
import shutil
import sqlite3
from unittest.mock import patch
from xml.etree import ElementTree as ET

import pytest

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
    NativeSequenceMessage,
)
from eaidl import native_diagram_svg as svg

NS = "{http://www.w3.org/2000/svg}"
STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)


def node(oid, left=0, top=0, width=120, height=200, **kwargs):
    return NativeDiagramNode(
        object_id=oid,
        name=f"Node{oid}",
        object_type=kwargs.pop("object_type", "Class"),
        rect_left=left,
        rect_top=-top,
        rect_right=left + width,
        rect_bottom=-top - height,
        style=kwargs.pop("style", NativeObjectStyle()),
        **kwargs,
    )


def diagram(nodes, **kwargs):
    return NativeDiagram(
        diagram_id=kwargs.pop("diagram_id", 1),
        name="Synthetic",
        canvas_width=1000,
        canvas_height=800,
        diagram_type=kwargs.pop("diagram_type", "Class"),
        nodes=nodes,
        **kwargs,
    )


def points(root, cid):
    group = root.find(f".//{NS}g[@data-connector-id='{cid}']")
    return [
        tuple(map(float, pair.split(","))) for pair in group.find(f"{NS}path").get("d")[2:].replace(" L ", " ").split()
    ]


@pytest.mark.parametrize("child_left,child_top", [(100, 80), (-130, -70)])
def test_nested_clip_maps_back_to_container_interior(child_left, child_top):
    child = diagram([node(20, child_left, child_top)], diagram_id=2)
    parent = node(1, 40, 60, width=300, height=300, nested_diagram=child)
    root = ET.fromstring(svg.render_svg(diagram([parent]), STYLE))
    content = root.find(f".//{NS}g[@class='ea-nested-diagram']")
    tx, ty, sx, sy = map(float, re.findall(r"-?\d+(?:\.\d+)?", content.get("transform")))
    rect = root.find(f".//{NS}clipPath/{NS}rect")
    assert float(rect.get("x")) * sx + tx == pytest.approx(parent.rect_left + 1)
    assert float(rect.get("y")) * sy + ty == pytest.approx(-parent.rect_top + svg._ea_detail_header_height(parent))


def test_nested_previews_have_unique_ids_and_scoped_object_identity():
    child = diagram([node(20, 100, 80)], diagram_id=2)
    root = ET.fromstring(
        svg.render_svg(
            diagram(
                [
                    node(1, width=300, height=300, nested_diagram=child),
                    node(2, left=400, width=300, height=300, nested_diagram=child),
                    node(20, left=800),
                ]
            ),
            STYLE,
        )
    )
    ids = [e.get("id") for e in root.iter() if e.get("id")]
    assert len(ids) == len(set(ids))
    object_ids = [e.get("data-object-id") for e in root.iter() if e.get("data-object-id")]
    assert len(object_ids) == len(set(object_ids))
    assert len(root.findall(f".//{NS}g[@data-nested-object-id='20']")) == 2


@pytest.mark.parametrize("reverse", [False, True])
def test_named_parallel_links_have_distinct_geometry_even_when_reversed(reverse):
    connectors = [
        NativeDiagramConnector(
            connector_id=i,
            connector_type="Association",
            name=f"Link{i}",
            source_object_id=2 if reverse and i == 2 else 1,
            target_object_id=1 if reverse and i == 2 else 2,
            geometry=NativeLinkGeometry(),
            style=NativeLinkStyle(),
        )
        for i in (1, 2)
    ]
    root = ET.fromstring(svg.render_svg(diagram([node(1), node(2, left=400)], connectors=connectors), STYLE))
    first, second = points(root, 1), points(root, 2)
    if reverse:
        second.reverse()
    assert first != second
    assert abs(first[0][1] - second[0][1]) == pytest.approx(8)


@pytest.mark.parametrize("stereotype", [None, "idlClass"])
def test_plain_genlink_corner_does_not_overlap_generalization_parent(stereotype):
    item = node(1, parent_name="Parent", genlink_parent="Alias", stereotype=stereotype)
    root = ET.fromstring(svg.render_svg(diagram([item]), STYLE))
    labels = {e.text: e for e in root.iter(f"{NS}text")}
    assert abs(float(labels["Alias"].get("y")) - float(labels["Parent"].get("y"))) >= 13
    assert float(labels["Alias"].get("y")) < float(labels["Node1"].get("y"))
    if stereotype:
        assert abs(float(labels["Alias"].get("y")) - float(labels["«idlClass»"].get("y"))) >= 13


def test_enum_literals_are_grouped_by_owner_then_stored_position():
    attrs = [
        NativeDiagramAttribute(name=name, type="", position=pos, inherited_from=owner, inheritance_depth=depth)
        for name, pos, owner, depth in [
            ("own2", 1, None, 0),
            ("base2", 1, "Base", 1),
            ("own1", 0, None, 0),
            ("base1", 0, "Base", 1),
            ("root1", 0, "Root", 2),
        ]
    ]
    item = node(1, object_type="Enumeration", height=400, attributes=attrs)
    root = ET.fromstring(svg.render_svg(diagram([item], show_inherited_attrs=True), STYLE))
    assert [a.name for a in svg._ea_visible_attributes(item)] == ["own1", "own2", "base1", "base2", "root1"]
    labels = [e.text for e in root.iter(f"{NS}text")]
    assert labels.count("::Base") == 1
    assert labels.count("::Root") == 1


def test_geometryless_sequence_places_all_lifelines_and_messages():
    lifelines = [node(i, width=0, height=0, object_type="Sequence") for i in (1, 2, 3)]
    messages = [
        NativeSequenceMessage(connector_id=i, source_object_id=i, target_object_id=i + 1, sequence_no=i) for i in (1, 2)
    ]
    source = diagram(lifelines, diagram_type="Sequence", sequence_messages=messages)
    laid, laid_messages = svg._lay_out_sequence_diagram(source, lifelines)
    assert all(n.rect_right > n.rect_left and n.rect_top > n.rect_bottom for n in laid)
    assert len({n.rect_left for n in laid}) == 3
    assert all(m.start_x != m.end_x and m.start_y < 0 for m in laid_messages)
    assert laid_messages[1].start_y < laid_messages[0].start_y
    root = ET.fromstring(svg.render_svg(source, STYLE))
    assert all(
        float(r.get("width")) > 0 and float(r.get("height")) > 0
        for r in root.findall(f".//{NS}g[@class='lifeline']/{NS}rect")
    )
    vx, vy, vw, vh = map(float, root.get("viewBox").split())
    for rect in root.findall(f".//{NS}g[@class='lifeline']/{NS}rect"):
        assert float(rect.get("x")) + float(rect.get("width")) <= vx + vw
        assert float(rect.get("y")) + float(rect.get("height")) <= vy + vh
    assert all(n.rect_right == 0 for n in source.nodes)


@pytest.mark.parametrize(
    "left,top,tw,th,sx,sy,ex,ey,route_length",
    [
        (100, 180, 120, 70, 0, 75, 0, 35, 3),
        (200, 300, 100, 200, 30, 50, 0, 100, 4),
    ],
)
def test_stateflow_saved_anchors_keep_elbows_orthogonal(left, top, tw, th, sx, sy, ex, ey, route_length):
    src = node(1, width=60, height=150, object_type="State", note_text="entry / action")
    tgt = node(2, left, top, tw, th, object_type="State", note_text="entry / action")
    conn = NativeDiagramConnector(
        connector_id=7,
        connector_type="StateFlow",
        source_object_id=1,
        target_object_id=2,
        geometry=NativeLinkGeometry(edge_style=2, source_x=sx, source_y=sy, end_x=ex, end_y=ey),
        style=NativeLinkStyle(),
    )
    root = ET.fromstring(svg.render_svg(diagram([src, tgt], diagram_type="Statechart", connectors=[conn]), STYLE))
    route = points(root, 7)
    assert len(route) == route_length
    assert route[0] == (30 + sx, 75 - sy)
    assert route[-1] == (left + tw / 2 + ex, top + th / 2 - ey)
    assert all(a[0] == pytest.approx(b[0]) or a[1] == pytest.approx(b[1]) for a, b in zip(route, route[1:]))


def test_default_inheritance_visibility_matches_extracted_diagrams():
    assert diagram([]).show_inherited_attrs is False


def test_nested_extraction_stops_before_querying_grandchildren(tmp_path):
    path = tmp_path / "nested.qea"
    shutil.copy("tests/data/empty.qea", path)
    with sqlite3.connect(path) as db:
        db.execute("INSERT OR REPLACE INTO t_package (Package_ID, Name) VALUES (1, 'Synthetic')")
        for did in (1, 2, 3):
            db.execute(
                "INSERT INTO t_diagram (Diagram_ID, Package_ID, Name, Diagram_Type) VALUES (?, 1, ?, 'Class')",
                (did, f"Diagram{did}"),
            )
            db.execute(
                "INSERT INTO t_object (Object_ID, Package_ID, Name, Object_Type, PDATA1) VALUES (?, 1, ?, 'UMLDiagram', ?)",
                (did, f"Node{did}", str(did + 1)),
            )
            db.execute(
                "INSERT INTO t_diagramobjects (Diagram_ID, Object_ID, RectLeft, RectTop, RectRight, RectBottom) VALUES (?, ?, 0, 0, 300, -300)",
                (did, did),
            )
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{path}")
    try:
        with patch.object(extractor, "_extract_diagram", wraps=extractor._extract_diagram) as extract:
            result = extractor.extract_by_id(1)
        assert [call.args[0].attr_diagram_id for call in extract.call_args_list] == [1, 2]
        assert result.nodes[0].nested_diagram.nodes[0].nested_diagram is None
        assert not extractor._nested_ancestors
    finally:
        extractor.close()


def test_paint_order_caches_geometry_instead_of_converting_each_pair():
    nodes = [node(i, left=i * 150, height=60) for i in range(40)]
    source = diagram(nodes)
    with patch.object(svg, "_ea_to_svg", wraps=svg._ea_to_svg) as convert, patch.object(svg, "_render_class_node"):
        svg._render_class_content(ET.Element("svg"), source, {n.object_id: n for n in nodes}, STYLE, {})
    assert convert.call_count <= 2 * len(nodes)


@pytest.mark.parametrize("diagram_flag", [False, True])
@pytest.mark.parametrize("node_flag", [None, False, True])
def test_inheritance_visibility_uses_the_same_policy_for_portable_rendering(diagram_flag, node_flag):
    attrs = [
        NativeDiagramAttribute(name="own", type="int"),
        NativeDiagramAttribute(name="inherited", type="int", inherited_from="Base", inheritance_depth=1),
    ]
    item = node(1, style=NativeObjectStyle(show_inherited_attrs=node_flag), attributes=attrs, height=300)
    source = diagram([item], show_inherited_attrs=diagram_flag)
    root = ET.fromstring(svg.render_svg(source, STYLE))
    labels = [e.text for e in root.iter(f"{NS}text")]
    expected = diagram_flag if node_flag is None else node_flag
    assert ("inherited: int" in labels) is expected
    assert len(source.nodes[0].attributes) == 2


def test_parallel_link_spacing_survives_database_id_remapping():
    nodes = [node(1), node(2, left=400)]
    connectors = [
        NativeDiagramConnector(
            connector_id=i,
            connector_type="Association",
            name=f"Link{i}",
            ea_guid=f"{{LINK-{i}}}",
            source_object_id=1 if i == 1 else 2,
            target_object_id=2 if i == 1 else 1,
            geometry=NativeLinkGeometry(),
            style=NativeLinkStyle(),
        )
        for i in (1, 2)
    ]
    root = ET.fromstring(svg.render_svg(diagram(nodes, connectors=connectors), STYLE))
    remap = {1: 20, 2: 10}
    remapped_nodes = [n.model_copy(update={"object_id": remap[n.object_id]}) for n in nodes]
    remapped_links = [
        c.model_copy(
            update={"source_object_id": remap[c.source_object_id], "target_object_id": remap[c.target_object_id]}
        )
        for c in connectors
    ]
    rebuilt = ET.fromstring(svg.render_svg(diagram(remapped_nodes, connectors=remapped_links), STYLE))
    assert points(root, 1) == points(rebuilt, 1)
    assert points(root, 2) == points(rebuilt, 2)
