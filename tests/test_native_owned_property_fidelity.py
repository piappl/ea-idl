"""KD-04 regression: owned-Property mini-box footers match EA's layout.

EA renders the owner footer of an owned-Property Part card horizontally
CENTRED under the box and WRAPS it when the value does not fit the stored
width: the first line shrinks to just ``(from`` and the path segments
continue on the following centred lines (a line may spill past both box
edges).  The renderer emitted one left-aligned ``(from Owner)`` line that
overflowed the 70-unit mini-box; this file pins the centred, wrapped form.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import NativeDiagram, NativeDiagramNode, NativeObjectStyle
from eaidl.native_diagram_svg import _ea_text_width, render_svg

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=True)


def make_node(
    name="Property",
    object_type="Part",
    stereotype="ReferencePointPart",
    display_context="SpeedMeasurementSystem",
    left=0,
    top=0,
    right=70,
    bottom=-60,
    **updates,
):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=object_type,
        stereotype=stereotype,
        display_context=display_context,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=updates.pop("style", NativeObjectStyle()),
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


def footer_lines(group):
    labels = [
        label
        for label in group.findall(NS + "text")
        if label.get("font-style") == "italic" and label.text and label.text.strip()
    ]
    return labels


def test_owned_property_box_keeps_blue_body_bold_name_and_clipped_stereotype():
    group = node_group(render(make_diagram([make_node()])), 1)
    assert any("daeafc" in (rect.get("fill") or "") for rect in group.findall(NS + "rect"))
    names = [
        label
        for label in group.findall(NS + "text")
        if label.get("font-weight") == "bold" and label.text and "Property" in label.text
    ]
    assert [label.text for label in names] == ["Property"]
    stereotypes = [label.text for label in group.findall(NS + "text") if label.text and label.text.startswith("«")]
    assert stereotypes, "stereotype line missing"
    clipped = stereotypes[0]
    assert clipped.endswith("...")
    assert clipped != "«ReferencePointPart»"


def test_owner_footer_is_centred_and_wraps_below_the_box():
    group = node_group(render(make_diagram([make_node()])), 1)
    footers = footer_lines(group)
    assert len(footers) > 1, f"footer not wrapped: {[label.text for label in footers]}"
    assert all(label.get("text-anchor") == "middle" for label in footers)
    # Baselines descend below the box at the 13 px footer pitch.
    ys = [float(label.get("y")) for label in footers]
    assert ys == sorted(ys)
    body = group.findall(NS + "rect")[-1]
    assert min(ys) > float(body.get("y")) + float(body.get("height"))
    joined = "".join((label.text or "").strip() for label in footers)
    assert joined == "(fromSpeedMeasurementSystem)"
    # No line overflows the 70-unit box by more than the "(from" prefix.
    prefix_width = _ea_text_width("(from", 10)
    assert _ea_text_width(footers[0].text, 10) <= prefix_width


def test_multi_segment_owner_footer_wraps_at_segment_boundaries():
    node = make_node(display_context="AreaMeasurementSystem::ZoneA")
    group = node_group(render(make_diagram([node])), 1)
    footers = footer_lines(group)
    assert len(footers) > 1
    joined = "".join((label.text or "").strip() for label in footers)
    assert joined == "(fromAreaMeasurementSystem::ZoneA)"
    assert all(label.get("text-anchor") == "middle" for label in footers)
