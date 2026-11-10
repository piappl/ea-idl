"""KD-11 regression: StateFlow trigger labels fall back to the connector name.

Synthetic realistic models built with eaedit store state-machine triggers in
``t_connector.Name`` (carried as ``conn.name``), not in PDATA1
(``conn.transition_event``).  The renderer must label those transitions, while
a stored PDATA1 event keeps precedence and other connector types keep their
existing label paths untouched.
"""

from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLabelPosition,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import (
    render_svg,
)

NS = "{http://www.w3.org/2000/svg}"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)


def make_node(name="", object_type="State", left=0, top=0, right=100, bottom=-40, **updates):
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


def make_diagram(nodes, connectors=(), diagram_type="Statechart"):
    return NativeDiagram(
        diagram_id=1,
        name="Diagram",
        diagram_type=diagram_type,
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        connectors=list(connectors),
        sequence_messages=[],
    )


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


def text_texts(root):
    return [text.text for text in root.iter(NS + "text")]


def state_pair():
    src = make_node("A", "State", object_id=1)
    tgt = make_node("B", "State", left=300, top=0, right=400, bottom=-40, object_id=2)
    return src, tgt


def stateflow(geometry=None, **updates):
    src, tgt = state_pair()
    conn = NativeDiagramConnector(
        connector_id=9,
        connector_type="StateFlow",
        source_object_id=1,
        target_object_id=2,
        style=NativeLinkStyle(),
        geometry=geometry or NativeLinkGeometry(),
        **updates,
    )
    return make_diagram([src, tgt], [conn])


class TestNameTriggerFallback:
    def test_name_only_stateflow_emits_trigger_label(self):
        """KD-11: trigger stored in t_connector.Name renders as a caption."""
        root = render(stateflow(transition_event=None, name="TaskStateEnum.PENDING"))
        assert "TaskStateEnum.PENDING" in text_texts(root)

    def test_event_takes_precedence_over_name(self):
        root = render(stateflow(transition_event="go", name="fallback"))
        texts = text_texts(root)
        assert "go" in texts
        assert "fallback" not in texts

    def test_multiple_name_triggers_all_render(self):
        src, tgt = state_pair()
        connectors = [
            NativeDiagramConnector(
                connector_id=10 + index,
                connector_type="StateFlow",
                source_object_id=1,
                target_object_id=2,
                name=trigger,
                style=NativeLinkStyle(),
                geometry=NativeLinkGeometry(),
            )
            for index, trigger in enumerate(
                ("TaskAdminActionEnum.PUSH TaskAdminActionEnum.PULL", "TaskAdminActionEnum.CANCEL")
            )
        ]
        root = render(make_diagram([src, tgt], connectors))
        texts = text_texts(root)
        for trigger in ("TaskAdminActionEnum.PUSH TaskAdminActionEnum.PULL", "TaskAdminActionEnum.CANCEL"):
            assert texts.count(trigger) == 1

    def test_unlabelled_stateflow_emits_no_transition_caption(self):
        root = render(stateflow(transition_event=None, name=None))
        texts = text_texts(root)
        assert not [text for text in texts if text and "Task" in text]
        # Only the two state-name captions, no extra transition label.
        assert texts.count("A") == 1
        assert texts.count("B") == 1


class TestOtherConnectorLabelsUnaffected:
    def test_association_name_renders_once_via_own_path(self):
        src, tgt = state_pair()
        conn = NativeDiagramConnector(
            connector_id=31,
            connector_type="Association",
            source_object_id=1,
            target_object_id=2,
            name="associationName",
            style=NativeLinkStyle(),
            geometry=NativeLinkGeometry(labels={"LMT": NativeLabelPosition(ox=0, oy=0)}),
        )
        root = render(make_diagram([src, tgt], [conn]))
        assert text_texts(root).count("associationName") == 1

    def test_stateflow_name_does_not_leak_into_association(self):
        src, tgt = state_pair()
        association = NativeDiagramConnector(
            connector_id=31,
            connector_type="Association",
            source_object_id=1,
            target_object_id=2,
            name="associationName",
            style=NativeLinkStyle(),
            geometry=NativeLinkGeometry(labels={"LMT": NativeLabelPosition(ox=0, oy=0)}),
        )
        stateflow_conn = NativeDiagramConnector(
            connector_id=9,
            connector_type="StateFlow",
            source_object_id=1,
            target_object_id=2,
            name="TaskStateEnum.PENDING",
            style=NativeLinkStyle(),
            geometry=NativeLinkGeometry(),
        )
        root = render(make_diagram([src, tgt], [association, stateflow_conn]))
        texts = text_texts(root)
        assert texts.count("associationName") == 1
        assert texts.count("TaskStateEnum.PENDING") == 1
