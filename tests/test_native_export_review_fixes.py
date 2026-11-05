"""Export-review fixes: EA-detail enum literal rows and async sequence arrowheads."""

from xml.etree import ElementTree as ET

import pytest

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramNode,
    NativeObjectStyle,
    NativeSequenceMessage,
)
from eaidl.native_diagram_svg import _render_sequence_message, render_svg

SVG_NS = "{http://www.w3.org/2000/svg}"


def _enum_node(**overrides) -> NativeDiagramNode:
    node = NativeDiagramNode(
        object_id=7,
        name="Colour",
        object_type="Class",
        stereotype="idlEnum",
        stereotypes=["idlEnum"],
        rect_left=40,
        rect_top=200,
        rect_right=240,
        rect_bottom=-60,
        style=NativeObjectStyle(),
        attributes=[
            NativeDiagramAttribute(name="Red", type=""),
            NativeDiagramAttribute(name="Green", type="", lower_bound="0", upper_bound="*"),
            NativeDiagramAttribute(name="Flag", type="boolean"),
        ],
    )
    return node.model_copy(update=overrides)


def _render_single_node(node: NativeDiagramNode):
    diagram = NativeDiagram(
        diagram_id=1,
        name="Enums",
        diagram_type="Class",
        canvas_width=400,
        canvas_height=400,
        nodes=[node],
    )
    return ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))


def _attribute_labels(root) -> list:
    group = root.find(f".//{SVG_NS}g[@class='node-class']")
    assert group is not None
    return [text.text for text in group.iter(f"{SVG_NS}text")]


@pytest.mark.parametrize(
    "overrides",
    [
        {"object_type": "Enumeration", "stereotype": None, "stereotypes": []},
        {"object_type": "Class", "stereotype": "idlEnum", "stereotypes": ["idlEnum"]},
        # Real reference classes: primary DataElement, secondary idlEnum.
        {"object_type": "Class", "stereotype": "DataElement", "stereotypes": ["DataElement", "idlEnum"]},
    ],
    ids=["uml-enumeration", "primary-idlEnum", "secondary-idlEnum"],
)
def test_enum_literal_rows_omit_type_separator(overrides):
    root = _render_single_node(_enum_node(**overrides))
    labels = _attribute_labels(root)
    # Empty-typed literals render as name (+bounds), without ": ".
    assert "Red" in labels
    assert "Green [0..*]" in labels
    # Typed attributes keep the regular "name: type" formatting.
    assert "Flag: boolean" in labels
    assert not any(label.startswith("Red:") or label.startswith("Green:") for label in labels)


def test_non_enum_class_keeps_separator_for_empty_type():
    root = _render_single_node(_enum_node(object_type="Class", stereotype="DataElement", stereotypes=["DataElement"]))
    labels = _attribute_labels(root)
    assert "Red: " in labels
    assert "Green:  [0..*]" in labels
    assert "Flag: boolean" in labels


def test_visibility_symbols_and_bounds_survive_enum_row_fix():
    node = _enum_node(attributes=[NativeDiagramAttribute(name="Amber", type="", visibility="Private", upper_bound="1")])
    root = _render_single_node(node)
    group = root.find(f".//{SVG_NS}g[@class='node-class']")
    visibilities = [text.text for text in group.iter(f"{SVG_NS}text") if text.text in ("- ", "+ ", "# ", "~ ")]
    assert visibilities == ["- "]
    labels = [text.text for text in group.iter(f"{SVG_NS}text") if text.text and "Amber" in text.text]
    assert labels == ["Amber [..1]"]


def _message(**overrides) -> NativeSequenceMessage:
    fields = dict(
        connector_id=3,
        name="Ping",
        source_object_id=1,
        target_object_id=2,
        start_x=100,
        start_y=-100,
        end_x=200,
        end_y=-100,
    )
    fields.update(overrides)
    return NativeSequenceMessage(**fields)


def _rendered_path(message: NativeSequenceMessage, style=None) -> ET.Element:
    root = ET.Element("g")
    _render_sequence_message(root, message, {}, style or NativeDiagramStyleConfig(ea_detail_nodes=True))
    return root.find(".//path")


@pytest.mark.parametrize("call_type", ["Asynchronous", "asynchronous", " ASYNCHRONOUS ", "Asynchronous "])
def test_asynchronous_non_return_uses_open_arrow_and_stays_solid(call_type):
    path = _rendered_path(_message(call_type=call_type))
    assert path.get("marker-end") == "url(#arrow-open)"
    assert path.get("stroke-dasharray") is None


@pytest.mark.parametrize("call_type", ["Asynchronous", " ASYNCHRONOUS "])
def test_asynchronous_self_loop_uses_open_arrow(call_type):
    path = _rendered_path(_message(call_type=call_type, source_object_id=1, target_object_id=1, end_x=100, end_y=-115))
    assert path.get("marker-end") == "url(#arrow-open)"
    assert path.get("stroke-dasharray") is None


@pytest.mark.parametrize("call_type", ["Synchronous", "Create", None, ""])
def test_default_non_return_message_keeps_filled_arrow(call_type):
    path = _rendered_path(_message(call_type=call_type))
    assert path.get("marker-end") == "url(#arrow-sequence)"
    assert path.get("stroke-dasharray") is None


@pytest.mark.parametrize("self_loop", [False, True])
def test_return_flag_takes_precedence_over_asynchronous_call_type(self_loop):
    path = _rendered_path(_message(call_type="Asynchronous", is_return=True, target_object_id=1 if self_loop else 2))
    assert path.get("marker-end") == "url(#arrow-sequence-return)"
    assert path.get("stroke-dasharray") == "6,3"


def test_reply_call_type_still_renders_as_return():
    path = _rendered_path(_message(call_type=" Reply "))
    assert path.get("marker-end") == "url(#arrow-sequence-return)"
    assert path.get("stroke-dasharray") == "6,3"


def test_generic_style_is_unaffected_by_call_type():
    style = NativeDiagramStyleConfig(ea_detail_nodes=False)
    for call_type in ("Asynchronous", "Synchronous", None):
        path = _rendered_path(_message(call_type=call_type), style=style)
        assert path.get("marker-end") == "url(#arrow-open)"
        assert path.get("stroke-dasharray") is None


def test_render_svg_sequence_integration_includes_open_arrowhead():
    diagram = NativeDiagram(
        diagram_id=12,
        name="Async",
        diagram_type="Sequence",
        canvas_width=500,
        canvas_height=400,
        sequence_messages=[
            _message(seq_no=1, call_type="Asynchronous"),
            _message(connector_id=4, seq_no=2, name="Pong", call_type="Asynchronous", is_return=True),
            _message(connector_id=5, seq_no=3, name="Call", call_type="Synchronous"),
        ],
    )
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    groups = {group.get("data-seq"): group for group in root.findall(f".//{SVG_NS}g[@class='seq-message']")}
    assert groups["1"].find(f"{SVG_NS}path").get("marker-end") == "url(#arrow-open)"
    assert groups["1"].find(f"{SVG_NS}path").get("stroke-dasharray") is None
    reply = groups["2"].find(f"{SVG_NS}path")
    assert reply.get("marker-end") == "url(#arrow-sequence-return)"
    assert reply.get("stroke-dasharray") == "6,3"
    assert groups["3"].find(f"{SVG_NS}path").get("marker-end") == "url(#arrow-sequence)"
    assert root.find(f".//{SVG_NS}marker[@id='arrow-open']") is not None
