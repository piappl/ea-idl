"""KD-24: activity diagrams render activity notation, not class cards.

Synthetic NativeDiagram fixtures only: no extractor, database or reference
model dependencies.  EA rectangle coordinates (SVG y = -EA y).  Action nodes
on an Activity diagram render as rounded action bars; Artifact nodes render
as the EA dog-eared glyph with an «artifact» stereotype on Activity diagrams
but keep the class card on Custom diagrams.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import NativeDiagram, NativeDiagramNode, NativeObjectStyle
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"
DETAIL = NativeDiagramStyleConfig(ea_detail_nodes=True)

STEREOTYPE = "«artifact»"


def node(object_id, name, object_type, left=100, top=100, right=260, bottom=160):
    return NativeDiagramNode(
        object_id=object_id,
        name=name,
        object_type=object_type,
        rect_left=left,
        rect_top=-top,
        rect_right=right,
        rect_bottom=-bottom,
        style=NativeObjectStyle(),
    )


def render(diagram_type, nodes, name="flow"):
    svg = render_svg(
        NativeDiagram(
            diagram_id=1,
            name=name,
            diagram_type=diagram_type,
            canvas_width=800,
            canvas_height=600,
            nodes=list(nodes),
            connectors=[],
        ),
        style=DETAIL,
    )
    root = ET.fromstring(svg)
    groups = {
        int(el.get("data-object-id")): el
        for el in root.iter(NS + "g")
        if (el.get("class") or "").startswith("node-") and el.get("data-object-id")
    }
    return svg, root, groups


def texts(group):
    return [t.text or "" for t in group.iter(NS + "text")]


def dogear(group):
    for shape in group.iter(NS + "path"):
        d = shape.get("d") or ""
        if "L" in d and "Z" in d:
            return shape
    return None


def test_activity_diagram_routes_actions_to_rounded_bars():
    _, _, groups = render("Activity", [node(1, "Work", "Action")])
    group = groups[1]
    assert group.get("class") == "node-activity"
    bodies = [r for r in group.findall(NS + "rect") if r.get("rx")]
    assert bodies and bodies[0].get("rx") == "11"
    assert "Work" in texts(group)


def test_activity_diagram_artifact_draws_dogear_glyph():
    _, _, groups = render("Activity", [node(2, "Part", "Artifact")])
    group = groups[2]
    assert group.get("class") == "node-activity"
    assert dogear(group) is not None
    assert group.find(NS + "polygon") is not None
    assert STEREOTYPE in texts(group)
    assert "Part" in texts(group)
    assert group.findall(NS + "line") == []


def test_activity_diagram_artifact_not_a_class_card():
    svg, _, _ = render("Activity", [node(2, "Part", "Artifact")])
    assert "node-class" not in svg


def test_custom_diagram_artifact_stays_class_card():
    _, _, groups = render("Custom", [node(3, "Part", "Artifact")])
    group = groups[3]
    assert group.get("class") == "node-class"
    assert dogear(group) is None
    assert not any(t.startswith("«") for t in texts(group))


def test_custom_diagram_activity_action_still_rounded():
    _, _, groups = render("Custom", [node(4, "Work", "Action")])
    group = groups[4]
    assert group.get("class") == "node-activity"
    bodies = [r for r in group.findall(NS + "rect") if r.get("rx")]
    assert bodies and bodies[0].get("rx") == "11"


def test_diagram_name_still_renders():
    svg, root, _ = render("Activity", [node(1, "Work", "Action")], name="tooling flow")
    assert root.find(NS + "title").text == "tooling flow"
    assert "tooling flow" in svg
