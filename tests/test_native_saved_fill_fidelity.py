"""KD-15/KD-16 regression: saved-colour cards get EA's gradient body + shadow.

The EA reference paints every card whose resolved body fill is a saved
non-white colour with a 2-stop horizontal gradient (darkening to the right)
and an offset drop shadow, whatever the Object_Type.  The renderer whitelisted
Class/Enumeration/Part only, so ``Object``-typed cards with a saved BCol
(e.g. MIP 5.3 "Example - Types of SurfaceVessels") rendered flat and
shadowless, and ``idlEnum`` classes without a saved colour rendered white
instead of the orange EA gives every idl* stereotype.  This file pins the
resolved-fill-driven paint and the white/unset guards.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import NativeDiagram, NativeDiagramNode, NativeObjectStyle
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=True)
NO_RESPECT = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=False)
NO_DETAIL = NativeDiagramStyleConfig(ea_detail_nodes=False, respect_ea_colors=True)

SURFACE_VESSEL_BCOL = 16760791  # COLORREF 0x00BFFFD7 -> #d7bfff


def make_node(name="Card", object_type="Object", stereotype="", background_color=-1, **updates):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=object_type,
        stereotype=stereotype,
        rect_left=updates.pop("rect_left", 0),
        rect_top=updates.pop("rect_top", 0),
        rect_right=updates.pop("rect_right", 160),
        rect_bottom=updates.pop("rect_bottom", -90),
        style=updates.pop("style", NativeObjectStyle(background_color=background_color)),
        **updates,
    )


def make_diagram(nodes, **updates):
    return NativeDiagram(
        diagram_id=1,
        name="Diagram",
        diagram_type=updates.pop("diagram_type", "Class"),
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        **updates,
    )


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


def node_group(root, object_id):
    group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='{object_id}']")
    assert group is not None, f"node group {object_id} missing"
    return group


def body_rect(group):
    rects = group.findall(NS + "rect")
    assert rects, "node has no rect"
    return rects[-1]


def test_object_card_with_saved_colour_gets_gradient_and_shadow():
    node = make_node(name="SurfaceVessel", background_color=SURFACE_VESSEL_BCOL)
    svg = render_svg(make_diagram([node]), style=EA_STYLE)
    group = node_group(ET.fromstring(svg), 1)
    body = body_rect(group)
    assert (body.get("fill") or "").startswith("url(#ea-fill-"), body.get("fill")
    rects = group.findall(NS + "rect")
    assert len(rects) >= 2
    assert rects[0].get("class") == "ea-node-shadow"
    assert 'id="ea-fill-d7bfff"' in svg, "referenced gradient did not materialise in defs"


def test_idl_enum_class_without_saved_colour_paints_orange_card_gradient():
    node = make_node(name="TaskStateEnum", object_type="Class", stereotype="idlEnum")
    svg = render_svg(make_diagram([node]), style=EA_STYLE)
    group = node_group(ET.fromstring(svg), 1)
    assert body_rect(group).get("fill") == "url(#ea-fill-ef7d00)"
    assert 'id="ea-fill-ef7d00"' in svg


def test_object_card_without_saved_colour_stays_flat_white_without_shadow():
    node = make_node(name="PlainObject", object_type="Object")
    svg = render_svg(make_diagram([node]), style=EA_STYLE)
    group = node_group(ET.fromstring(svg), 1)
    assert body_rect(group).get("fill") == "#ffffff"
    assert group.find(NS + "rect[@" + "class='ea-node-shadow']") is None
    assert "ea-node-shadow" not in ET.tostring(group, encoding="unicode")


def make_nested_diagram():
    """Two coloured class cards side by side, as a child diagram would store."""
    return make_diagram(
        [
            make_node(
                name="Person",
                object_type="Class",
                object_id=11,
                rect_left=10,
                rect_top=-10,
                rect_right=150,
                rect_bottom=-90,
                background_color=SURFACE_VESSEL_BCOL,
            ),
            make_node(
                name="Organisation",
                object_type="Class",
                object_id=12,
                rect_left=200,
                rect_top=-10,
                rect_right=340,
                rect_bottom=-90,
                background_color=12582911,  # COLORREF 0x00BFFFFF -> #ffffbf (MIP "All Data Types" cards)
            ),
        ]
    )


def make_container_node(nested, object_id=5):
    return make_node(
        name="Person Data Types",
        object_type="UMLDiagram",
        object_id=object_id,
        rect_left=0,
        rect_top=0,
        rect_right=400,
        rect_bottom=-300,
        nested_diagram=nested,
    )


def nested_viewport(group):
    groups = [
        g
        for g in group.iter(NS + "g")
        if (g.get("transform") or "").startswith("translate(") and "scale(" in (g.get("transform") or "")
    ]
    assert groups, "no translate/scale viewport group inside the container"
    return groups[0]


def test_nested_diagram_renders_child_cards_scaled_and_clipped():
    container = make_container_node(make_nested_diagram())
    svg = render_svg(make_diagram([container]), style=EA_STYLE)
    root = ET.fromstring(svg)
    group = node_group(root, 5)
    viewport = nested_viewport(group)
    clip_ref = viewport.get("clip-path")
    assert clip_ref and clip_ref.startswith("url(#ea-nested-clip-5)"), clip_ref
    assert root.find(f".//{NS}clipPath[@id='ea-nested-clip-5']") is not None
    painted = ET.tostring(viewport, encoding="unicode")
    assert "url(#ea-fill-d7bfff)" in painted, "child BCol gradient reference missing from viewport"
    assert "url(#ea-fill-ffffbf)" in painted, "second child fill missing from viewport"
    assert "Person" in painted and "Organisation" in painted
    assert 'id="ea-fill-d7bfff"' in svg and 'id="ea-fill-ffffbf"' in svg


def test_nested_diagram_none_renders_byte_identical():
    with_explicit_none = render_svg(make_diagram([make_container_node(None)]), style=EA_STYLE)
    without_field = render_svg(
        make_diagram(
            [
                make_node(
                    name="Person Data Types",
                    object_type="UMLDiagram",
                    object_id=5,
                    rect_left=0,
                    rect_top=0,
                    rect_right=400,
                    rect_bottom=-300,
                )
            ]
        ),
        style=EA_STYLE,
    )
    assert with_explicit_none == without_field


def test_gated_styles_keep_nested_children_unrendered_or_flat():
    # ea_detail_nodes=False keeps the container a plain frame with no child
    # content at all; respect_ea_colors=False renders the children but keeps
    # them flat theme white (no saved-fill gradients).
    plain = render_svg(make_diagram([make_container_node(make_nested_diagram())]), style=NO_DETAIL)
    assert "scale(" not in plain
    assert "ea-nested-clip" not in plain
    flat = render_svg(make_diagram([make_container_node(make_nested_diagram())]), style=NO_RESPECT)
    viewport = nested_viewport(node_group(ET.fromstring(flat), 5))
    painted = ET.tostring(viewport, encoding="unicode")
    assert "Person" in painted and "Organisation" in painted
    assert "url(#ea-fill-" not in painted
    assert 'fill="#ffffff"' in painted


def test_nested_diagram_model_roundtrip_keeps_plain_nodes_untouched():
    container = make_container_node(make_nested_diagram())
    plain = make_node(name="PlainObject", object_type="Object", object_id=9)
    dumped = plain.model_dump()
    assert dumped["nested_diagram"] is None
    assert NativeDiagramNode.model_validate(dumped) == plain
    restored = NativeDiagram.model_validate(make_diagram([container]).model_dump())
    revived = restored.nodes[0]
    assert revived.nested_diagram is not None
    assert [n.name for n in revived.nested_diagram.nodes] == ["Person", "Organisation"]
    assert all(n.nested_diagram is None for n in revived.nested_diagram.nodes)


def test_gated_styles_keep_saved_colour_cards_flat_and_shadowless():
    # respect_ea_colors=False discards the saved colour entirely (theme white);
    # ea_detail_nodes=False keeps the flat saved hex.  Neither may gradient
    # the body or drop a shadow.
    for style, expected_fill in ((NO_RESPECT, "#ffffff"), (NO_DETAIL, "#d7bfff")):
        node = make_node(
            name="SurfaceVessel",
            background_color=SURFACE_VESSEL_BCOL,
            object_id=2 if style is NO_RESPECT else 3,
        )
        group = node_group(render(make_diagram([node]), style=style), node.object_id)
        body = body_rect(group)
        assert body.get("fill") == expected_fill, (style, body.get("fill"))
        assert "ea-node-shadow" not in ET.tostring(group, encoding="unicode")
        assert "url(#ea-fill-" not in ET.tostring(group, encoding="unicode")
