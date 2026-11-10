"""KD-28/KD-30 regression: EA corner labels right-align at the card corner and
over-wide note tokens force-wrap instead of clipping.

KD-28: a compound GenLinks value (``sequence<...>``) and a generalization
parent name render as italic corner labels anchored ``end`` at
``rect.x + rect.width - 8`` (top-right), not centred at the top edge.

KD-30: force-breaking of over-wide tokens is deliberately scoped to note
bodies — a rendered note body hard-splits such tokens into measured-width
chunks and never spills horizontally out of its note box, while
``_wrap_measured_text`` keeps an over-wide token whole because EA clips (not
wraps) header/attribute text.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramNode,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import _wrap_measured_text, render_svg
from eaidl.native_font_metrics import text_width

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)

TOLERANCE = 2.0

LONG_PATH_TOKEN = "docs/change_proposals/sd3/20250711_expansion_of_constraints_entity.md):"


def make_node(name="Card", object_type="Class", left=100, top=-160, right=300, bottom=-300, **updates):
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


def render(nodes):
    diagram = NativeDiagram(
        diagram_id=1,
        name="KD2830",
        diagram_type="Class",
        canvas_width=1000,
        canvas_height=800,
        nodes=nodes,
    )
    return ET.fromstring(render_svg(diagram, style=EA_STYLE))


def node_group(root, object_id):
    group = root.find(f".//{NS}g[@data-object-id='{object_id}']")
    assert group is not None, f"node group {object_id} missing"
    return group


def body_rect(group):
    rects = [
        r for r in group.findall(f"{NS}rect") if float(r.get("width", 0)) > 0 and r.get("class") != "ea-node-shadow"
    ]
    assert rects, "node group has no body rect"
    return max(rects, key=lambda r: float(r.get("width", 0)) * float(r.get("height", 0)))


def find_text(group, text):
    for element in group.iter(f"{NS}text"):
        if element.text == text:
            return element
    raise AssertionError(f"text {text!r} missing")


def text_extent(element):
    raw = element.text or ""
    for child in element:
        if child.tag == f"{NS}tspan":
            raw += child.text or ""
    size = float(element.get("font-size") or 10)
    bold = (element.get("font-weight") or "").lower() == "bold"
    x = float(element.get("x", "0"))
    width = text_width(raw, size, bold)
    anchor = element.get("text-anchor", "start")
    if anchor == "end":
        return x - width, x
    if anchor == "middle":
        return x - width / 2, x + width / 2
    return x, x + width


class TestKD28CornerLabels:
    """KD-28: compound GenLinks and parent-name labels sit at the top-right."""

    def test_compound_genlink_annotation_is_top_right_corner_label(self):
        node = make_node(genlink_parent="sequence<ScalarExpression>")
        root = render([node])
        group = node_group(root, node.object_id)
        annotation = find_text(group, "sequence<ScalarExpression>")
        rect = body_rect(group)
        assert annotation.get("text-anchor") == "end"
        assert float(annotation.get("x")) == float(rect.get("x")) + float(rect.get("width")) - 8

    def test_parent_name_is_top_right_corner_label(self):
        node = make_node(name="Derived", parent_name="SomeBase")
        root = render([node])
        group = node_group(root, node.object_id)
        parent_label = find_text(group, "SomeBase")
        rect = body_rect(group)
        assert parent_label.get("text-anchor") == "end"
        assert float(parent_label.get("x")) == float(rect.get("x")) + float(rect.get("width")) - 8

    def test_corner_labels_sit_above_the_name(self):
        node = make_node(name="Derived", parent_name="SomeBase", genlink_parent="sequence<ScalarExpression>")
        root = render([node])
        group = node_group(root, node.object_id)
        annotation = find_text(group, "sequence<ScalarExpression>")
        parent_label = find_text(group, "SomeBase")
        name = find_text(group, "Derived")
        assert float(annotation.get("y")) < float(name.get("y"))
        assert float(parent_label.get("y")) < float(name.get("y"))
        assert annotation.get("x") == parent_label.get("x")


class TestKD30ForceWrap:
    """KD-30: force-break is scoped to note bodies, not to ``_wrap_measured_text``."""

    def test_over_wide_token_stays_whole_on_its_own_line(self):
        # Pre-KD-30 contract for the header/attribute path: EA clips rather
        # than wraps, so the wrapper must not invent break points.
        max_width = 180.0
        lines = _wrap_measured_text(LONG_PATH_TOKEN, max_width, 10)
        assert lines == [LONG_PATH_TOKEN]

    def test_note_body_force_breaks_the_over_wide_token(self):
        raw = f"SD3 expansion ({LONG_PATH_TOKEN} ConstraintValue and ConstraintSpecialization"
        note = make_node(
            name="note",
            object_type="Note",
            left=40,
            top=-320,
            right=260,
            bottom=-200,
            note_text=raw,
        )
        root = render([note])
        group = node_group(root, note.object_id)
        available = (note.rect_right - note.rect_left) - 10
        lines = []
        for element in group.iter(f"{NS}text"):
            raw_text = element.text or ""
            for child in element:
                if child.tag == f"{NS}tspan":
                    raw_text += child.text or ""
            size = float(element.get("font-size") or 10)
            bold = (element.get("font-weight") or "").lower() == "bold"
            assert text_width(raw_text, size, bold) <= available + 1e-9, f"line {raw_text!r} exceeds note wrap width"
            lines.append(raw_text)
        assert len(lines) > 1
        assert not any(LONG_PATH_TOKEN in line for line in lines), "token was not force-split"
        assert LONG_PATH_TOKEN in "".join(lines).replace(" ", "")


class TestKD30NoteContainment:
    """KD-30: rendered note text always fits horizontally inside the note box."""

    def test_note_with_over_wide_path_token_stays_in_its_box(self):
        raw = f"SD3 expansion ({LONG_PATH_TOKEN} ConstraintValue and ConstraintSpecialization"
        note = make_node(
            name="note",
            object_type="Note",
            left=40,
            top=-320,
            right=260,
            bottom=-200,
            note_text=raw,
        )
        root = render([note])
        group = node_group(root, note.object_id)
        polygon = group.find(f"{NS}polygon")
        assert polygon is not None, "note box polygon missing"
        coords = [tuple(map(float, p.split(","))) for p in polygon.get("points", "").split()]
        left = min(c[0] for c in coords)
        right = max(c[0] for c in coords)
        drawn = 0
        for element in group.iter(f"{NS}text"):
            extent = text_extent(element)
            if extent is None:
                continue
            drawn += 1
            assert extent[0] >= left - TOLERANCE, f"text {element.text!r} spills left: {extent}"
            assert extent[1] <= right + TOLERANCE, f"text {element.text!r} spills right: {extent}"
        assert drawn > 1
