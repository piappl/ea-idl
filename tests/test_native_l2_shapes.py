"""EA operational-view symbols retain placement colours and stored bounds."""

from xml.etree import ElementTree as ET

import pytest

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import NativeDiagram, NativeDiagramNode, NativeObjectStyle
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"
EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)


def node(object_type="Class", stereotype="OperationalArchitecture", **updates):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=updates.pop("name", "Architecture"),
        object_type=object_type,
        stereotype=stereotype,
        rect_left=updates.pop("rect_left", 20),
        rect_top=updates.pop("rect_top", -30),
        rect_right=updates.pop("rect_right", 420),
        rect_bottom=updates.pop("rect_bottom", -330),
        style=updates.pop("style", NativeObjectStyle()),
        **updates,
    )


def render(nodes, style=EA_STYLE, **updates):
    diagram = NativeDiagram(
        diagram_id=1,
        name="Operational view",
        diagram_type=updates.pop("diagram_type", "Custom"),
        canvas_width=700,
        canvas_height=500,
        nodes=nodes,
        **updates,
    )
    before = diagram.model_dump()
    root = ET.fromstring(render_svg(diagram, style=style))
    assert diagram.model_dump() == before
    return root


def group(root, object_id=1):
    return root.find(f".//{NS}g[@data-object-id='{object_id}']")


def body(root):
    return next(rect for rect in group(root).findall(NS + "rect") if rect.get("class") != "ea-node-shadow")


@pytest.mark.parametrize(
    "object_type,stereotype,colour",
    [
        ("Class", "OperationalArchitecture", "66b2e4"),
        ("Part", "OperationalRole", "c8e1fa"),
        ("StateMachine", "OperationalStateDescription", "66b2e4"),
    ],
)
def test_profile_fallback_and_explicit_colour_precedence(object_type, stereotype, colour):
    item = node(object_type, stereotype)
    assert body(render([item])).get("fill") == f"url(#ea-fill-{colour})"
    configured = EA_STYLE.model_copy(update={"stereotype_bg_colors": {stereotype: "#112233"}})
    assert body(render([item], configured)).get("fill") == "url(#ea-fill-112233)"
    global_fill = item.model_copy(update={"default_background_color": 0xFFFFFF})
    assert body(render([global_fill], configured)).get("fill") == "#ffffff"
    placement = global_fill.model_copy(update={"style": NativeObjectStyle(background_color=0x030201)})
    assert body(render([placement], configured)).get("fill") == "url(#ea-fill-010203)"
    no_ea = configured.model_copy(update={"respect_ea_colors": False})
    assert body(render([placement], no_ea)).get("fill") == "#112233"


@pytest.mark.parametrize("stereotype", ["OperationalArchitecture", "OperationalPerformer"])
@pytest.mark.parametrize("hidden,divider_y", [(False, 67), (True, 54)])
def test_divider_requires_a_displayed_child(stereotype, hidden, divider_y):
    outer = node(stereotype=stereotype)
    child = node("Part", "OperationalRole", object_id=2, rect_left=60, rect_right=220, rect_top=-100, rect_bottom=-180)
    root = render([outer, child], hide_element_stereotypes=hidden)
    divider = group(root).find(NS + "line")
    assert divider is not None
    assert float(divider.get("y1")) == float(divider.get("y2")) == divider_y
    assert {key: float(body(root).get(key)) for key in ("x", "y", "width", "height")} == {
        "x": 20,
        "y": 30,
        "width": 400,
        "height": 300,
    }
    assert group(render([outer])).find(NS + "line") is None
    outside = child.model_copy(update={"rect_left": 500, "rect_right": 600})
    assert group(render([outer, outside])).find(NS + "line") is None
    ordinary = outer.model_copy(update={"stereotype": None})
    assert group(render([ordinary, child])).find(NS + "line") is None


@pytest.mark.parametrize(
    "stereotype,colour",
    [
        (None, "#ffffff"),
        ("OperationalStateDescription", "url(#ea-fill-66b2e4)"),
        ("ResourceStateDescription", "url(#ea-fill-ef7d00)"),
    ],
)
def test_non_statechart_state_machine_symbol(stereotype, colour):
    item = node("StateMachine", stereotype, rect_right=200, rect_bottom=-130)
    root = render([item])
    rectangle = body(root)
    assert rectangle.get("rx") == "20"
    assert rectangle.get("fill") == colour
    assert float(rectangle.get("width")) == 180
    assert float(rectangle.get("height")) == 100
    assert group(root).find(f"{NS}rect[@class='ea-node-shadow']") is None
    icon = group(root).find(f"{NS}g[@class='ea-state-machine-icon']")
    assert len(icon.findall(NS + "ellipse")) == 2
    assert len(icon.findall(NS + "line")) == 1
    hidden = item.model_copy(update={"style": NativeObjectStyle(hide_icon=True)})
    assert group(render([hidden])).find(f"{NS}g[@class='ea-state-machine-icon']") is None
    frame = group(render([item], diagram_type="Statechart"))
    assert frame.find(NS + "polygon") is not None
    assert all(rect.get("rx") is None for rect in frame.findall(NS + "rect"))
    assert frame.find(f"{NS}g[@class='ea-state-machine-icon']") is None


@pytest.mark.parametrize(
    "classifier,multiplicity,expected",
    [
        ("Operational Planning", "1", "SMC: Operational Planning[1]"),
        (None, "1..*", "SMC[1..*]"),
        ("Operator", None, "SMC: Operator"),
        (None, None, "SMC"),
    ],
)
def test_operational_role_label_uses_classifier_and_raw_multiplicity(classifier, multiplicity, expected):
    item = node(
        "Part",
        "OperationalRole",
        name="SMC",
        classifier_name=classifier,
        multiplicity=multiplicity,
        display_context="L2",
    )
    labels = [label.text for label in group(render([item], hide_element_stereotypes=True)).findall(NS + "text")]
    assert labels == [expected]


def test_role_wrapping_preserves_text_and_resource_role_presentation():
    item = node(
        "Part",
        "OperationalRole",
        name="Vehicle C2",
        classifier_name="UXV Mission C2",
        multiplicity="1..*",
        rect_right=130,
    )
    labels = [label.text for label in group(render([item], hide_element_stereotypes=True)).findall(NS + "text")]
    assert len(labels) > 1
    assert " ".join(labels) == "Vehicle C2: UXV Mission C2[1..*]"
    resource = item.model_copy(update={"stereotype": "ResourceRole", "rect_right": 420})
    assert [label.text for label in group(render([resource], hide_element_stereotypes=True)).findall(NS + "text")] == [
        "Vehicle C2 / UXV Mission C2"
    ]
    generic = item.model_copy(update={"stereotype": None, "rect_right": 420})
    assert [label.text for label in group(render([generic])).findall(NS + "text")] == ["Vehicle C2 / UXV Mission C2"]
    default_root = render([item], NativeDiagramStyleConfig())
    assert all(":" not in (label.text or "") for label in group(default_root).findall(NS + "text"))
