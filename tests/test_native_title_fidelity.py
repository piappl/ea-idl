"""KD-10 regression: EA titles the page-frame tab "<type-keyword> <name>".

Reference rasters show the tab of a view-id-less, P/L-prefix-less diagram
carries the diagram-type keyword: "class glossary" (4817 id 501),
"custom Start" (MIP 222), "class MultiPoint" (MIP 244).  Diagrams with a
view-id keep rendering "<view_id> <name>" and other diagram types keep
their bare name.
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


def make_diagram(name, diagram_type, view_id=None):
    return NativeDiagram(
        diagram_id=1,
        name=name,
        diagram_type=diagram_type,
        view_id=view_id,
        canvas_width=1000,
        canvas_height=800,
        nodes=[make_node()],
    )


def tab_text(diagram):
    root = ET.fromstring(render_svg(diagram, style=EA_STYLE))
    frame = root.find(f".//{NS}g[@id='ea-page-frame']")
    assert frame is not None
    return frame.find(f"{NS}text").text


class TestDiagramTabTitleKeyword:
    def test_logical_diagram_tab_gets_class_keyword(self):
        assert tab_text(make_diagram("glossary", "Logical")) == "class glossary"

    def test_custom_diagram_tab_gets_custom_keyword(self):
        assert tab_text(make_diagram("Start", "Custom")) == "custom Start"

    def test_view_id_wins_over_custom_keyword(self):
        diagram = make_diagram("position line area volume", "Custom", view_id="L7")
        assert tab_text(diagram) == "L7 position line area volume"

    def test_view_id_wins_for_prefixed_4817_name(self):
        diagram = make_diagram("A1 : STANAG 4817 : Meta-Data Definitions", "Logical", view_id="A1")
        text = tab_text(diagram)
        assert text.startswith("A1 ")
        assert "class " not in text

    def test_unmapped_diagram_type_keeps_bare_name(self):
        assert tab_text(make_diagram("Flow", "Sequence")) == "Flow"

    def test_p_prefix_wins_over_keyword(self):
        text = tab_text(make_diagram("P37 : Foo", "Logical"))
        assert not text.startswith("class ")
        assert text == "P37 P37 : Foo"
