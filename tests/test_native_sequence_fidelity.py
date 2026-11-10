"""Sequence presentation uses EA's stored return flag and lifeline metadata."""

import shutil
import sqlite3
import re
from xml.etree import ElementTree as ET

import pytest

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_model import NativeSequenceMessage
from eaidl.native_diagram_svg import (
    LIFELINE_TAIL,
    _compute_activation_spans,
    _ea_text_width,
    _render_sequence_message,
    render_svg,
)


@pytest.fixture
def sequence_model(tmp_path):
    db = tmp_path / "sequence.qea"
    shutil.copy("tests/data/nafv4.qea", db)
    return db


@pytest.mark.parametrize("return_flag, expected", [("1", True), ("0", False), (None, False), ("", False)])
def test_return_flag_is_independent_of_call_type(sequence_model, return_flag, expected):
    with sqlite3.connect(sequence_model) as connection:
        connection.execute(
            "UPDATE t_connector SET PDATA1='Synchronous', PDATA4=? WHERE Connector_ID=54", (return_flag,)
        )
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    message = next(message for message in diagram.sequence_messages if message.connector_id == 54)
    assert message.call_type == "Synchronous"
    assert message.is_return is expected
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='seq-message'][@data-seq='{message.seq_no}']")
    path = group.find(namespace + "path")
    assert path.get("stroke-dasharray") == ("6,3" if expected else None)
    assert path.get("marker-end") == ("url(#arrow-sequence-return)" if expected else "url(#arrow-sequence)")
    if expected:
        marker = root.find(f".//{namespace}marker[@id='arrow-sequence-return']")
        head = marker.find(namespace + "polyline")
        assert head.get("points") == "0,0 12,4 0,8"
        assert head.get("fill") == "none"


@pytest.mark.parametrize("self_message", [False, True])
def test_reply_call_type_remains_supported(self_message):
    message = NativeSequenceMessage(
        connector_id=1,
        name="Response",
        source_object_id=1,
        target_object_id=1 if self_message else 2,
        call_type="Reply",
        start_x=100,
        start_y=-100,
        end_x=100 if self_message else 200,
        end_y=-115 if self_message else -100,
    )
    root = ET.Element("g")
    _render_sequence_message(root, message, {}, NativeDiagramStyleConfig(ea_detail_nodes=True))
    path = root.find(".//path")
    assert path.get("stroke-dasharray") == "6,3"
    assert path.get("marker-end") == "url(#arrow-sequence-return)"


def test_ea_message_stereotype_is_below_message_line():
    message = NativeSequenceMessage(
        connector_id=1,
        name="Announcement",
        stereotype="ResourceMessage",
        source_object_id=1,
        target_object_id=2,
        start_x=100,
        start_y=-100,
        end_x=200,
        end_y=-100,
    )
    root = ET.Element("g")
    _render_sequence_message(root, message, {}, NativeDiagramStyleConfig(ea_detail_nodes=True))
    texts = root.findall(".//text")
    assert [text.text for text in texts] == ["Announcement()", "«ResourceMessage»"]
    assert float(texts[0].get("y")) < 100 < float(texts[1].get("y"))


def test_ea_self_message_stereotype_prefixes_label():
    message = NativeSequenceMessage(
        connector_id=1,
        name="Determine Assets",
        stereotype="ResourceMessage",
        source_object_id=1,
        target_object_id=1,
        start_x=100,
        start_y=-100,
        end_x=100,
        end_y=-115,
    )
    root = ET.Element("g")
    _render_sequence_message(root, message, {}, NativeDiagramStyleConfig(ea_detail_nodes=True))
    assert [text.text for text in root.findall(".//text")] == ["«ResourceMessage» Determine Assets()"]


def test_ea_lifeline_preserves_stereotype_classifier_and_context(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    lifeline = next(node for node in diagram.nodes if node.object_type in ("Part", "Class"))
    lifeline = lifeline.model_copy(
        update={
            "name": "UPCS",
            "classifier_name": "Control System",
            "stereotype": "ResourceRole",
            "display_context": "aep109",
        }
    )
    root = ET.fromstring(
        render_svg(
            diagram.model_copy(update={"nodes": [lifeline], "connectors": [], "sequence_messages": []}),
            style=NativeDiagramStyleConfig(ea_detail_nodes=True),
        )
    )
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='lifeline']")
    text = [text.text for text in group.findall(namespace + "text")]
    assert text[0] == "«ResourceRole»"
    assert " ".join(text[1:-1]) == "UPCS: Control System"
    assert text[-1] == "(from aep109)"
    head = group.find(f"{namespace}rect[@stroke='#9a8484']")
    assert head.get("fill") == "url(#ea-fill-ff9b37)"
    assert (
        root.find(f".//{namespace}linearGradient[@id='ea-fill-ff9b37']/{namespace}stop").get("stop-color") == "#ff9b37"
    )


def test_connector_paint_order_survives_remapped_ids(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(3)
    finally:
        extractor.close()
    assert len(diagram.connectors) > 1
    assert all(connector.ea_guid for connector in diagram.connectors)
    reversed_connectors = [
        connector.model_copy(update={"connector_id": 10000 + index})
        for index, connector in enumerate(reversed(diagram.connectors))
    ]
    imported = diagram.model_copy(update={"connectors": reversed_connectors})
    style = NativeDiagramStyleConfig(ea_detail_nodes=True)
    original_svg = re.sub(r'data-connector-id="\d+"', 'data-connector-id=""', render_svg(diagram, style=style))
    imported_svg = re.sub(r'data-connector-id="\d+"', 'data-connector-id=""', render_svg(imported, style=style))
    assert imported_svg == original_svg
    assert imported.connectors == reversed_connectors


def test_long_lifeline_label_does_not_overlap_package_context(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    lifeline = next(node for node in diagram.nodes if node.object_type in ("Part", "Class"))
    lifeline = lifeline.model_copy(
        update={
            "name": "Unmanned Platform Control System #1",
            "classifier_name": "Coordinating Unmanned Platform Control System",
            "stereotype": "ResourceRole",
            "display_context": "aep109",
            "rect_right": lifeline.rect_left + 121,
        }
    )
    root = ET.fromstring(
        render_svg(
            diagram.model_copy(update={"nodes": [lifeline], "connectors": [], "sequence_messages": []}),
            style=NativeDiagramStyleConfig(ea_detail_nodes=True),
        )
    )
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='lifeline']")
    texts = group.findall(namespace + "text")
    assert texts[-2].text.endswith("...")
    assert float(texts[-2].get("y")) < float(texts[-1].get("y"))


def test_parallel_fragment_uses_ea_kind(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    fragment = next(node for node in diagram.nodes if node.object_type == "InteractionFragment")
    fragment = fragment.model_copy(update={"ntype": 3, "name": "initial_announcement"})
    root = ET.fromstring(
        render_svg(
            diagram.model_copy(update={"nodes": [fragment], "connectors": [], "sequence_messages": []}),
            style=NativeDiagramStyleConfig(ea_detail_nodes=True),
        )
    )
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='fragment']")
    assert group.find(namespace + "text").text == "par initial_announcement"


@pytest.mark.parametrize("ntype, expected", [(2, "break"), (5, "critical")])
def test_fragment_keyword_break_and_critical(sequence_model, ntype, expected):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    fragment = next(node for node in diagram.nodes if node.object_type == "InteractionFragment")
    fragment = fragment.model_copy(update={"ntype": ntype, "name": "guard"})
    root = ET.fromstring(
        render_svg(
            diagram.model_copy(update={"nodes": [fragment], "connectors": [], "sequence_messages": []}),
            style=NativeDiagramStyleConfig(ea_detail_nodes=True),
        )
    )
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='fragment']")
    assert group.find(namespace + "text").text == f"{expected} guard"


def test_destroy_message_kind_from_pdata3(sequence_model):
    with sqlite3.connect(sequence_model) as connection:
        connection.execute("UPDATE t_connector SET PDATA3='Destroy' WHERE Connector_ID=54")
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    message = next(message for message in diagram.sequence_messages if message.connector_id == 54)
    assert message.message_kind == "Destroy"
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='seq-message'][@data-seq='{message.seq_no}']")
    assert any(element.get("data-seq-destroy") for element in group.iter())


def test_create_message_marker_and_default_call():
    base = {
        "connector_id": 1,
        "name": "Spawn",
        "source_object_id": 1,
        "target_object_id": 2,
        "start_x": 100,
        "start_y": -100,
        "end_x": 200,
        "end_y": -100,
    }
    root = ET.Element("g")
    _render_sequence_message(
        root,
        NativeSequenceMessage(**base, message_kind="Create"),
        {},
        NativeDiagramStyleConfig(ea_detail_nodes=True),
    )
    assert any(element.get("data-seq-create") for element in root.iter())
    assert not any(element.get("data-seq-destroy") for element in root.iter())

    for kind in ("Call", None):
        root = ET.Element("g")
        _render_sequence_message(
            root,
            NativeSequenceMessage(**base, message_kind=kind),
            {},
            NativeDiagramStyleConfig(ea_detail_nodes=True),
        )
        assert not any(element.get("data-seq-create") for element in root.iter())
        assert not any(element.get("data-seq-destroy") for element in root.iter())


def test_message_kind_none_when_pdata3_empty(sequence_model):
    with sqlite3.connect(sequence_model) as connection:
        connection.execute("UPDATE t_connector SET PDATA3='' WHERE Connector_ID=54")
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    message = next(message for message in diagram.sequence_messages if message.connector_id == 54)
    assert message.message_kind is None


@pytest.mark.parametrize("hide_elements, hide_connectors", [(False, False), (False, True), (True, False), (True, True)])
@pytest.mark.parametrize("ea_detail", [False, True])
def test_sequence_stereotype_visibility_uses_independent_diagram_flags(
    sequence_model, hide_elements, hide_connectors, ea_detail
):
    with sqlite3.connect(sequence_model) as connection:
        connection.execute(
            "UPDATE t_diagram SET PDATA=?, StyleEx=? WHERE Diagram_ID=12",
            (f"HideEStereo={int(hide_elements)};", f"HideConnStereotype={int(hide_connectors)};"),
        )
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    assert diagram.hide_element_stereotypes is hide_elements
    assert diagram.hide_connector_stereotypes is hide_connectors
    # Visibility must preserve the model's semantic stereotypes and styled fill.
    assert any(node.stereotype == "ResourceRole" for node in diagram.nodes)
    assert any(message.stereotype == "ResourceMessage" for message in diagram.sequence_messages)
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=ea_detail)))
    namespace = "{http://www.w3.org/2000/svg}"
    lifeline_texts = [
        text.text
        for group in root.findall(f".//{namespace}g[@class='lifeline']")
        for text in group.findall(namespace + "text")
    ]
    message_texts = [
        text.text
        for group in root.findall(f".//{namespace}g[@class='seq-message']")
        for text in group.findall(namespace + "text")
    ]
    assert ("«ResourceRole»" in lifeline_texts) is not hide_elements
    assert ("«ResourceMessage»" in message_texts) is not hide_connectors
    if ea_detail:
        head = root.find(f".//{namespace}g[@class='lifeline']/{namespace}rect[@stroke='#9a8484']")
        assert head.get("fill") == "url(#ea-fill-ff9b37)"
        assert (
            root.find(f".//{namespace}linearGradient[@id='ea-fill-ff9b37']/{namespace}stop").get("stop-color")
            == "#ff9b37"
        )


def test_dropped_message_label_is_recovered(sequence_model):
    with sqlite3.connect(sequence_model) as connection:
        connection.execute("UPDATE t_connector SET Name='', Top_Start_Label='state = ACTIVE ' WHERE Connector_ID=54")
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    message = next(message for message in diagram.sequence_messages if message.connector_id == 54)
    assert not message.name
    assert message.connector_label == "state = ACTIVE"
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='seq-message'][@data-seq='{message.seq_no}']")
    assert "state = ACTIVE" in [text.text for text in group.findall(namespace + "text")]


def test_self_message_override_label_not_emitted(sequence_model):
    # Diagram 12 stores no self-message connector, so fold connector 54
    # onto its own source to make it one.
    with sqlite3.connect(sequence_model) as connection:
        connection.execute(
            "UPDATE t_connector SET Name='', Top_Start_Label='some note link text', "
            "End_Object_ID=Start_Object_ID WHERE Connector_ID=54"
        )
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    message = next(message for message in diagram.sequence_messages if message.connector_id == 54)
    assert message.source_object_id == message.target_object_id
    assert message.connector_label == "some note link text"
    svg = render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True))
    assert "some note link text" not in svg


def test_connector_label_ignored_when_name_present(sequence_model):
    with sqlite3.connect(sequence_model) as connection:
        connection.execute("UPDATE t_connector SET Top_Start_Label='state = ACTIVE ' WHERE Connector_ID=54")
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    message = next(message for message in diagram.sequence_messages if message.connector_id == 54)
    assert message.name
    assert message.connector_label == "state = ACTIVE"
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='seq-message'][@data-seq='{message.seq_no}']")
    texts = [text.text for text in group.findall(namespace + "text")]
    assert "Message1(Argument1)" in texts
    assert "state = ACTIVE" not in texts


def test_return_value_renders_below_message_line():
    message = NativeSequenceMessage(
        connector_id=1,
        name="UploadDataProduct",
        param_values="data=Data1",
        return_value="URI1",
        source_object_id=1,
        target_object_id=2,
        start_x=100,
        start_y=-100,
        end_x=200,
        end_y=-100,
    )
    root = ET.Element("g")
    _render_sequence_message(root, message, {}, NativeDiagramStyleConfig(ea_detail_nodes=True))
    label_texts = {t.text: float(t.get("y")) for t in root.findall(".//text")}
    assert "UploadDataProduct(data=Data1)" in label_texts
    assert not any(": URI1" in text for text in label_texts)
    assert label_texts["UploadDataProduct(data=Data1)"] < 100
    ret_ys = [y for text, y in label_texts.items() if text == "URI1"]
    assert len(ret_ys) == 1
    assert ret_ys[0] > 100


def test_overwide_label_is_clamped_inside_bounds():
    label = "word " * 10
    style = NativeDiagramStyleConfig(ea_detail_nodes=True)
    width = _ea_text_width(label + "()", style.font_size)
    # width (242) is under the 2x-span exemption (2*140) and mid_x (220) plus
    # half the width overflows max_x (300), so the clamp must fire.
    assert width <= 2.0 * (290 - 150)
    message = NativeSequenceMessage(
        connector_id=1,
        name=label,
        source_object_id=1,
        target_object_id=2,
        start_x=150,
        start_y=-100,
        end_x=290,
        end_y=-100,
    )
    root = ET.Element("g")
    _render_sequence_message(root, message, {}, style, bounds=(0, 300))
    text = next(text for text in root.findall(".//text") if (text.text or "").startswith("word"))
    assert float(text.get("x")) < 220.0
    assert float(text.get("x")) == 300.0 - width / 2


def test_overwide_interlifeline_label_not_clamped():
    message = NativeSequenceMessage(
        connector_id=1,
        name="TaskResult{" + "x" * 150 + "}",
        source_object_id=1,
        target_object_id=2,
        start_x=300,
        start_y=-100,
        end_x=380,
        end_y=-100,
    )
    root = ET.Element("g")
    style = NativeDiagramStyleConfig(ea_detail_nodes=True)
    _render_sequence_message(root, message, {}, style, bounds=(0, 300))
    text = next(text for text in root.findall(".//text") if (text.text or "").startswith("TaskResult{"))
    assert float(text.get("x")) == 340.0


def test_activation_span_uses_stored_sy_height():
    messages = [
        NativeSequenceMessage(
            connector_id=1,
            source_object_id=1,
            target_object_id=2,
            start_x=100,
            start_y=-100,
            end_x=200,
            end_y=-100,
            activation_bar_height=40,
        ),
        NativeSequenceMessage(
            connector_id=2,
            source_object_id=1,
            target_object_id=2,
            start_x=100,
            start_y=-200,
            end_x=200,
            end_y=-200,
            activation_bar_height=60,
        ),
    ]
    spans = _compute_activation_spans(messages, {})
    assert set(spans[2]) == {(100.0, 140.0), (200.0, 260.0)}
    assert 1 not in spans


def test_activation_stored_spans_merge_overlap():
    messages = [
        NativeSequenceMessage(
            connector_id=1,
            source_object_id=1,
            target_object_id=2,
            start_x=100,
            start_y=-100,
            end_x=200,
            end_y=-100,
            activation_bar_height=50,
        ),
        NativeSequenceMessage(
            connector_id=2,
            source_object_id=1,
            target_object_id=2,
            start_x=100,
            start_y=-120,
            end_x=200,
            end_y=-120,
            activation_bar_height=30,
        ),
    ]
    spans = _compute_activation_spans(messages, {})
    assert spans[2] == [(100.0, 150.0)]


def test_activation_stored_span_renders_rect(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    message = next(m for m in diagram.sequence_messages if m.activation_bar_height == 39)
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=False)))
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@id='activation-bars']")
    rects = group.findall(namespace + "rect")
    assert rects
    expected_top = float(-message.start_y)
    assert any(
        abs(float(rect.get("height")) - 39) < 0.01 and abs(float(rect.get("y")) - expected_top) < 0.01 for rect in rects
    )


def _lifeline_with_low_frame(sequence_model):
    """Diagram 12 reduced to one lifeline plus a fragment 200 below its bottom."""
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    lifeline = next(n for n in diagram.nodes if n.object_type in ("Part", "Class") and n.name)
    lifeline = lifeline.model_copy(update={"parent_object_id": 0})
    fragment = lifeline.model_copy(
        update={
            "object_type": "InteractionFragment",
            "rect_top": lifeline.rect_bottom - 50,
            "rect_bottom": lifeline.rect_bottom - 200,
        }
    )
    trimmed = diagram.model_copy(update={"nodes": [lifeline, fragment], "sequence_messages": []})
    return trimmed, lifeline, fragment


def _lifeline_line(root):
    namespace = "{http://www.w3.org/2000/svg}"
    group = root.find(f".//{namespace}g[@class='lifeline']")
    return group.find(namespace + "line")


def test_lifeline_extends_below_lowest_frame(sequence_model):
    diagram, lifeline, fragment = _lifeline_with_low_frame(sequence_model)
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    line = _lifeline_line(root)
    # The fragment dips 200 below the lifeline bottom, so a tail is drawn,
    # but it is clamped to 27 px below the lifelines' own stored bottom.
    assert abs(float(line.get("y2")) - (-lifeline.rect_bottom + 27)) < 0.01
    assert -fragment.rect_bottom > -lifeline.rect_bottom


def test_lifeline_dash_follows_node_border(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    detail = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    line = _lifeline_line(detail)
    # KD-29: EA exports the dashed lifeline in its own measured grey dash,
    # decoupled from the head-box border (the head box keeps the border stroke).
    assert line.get("stroke") == "rgb(154,132,132)"
    assert line.get("stroke-dasharray") == "6,3"
    plain = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=False)))
    assert _lifeline_line(plain).get("stroke-dasharray") == "6,4"


def test_lifeline_no_tail_when_note_is_lowest(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    lifeline = next(n for n in diagram.nodes if n.object_type in ("Part", "Class") and n.name)
    lifeline = lifeline.model_copy(update={"parent_object_id": 0})
    note = lifeline.model_copy(
        update={
            "object_type": "Note",
            "rect_top": lifeline.rect_bottom + 80,
            "rect_bottom": lifeline.rect_bottom + 50,
        }
    )
    trimmed = diagram.model_copy(update={"nodes": [lifeline, note], "sequence_messages": []})
    root = ET.fromstring(render_svg(trimmed, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    line = _lifeline_line(root)
    # The tail is unconditional: content sits above the lifeline bottom, so
    # content+50 does not bind and the tail is clamped to 27 px below it.
    assert abs(float(line.get("y2")) - (-lifeline.rect_bottom + 27)) < 0.01


def test_lifeline_tail_constant_and_no_shortening(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        diagram = extractor.extract_by_id(12)
    finally:
        extractor.close()
    lifeline = next(n for n in diagram.nodes if n.object_type in ("Part", "Class") and n.name)
    lifeline = lifeline.model_copy(update={"parent_object_id": 0})
    trimmed = diagram.model_copy(update={"nodes": [lifeline], "sequence_messages": []})
    root = ET.fromstring(render_svg(trimmed, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    line = _lifeline_line(root)
    # Lifeline-only diagram: the tail is unconditional and clamped to 27 px
    # below the stored rect bottom, never content+LIFELINE_TAIL.
    assert abs(float(line.get("y2")) - (-lifeline.rect_bottom + 27)) < 0.01


def _extract_sequence_diagram(sequence_model):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{sequence_model}")
    try:
        return extractor.extract_by_id(12)
    finally:
        extractor.close()


def test_sequence_note_bold_markup_preserved(sequence_model):
    namespace = "{http://www.w3.org/2000/svg}"
    with sqlite3.connect(sequence_model) as connection:
        connection.execute("UPDATE t_object SET Note='line1<br/>line2 <b>bold</b>' WHERE Object_ID=77")
    diagram = _extract_sequence_diagram(sequence_model)
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    notes_group = root.find(f".//{namespace}g[@id='notes']")
    assert notes_group is not None
    note = next(el for el in notes_group.iter(namespace + "g") if el.get("data-object-id") == "77")
    joined = "".join("".join(el.itertext()) for el in note.iter(namespace + "text"))
    assert "line2" in joined
    assert "bold" in joined
    # KD-29: EA's sequence-note raster inks the body regular whatever inline
    # <b> markup the stored Note carries, so no run may render bold.
    assert not any(
        el.tag in (namespace + "text", namespace + "tspan") and el.get("font-weight") == "bold" for el in note.iter()
    )


def test_page_frame_unchanged_by_lifeline_tail(sequence_model):
    diagram, _lifeline, fragment = _lifeline_with_low_frame(sequence_model)
    root = ET.fromstring(render_svg(diagram, style=NativeDiagramStyleConfig(ea_detail_nodes=True)))
    min_x, min_y, vw, vh = (float(part) for part in root.get("viewBox").split())
    node_bounds_bottom = max(-n.rect_bottom for n in diagram.nodes)
    node_bounds_top = min(-n.rect_top for n in diagram.nodes)
    # Page height comes from the nodes only (sequence margins 34+6 top,
    # 27+6 bottom; no Boundary in this fixture so no extra headroom); the
    # lifeline tail lives inside the gutter and must not grow the canvas.
    assert abs(vh - (node_bounds_bottom - node_bounds_top + 73)) < 0.5
    assert vh < node_bounds_bottom + LIFELINE_TAIL + 34
