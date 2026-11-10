"""KD-29 regression: EA-saved Sequence diagrams render note bodies regular and
dashed lifelines in EA's measured grey dash.

EA exports sequence-note bodies at regular weight even when t_object.Note
stores inline ``<b>`` markup (e.g. diagram 599's 'result: <b>false
</b>(outside)') and even when the placement carries bold styling; only the
notes on Sequence diagrams are affected — a bold note on any other diagram
kind must still render bold.  The dashed vertical lifeline, meanwhile, is a
dash measured off the EA export rasters (810/812/599): rgb(154,132,132) with a
12 px raster dash period (~1.373x harness raster scale → SVG units "6,3"), not
the generic head-box border stroke at "6,4".
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import NativeDiagram, NativeDiagramNode, NativeObjectStyle
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=True)

NOTE_MARKUP_TEXT = "contact-002 → S_WITHIN = <b>true</b>"
NOTE_BOLD_RESULT_TEXT = "result: <b>false </b>(outside)"


def make_node(name=None, object_type="Note", object_id=1, note_text=None, style=None, **rect):
    return NativeDiagramNode(
        object_id=object_id,
        name=name,
        object_type=object_type,
        rect_left=rect.get("rect_left", 100),
        rect_top=rect.get("rect_top", -300),
        rect_right=rect.get("rect_right", 360),
        rect_bottom=rect.get("rect_bottom", -340),
        note_text=note_text,
        style=style or NativeObjectStyle(),
    )


def make_lifeline(name, object_id, left):
    return make_node(
        name=name,
        object_type="Sequence",
        object_id=object_id,
        rect_left=left,
        rect_top=-40,
        rect_right=left + 160,
        rect_bottom=-640,
    )


def make_diagram(diagram_type, nodes, **updates):
    return NativeDiagram(
        diagram_id=1,
        name="Diagram",
        diagram_type=diagram_type,
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        **updates,
    )


def sequence_diagram():
    return make_diagram(
        "Sequence",
        [
            make_lifeline("World Model", 11, 120),
            make_lifeline("tpl-investigate", 12, 520),
            make_note_pair()[0],
            make_note_pair()[1],
        ],
    )


def make_note_pair():
    markup_note = make_note(
        object_id=21,
        note_text=NOTE_MARKUP_TEXT,
        rect_top=-300,
        rect_bottom=-330,
    )
    bold_note = make_note(
        object_id=22,
        note_text=NOTE_BOLD_RESULT_TEXT,
        rect_top=-420,
        rect_bottom=-450,
        style=NativeObjectStyle(bold=True),
    )
    return markup_note, bold_note


def make_note(object_id, note_text, rect_top, rect_bottom, style=None):
    return NativeDiagramNode(
        object_id=object_id,
        name="",
        object_type="Note",
        rect_left=240,
        rect_top=rect_top,
        rect_right=560,
        rect_bottom=rect_bottom,
        note_text=note_text,
        style=style or NativeObjectStyle(),
    )


def render(root_element_id, diagram):
    return ET.fromstring(render_svg(diagram, style=EA_STYLE))


def note_group(root, object_id):
    notes = root.find(f".//{NS}g[@id='notes']")
    assert notes is not None, "sequence notes group missing"
    note = next(
        (el for el in notes.iter(NS + "g") if el.get("data-object-id") == str(object_id)),
        None,
    )
    assert note is not None, f"note {object_id} missing from the notes group"
    return note


def test_sequence_note_inline_bold_markup_renders_regular():
    root = render("notes", sequence_diagram())
    note = note_group(root, 21)
    painted = "".join("".join(el.itertext()) for el in note.iter(NS + "text"))
    assert "S_WITHIN" in painted and "true" in painted
    assert not any(
        el.get("font-weight") == "bold" for el in note.iter() if el.tag in (NS + "text", NS + "tspan")
    ), "inline <b> markup leaked bold into a sequence note body"


def test_sequence_note_bold_styled_body_renders_regular():
    root = render("notes", sequence_diagram())
    note = note_group(root, 22)
    painted = "".join("".join(el.itertext()) for el in note.iter(NS + "text"))
    assert "result" in painted and "outside" in painted
    assert not any(
        el.get("font-weight") == "bold" for el in note.iter() if el.tag in (NS + "text", NS + "tspan")
    ), "node.style.bold leaked into a sequence note body"


def test_non_sequence_bold_note_still_renders_bold():
    bold_note = make_note(
        object_id=22,
        note_text=NOTE_BOLD_RESULT_TEXT,
        rect_top=-420,
        rect_bottom=-450,
        style=NativeObjectStyle(bold=True),
    )
    class_diagram = make_diagram("Class", [make_node(name="Guard", object_type="Class", object_id=9), bold_note])
    root = render("notes", class_diagram)
    note = next(el for el in root.iter(NS + "g") if el.get("class") == "node-note" and el.get("data-object-id") == "22")
    assert any(
        el.get("font-weight") == "bold" for el in note.iter() if el.tag in (NS + "text", NS + "tspan")
    ), "KD-29 over-suppressed: a bold note outside Sequence lost its bold"
    assert any(
        el.tag == NS + "tspan" and el.get("font-weight") == "bold" for el in note.iter()
    ), "the inline <b> run must still carry bold on non-Sequence diagrams"


def test_lifeline_dash_uses_measured_ea_grey_dash():
    root = render("lifelines", sequence_diagram())
    line = root.find(f".//{NS}g[@class='lifeline']/{NS}line")
    assert line is not None, "lifeline dashed line missing"
    assert line.get("stroke-dasharray") == "6,3"
    assert line.get("stroke") == "rgb(154,132,132)"
    assert line.get("stroke") != "#9a8484"
    # The head-box border must keep the border colour untouched.
    lifeline_group = root.find(f".//{NS}g[@class='lifeline']")
    head_rect = next(rect for rect in lifeline_group.findall(NS + "rect") if rect.get("stroke") not in (None, "none"))
    assert head_rect.get("stroke") == "#9a8484"
