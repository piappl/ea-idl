"""Diagram stereotype visibility changes presentation without losing semantics."""

from xml.etree import ElementTree as ET

import pytest

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLabelPosition,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import _render_class_node, _render_connector, render_svg

NS = "{http://www.w3.org/2000/svg}"
STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)


def node(object_type="Class", stereotype="OperationalPerformer", **updates):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=updates.pop("name", "Actor"),
        object_type=object_type,
        stereotype=stereotype,
        rect_left=updates.pop("rect_left", 20),
        rect_right=updates.pop("rect_right", 200),
        rect_top=-50,
        rect_bottom=-200,
        style=NativeObjectStyle(),
        **updates,
    )


def connector(ctype="InformationFlow", **updates):
    return NativeDiagramConnector(
        connector_id=7,
        connector_type=ctype,
        source_object_id=1,
        target_object_id=2,
        stereotype=updates.pop("stereotype", "OperationalExchange"),
        style=NativeLinkStyle(),
        geometry=NativeLinkGeometry(labels={"LMT": NativeLabelPosition(), "LMB": NativeLabelPosition()}),
        **updates,
    )


def diagram(nodes, connectors=(), **updates):
    return NativeDiagram(
        diagram_id=1,
        name="Visibility",
        diagram_type="Custom",
        canvas_width=600,
        canvas_height=400,
        nodes=nodes,
        connectors=list(connectors),
        **updates,
    )


def rendered(model, style=STYLE):
    return ET.fromstring(render_svg(model, style=style))


def texts(group):
    return [element.text for element in group.iter(NS + "text")]


def object_group(root, object_id=1):
    return root.find(f".//{NS}g[@data-object-id='{object_id}']")


def link_group(root):
    return root.find(f".//{NS}g[@data-connector-id='7']")


@pytest.mark.parametrize("element_hidden", [False, True])
@pytest.mark.parametrize("connector_hidden", [False, True])
@pytest.mark.parametrize(
    "object_type,stereotype",
    [("Class", "OperationalPerformer"), ("Part", "ResourceRole"), ("Package", "ArchitecturalDescription")],
)
def test_custom_diagram_flags_are_independent(element_hidden, connector_hidden, object_type, stereotype):
    first = node(object_type, stereotype)
    second = node(object_id=2, rect_left=350, rect_right=530)
    flow = connector(top_mid_label="Semantic exchange", bottom_mid_label="«OperationalExchange»")
    model = diagram(
        [first, second],
        [flow],
        hide_element_stereotypes=element_hidden,
        hide_connector_stereotypes=connector_hidden,
    )
    original = model.model_dump()
    root = rendered(model)
    assert (f"«{stereotype}»" in texts(object_group(root))) == (not element_hidden)
    assert ("«OperationalExchange»" in texts(link_group(root))) == (not connector_hidden)
    assert "Semantic exchange" in texts(link_group(root))
    assert "Actor" in texts(object_group(root))
    assert model.model_dump() == original
    visible = rendered(model.model_copy(update={"hide_element_stereotypes": False}))
    fills = [rect.get("fill") for rect in object_group(root).findall(NS + "rect")]
    assert fills == [rect.get("fill") for rect in object_group(visible).findall(NS + "rect")]


@pytest.mark.parametrize("parent_name", [None, "Parent"])
def test_detail_name_and_compartment_move_only_when_stereotype_is_hidden(parent_name):
    item = node(parent_name=parent_name, attributes=[NativeDiagramAttribute(name="value", type="String")])
    visible = object_group(rendered(diagram([item])))
    hidden = object_group(rendered(diagram([item], hide_element_stereotypes=True)))
    visible_name = next(text for text in visible.iter(NS + "text") if text.text == "Actor")
    hidden_name = next(text for text in hidden.iter(NS + "text") if text.text == "Actor")
    assert float(visible_name.get("y")) - float(hidden_name.get("y")) == 13
    assert float(visible.find(NS + "line").get("y1")) - float(hidden.find(NS + "line").get("y1")) == 13
    if parent_name:
        assert parent_name in texts(hidden)
    plain = node(stereotype=None, parent_name=parent_name)
    assert render_svg(diagram([plain]), style=STYLE) == render_svg(
        diagram([plain], hide_element_stereotypes=True), style=STYLE
    )


def test_resource_role_hidden_name_starts_at_first_header_line():
    item = node("Part", "ResourceRole", classifier_name="Sensor")
    visible = object_group(rendered(diagram([item])))
    hidden = object_group(rendered(diagram([item], hide_element_stereotypes=True)))
    assert texts(hidden) == ["Actor / Sensor"]
    assert float(hidden.find(NS + "text").get("y")) == 65
    visible_name = next(text for text in visible.iter(NS + "text") if text.text == "Actor / Sensor")
    assert float(visible_name.get("y")) == 80


def test_package_hidden_stereotype_uses_short_tab():
    item = node("Package", "ArchitecturalDescription")
    visible = object_group(rendered(diagram([item])))
    hidden = object_group(rendered(diagram([item], hide_element_stereotypes=True)))
    assert visible.find(NS + "rect").get("height") == "36"
    assert hidden.find(NS + "rect").get("height") == "24"


def test_hidden_idl_enum_header_preserves_literal_format_and_theme():
    item = node(stereotype="idlEnum", attributes=[NativeDiagramAttribute(name="VALUE", type="")])
    model = diagram([item], hide_element_stereotypes=True)
    root = rendered(model)
    assert "«idlEnum»" not in texts(object_group(root))
    assert "VALUE" in texts(object_group(root))
    assert "VALUE: " not in texts(object_group(root))
    assert item.stereotype == "idlEnum"
    visible = object_group(rendered(diagram([item])))
    assert [rect.get("fill") for rect in object_group(root).findall(NS + "rect")] == [
        rect.get("fill") for rect in visible.findall(NS + "rect")
    ]


@pytest.mark.parametrize("ctype", ["Dependency", "Usage", "Abstraction", "Generalization", "Association"])
def test_connector_stereotype_is_hidden_without_losing_roles_or_name(ctype):
    nodes = [node(), node(object_id=2, rect_left=350, rect_right=530)]
    link = connector(ctype, name="Semantic name", source_role="sender", target_role="receiver")
    model = diagram(nodes, [link])
    visible = link_group(rendered(model))
    hidden = link_group(rendered(model.model_copy(update={"hide_connector_stereotypes": True})))
    assert "«OperationalExchange»" in texts(visible)
    assert "«OperationalExchange»" not in texts(hidden)
    assert "+sender" in texts(hidden)
    assert "+receiver" in texts(hidden)
    if ctype == "Association":
        assert "Semantic name" in texts(hidden)
    assert visible.find(NS + "path").attrib == hidden.find(NS + "path").attrib


@pytest.mark.parametrize(
    "bottom_label",
    ["«semantic payload»", "«OperationalExchange» details", " OperationalExchange ", "«OperationalExchange »"],
)
def test_information_flow_retains_arbitrary_bottom_mid_text(bottom_label):
    nodes = [node(), node(object_id=2, rect_left=350, rect_right=530)]
    link = connector(top_mid_label="«OperationalExchange»", bottom_mid_label=bottom_label)
    group = link_group(rendered(diagram(nodes, [link], hide_connector_stereotypes=True)))
    assert "«OperationalExchange»" in texts(group)
    assert bottom_label in texts(group)


@pytest.mark.parametrize("style", [NativeDiagramStyleConfig(), NativeDiagramStyleConfig(compact_nodes=True)])
def test_other_class_styles_honor_hidden_headers_and_preserve_names(style):
    model = diagram([node()], hide_element_stereotypes=True)
    root = rendered(model, style)
    assert "«OperationalPerformer»" not in texts(object_group(root))
    assert "Actor" in texts(object_group(root))


def test_direct_render_helpers_default_to_showing_stereotypes():
    item = node()
    parent = ET.Element("g")
    _render_class_node(parent, item, STYLE)
    assert "«OperationalPerformer»" in [text.text for text in parent.iter("text")]
    parent = ET.Element("g")
    _render_connector(
        parent, connector("Dependency"), {1: item, 2: node(object_id=2, rect_left=350, rect_right=530)}, STYLE
    )
    assert "«OperationalExchange»" in [text.text for text in parent.iter("text")]


@pytest.mark.parametrize("stereotype", ["Implements", "IsCapableToPerform"])
def test_naf_abstraction_semantic_labels_survive_hidden_stereotypes(stereotype):
    nodes = [node(), node(object_id=2, rect_left=350, rect_right=530)]
    link = connector("Abstraction", stereotype=stereotype)
    visible = link_group(rendered(diagram(nodes, [link])))
    hidden = link_group(rendered(diagram(nodes, [link], hide_connector_stereotypes=True)))
    assert f"«{stereotype}»" in texts(hidden)
    assert ET.tostring(visible) == ET.tostring(hidden)
