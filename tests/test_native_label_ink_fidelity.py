"""KD-27 regression: EA inks node label text black, not grey.

Reference pixels on the MIP example diagrams show rgb(0, 0, 0) for node
name and stereotype-chip ink under ``respect_ea_colors``.  The renderer
used a hardcoded ``#595959`` fallback; it must now emit ``#000000`` for
the label sites while leaving note bodies, the non-EA palette branch and
saved model font colours untouched.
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

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)
RESPECTLESS_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=False)


def cref(red: int, green: int, blue: int) -> int:
    """Windows COLORREF (0x00BBGGRR) for an RGB triple."""
    return red | (green << 8) | (blue << 16)


def make_node(name="Message", object_type="Class", left=0, top=0, right=160, bottom=-90, **updates):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=object_type,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=updates.pop("style", NativeObjectStyle()),
        **updates,
    )


def make_diagram(nodes, connectors=(), sequence_messages=(), name="Diagram", **updates):
    return NativeDiagram(
        diagram_id=1,
        name=name,
        diagram_type=updates.pop("diagram_type", "Class"),
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        connectors=list(connectors),
        sequence_messages=list(sequence_messages),
        **updates,
    )


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


class TestEaLabelInkIsBlack:
    def test_class_card_stereotype_chip_and_name_are_black(self):
        node = make_node(name="Vehicle", stereotype="ResourceArtifact")
        root = render(make_diagram([node]))
        texts = root.findall(f".//{NS}g[@class='node-class']/{NS}text")
        by_text = {text.text: text for text in texts}
        assert by_text["«ResourceArtifact»"].get("fill") == "#000000"
        name = by_text["Vehicle"]
        assert name.get("fill") == "#000000"
        assert name.get("font-weight") == "bold"

    def test_package_name_is_black(self):
        node = make_node(name="MIP", object_type="Package")
        root = render(make_diagram([node]))
        texts = root.findall(f".//{NS}g[@class='node-package']/{NS}text")
        assert {text.text for text in texts} == {"MIP"}
        assert all(text.get("fill") == "#000000" for text in texts)

    def test_lifeline_name_is_black(self):
        lifeline = make_node(name="sensor", object_type="Part", left=0, right=100, top=0, bottom=-300)
        root = render(make_diagram([lifeline], diagram_type="Sequence"))
        texts = root.findall(f".//{NS}g[@class='lifeline']/{NS}text")
        assert {text.text for text in texts} == {"sensor"}
        assert all(text.get("fill") == "#000000" for text in texts)

    def test_saved_model_font_colour_still_overrides_black(self):
        node = make_node(name="Vehicle", stereotype="ResourceArtifact", default_font_color=cref(12, 34, 56))
        root = render(make_diagram([node]))
        texts = root.findall(f".//{NS}g[@class='node-class']/{NS}text")
        assert {text.text for text in texts} == {"«ResourceArtifact»", "Vehicle"}
        assert all(text.get("fill") == "#0c2238" for text in texts)


class TestNonEaBranchIsUntouched:
    def test_class_card_header_keeps_the_theme_palette(self):
        node = make_node(name="Vehicle", stereotype="ResourceArtifact")
        root = render(make_diagram([node]), style=RESPECTLESS_STYLE)
        texts = root.findall(f".//{NS}g[@class='node-class']/{NS}text")
        assert texts and all(text.get("fill") == RESPECTLESS_STYLE.node_border_color for text in texts)
        assert RESPECTLESS_STYLE.node_border_color != "#000000"

    def test_package_name_keeps_the_theme_palette(self):
        node = make_node(name="MIP", object_type="Package")
        root = render(make_diagram([node]), style=RESPECTLESS_STYLE)
        texts = root.findall(f".//{NS}g[@class='node-package']/{NS}text")
        assert texts and all(text.get("fill") == RESPECTLESS_STYLE.node_border_color for text in texts)

    def test_lifeline_name_keeps_the_header_palette(self):
        lifeline = make_node(name="sensor", object_type="Part", left=0, right=100, top=0, bottom=-300)
        root = render(make_diagram([lifeline], diagram_type="Sequence"), style=RESPECTLESS_STYLE)
        texts = root.findall(f".//{NS}g[@class='lifeline']/{NS}text")
        assert texts and all(text.get("fill") == RESPECTLESS_STYLE.node_header_text_color for text in texts)
        assert RESPECTLESS_STYLE.node_header_text_color != "#000000"


class TestNoteBodyInkUnchanged:
    def test_note_body_keeps_the_note_text_colour(self):
        node = make_node(name="Example", object_type="Note", note_text="First paragraph.", right=300, bottom=-200)
        root = render(make_diagram([node]))
        labels = root.findall(f".//{NS}g[@class='node-note']/{NS}text")
        assert [label.text for label in labels] == ["First paragraph."]
        assert labels[0].get("fill") == EA_STYLE.note_text_color
        assert labels[0].get("fill") != "#000000"
