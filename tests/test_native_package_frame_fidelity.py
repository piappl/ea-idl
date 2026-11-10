"""KD-23: package frames paint behind their contents, expanded bodies do not
bury sibling title bars.

Synthetic NativeDiagram fixtures only: no extractor, database or reference
model dependencies.  EA rectangle coordinates (SVG y = -EA y); every diagram
runs the auto-expand prepass via ea_detail_nodes, so a package with a long
contents list grows downward past its stored bottom edge.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramNode,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"
DETAIL = NativeDiagramStyleConfig(ea_detail_nodes=True)


def package(object_id, name, left, top, right, bottom, contents=()):
    return NativeDiagramNode(
        object_id=object_id,
        name=name,
        object_type="Package",
        rect_left=left,
        rect_top=-top,
        rect_right=right,
        rect_bottom=-bottom,
        package_contents=[(label, "Class") for label in contents],
        style=NativeObjectStyle(),
    )


def render(nodes):
    svg = render_svg(
        NativeDiagram(
            diagram_id=1,
            name="frames",
            diagram_type="Package",
            canvas_width=1200,
            canvas_height=1200,
            nodes=list(nodes),
            connectors=[],
        ),
        style=DETAIL,
    )
    root = ET.fromstring(svg)
    rank = {id(el): i for i, el in enumerate(root.iter())}
    groups = {
        int(el.get("data-object-id")): el
        for el in root.iter(NS + "g")
        if (el.get("class") or "").startswith("node-") and el.get("data-object-id")
    }
    return root, rank, groups


def first_text_rank(rank, group):
    title = next(t for t in group.iter(NS + "text") if (t.text or "").strip())
    return rank[id(title)]


def body_rect(group):
    # The package body rect is the widest opaque rect in the group.
    rects = [r for r in group.iter(NS + "rect") if r.get("fill") not in (None, "none")]
    return max(rects, key=lambda r: float(r.get("width")) * float(r.get("height")))


def test_parent_package_painted_before_child_grown_past_its_stored_bottom():
    # Parent P: EA (100,-100)-(500,-500) -> SVG y 100..500, two contents keep
    # it unexpanded.  Child C: EA (150,-150)-(400,-300) fits the stored frame,
    # but its 21-item contents list expands it to y 150..516, past the parent
    # bottom edge: the stored geometry must still classify P as a container.
    parent = package(10, "PARENT", 100, 100, 500, 500, contents=("ChildA", "ChildB"))
    child = package(11, "CHILD", 150, 150, 400, 300, contents=tuple(f"c{i}" for i in range(21)))
    _, rank, groups = render([child, parent])
    assert rank[id(groups[10])] < rank[id(groups[11])]


def test_expanded_body_painted_before_sibling_title_it_covers():
    # Sibling B is wider than A, so containment never classifies A as its
    # container; B leads the document order.  A's 10-item contents list grows
    # its body from y 100..160 to y 100..290, over B's stored title band
    # (y 200..237), so A must still paint before B's title text.
    wider = package(21, "B", 80, 200, 320, 260, contents=("only",))
    coverer = package(20, "A", 100, 100, 300, 160, contents=tuple(f"a{i}" for i in range(10)))
    _, rank, groups = render([wider, coverer])
    assert rank[id(groups[20])] < first_text_rank(rank, groups[21])
    assert rank[id(body_rect(groups[20]))] < first_text_rank(rank, groups[21])


def class_card(object_id, name, left, top, right, bottom, attribute_count=0):
    return NativeDiagramNode(
        object_id=object_id,
        name=name,
        object_type="Class",
        rect_left=left,
        rect_top=-top,
        rect_right=right,
        rect_bottom=-bottom,
        attributes=[NativeDiagramAttribute(name=f"attr{i}", type="string") for i in range(attribute_count)],
        style=NativeObjectStyle(),
    )


def test_expanded_class_card_keeps_document_order_over_covered_sibling():
    # Same swallow layout as the package-frame test above, but the coverer is
    # an ordinary Class card whose attribute compartment auto-expands over the
    # neighbour's title band.  The paint-order rule is scoped to composite
    # frames, so the stored document order (NEIGHBOUR first) must stand.
    neighbour = class_card(41, "NEIGHBOUR", 80, 200, 320, 260)
    coverer = class_card(40, "COVERER", 100, 100, 300, 160, attribute_count=25)
    _, rank, groups = render([neighbour, coverer])
    body = body_rect(groups[40])
    # The prepass really did grow the card down over the neighbour's box, so
    # only the frame-type scoping can be keeping the order here.
    assert float(body.get("y")) + float(body.get("height")) >= 260
    assert rank[id(groups[41])] < rank[id(groups[40])]


def test_unexpanded_non_overlapping_nodes_keep_document_order():
    first = package(30, "FIRST", 100, 100, 300, 200, contents=("one", "two"))
    second = package(31, "SECOND", 400, 100, 600, 200, contents=("one", "two"))
    _, rank, groups = render([first, second])
    # groups is built by document-order iteration; ranks pin the assertion.
    assert list(groups) == [30, 31]
    assert rank[id(groups[30])] < rank[id(groups[31])]
