"""Tests for measured-fit text truncation in the native EA-detail SVG renderer."""

from xml.etree import ElementTree as ET

from eaidl import native_font_metrics
from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramConnector,
    NativeDiagramNode,
    NativeLinkGeometry,
    NativeLinkStyle,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import (
    _ea_detail_name_lines,
    _formatted_note_rows,
    _fit_ea_label,
    _measured_text_width,
    _wrap_ea_text,
    _wrap_measured_text,
    ea_text_width,
    render_svg,
)

NS = "{http://www.w3.org/2000/svg}"
LONG_NAME = "VeryLongUnbrokenClassNameThatCannotFitInsideTheFixedBoxAnywhere"
LONG_STEREOTYPE = "runConfigurationParameterWithAVeryLongStereotypeNameIndeed"

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True)
DEFAULT_STYLE = NativeDiagramStyleConfig()


def make_node(name="Message", object_type="Class", left=0, top=0, right=160, bottom=-90, **updates):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=object_type,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=NativeObjectStyle(),
        **updates,
    )


def make_diagram(nodes, connectors=(), name="Diagram", **updates):
    return NativeDiagram(
        diagram_id=1,
        name=name,
        diagram_type=updates.pop("diagram_type", "Class"),
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        connectors=list(connectors),
        **updates,
    )


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


def class_cards(root):
    return root.findall(f".//{NS}g[@class='node-class']")


def texts_of(card):
    return {element.text for element in card.findall(f"{NS}text")}


# ---------------------------------------------------------------------------
# native_font_metrics
# ---------------------------------------------------------------------------


class TestNativeFontMetrics:
    def test_measured_width_is_positive_and_bold_is_wider(self):
        regular = native_font_metrics.text_width("Message name", 10)
        bold = native_font_metrics.text_width("Message name", 10, bold=True)
        assert 0 < regular < bold

    def test_unmapped_glyph_costs_one_em(self):
        base = native_font_metrics.text_width("a", 10)
        assert native_font_metrics.text_width("a\ue900", 10) == base + 10.0
        assert native_font_metrics.text_width("\ue900", 13.5) == 13.5

    def test_metrics_are_cached_per_face_and_closed(self):
        first = native_font_metrics.text_width("Cache", 10, bold=False)
        second = native_font_metrics.text_width("Cache", 10, bold=False)
        native_font_metrics.text_width("Cache", 10, bold=True)
        assert first == second
        assert set(native_font_metrics._metrics_cache) == {False, True}
        for advances, units_per_em in native_font_metrics._metrics_cache.values():
            assert isinstance(advances, dict) and isinstance(units_per_em, int)

    def test_scale_is_linear_in_font_size(self):
        assert native_font_metrics.text_width("Interface", 20) == 2 * native_font_metrics.text_width("Interface", 10)


# ---------------------------------------------------------------------------
# _fit_ea_label
# ---------------------------------------------------------------------------


class TestFitEaLabel:
    def test_short_label_unchanged(self):
        assert _fit_ea_label("Message", 100, 10, bold=True) == "Message"
        assert _fit_ea_label("«interface»", 100, 10) == "«interface»"

    def test_exact_fit_tolerates_floating_point_subtraction(self):
        width = native_font_metrics.text_width("MovementAndManeuver", 9.6, bold=True)
        assert _fit_ea_label("MovementAndManeuver", width - 1e-12, 9.6, bold=True) == "MovementAndManeuver"

    def test_long_label_truncated_with_ellipsis(self):
        fitted = _fit_ea_label(LONG_NAME, 120, 10, bold=True)
        assert fitted != LONG_NAME
        assert fitted.endswith("...")
        assert LONG_NAME.startswith(fitted[:-3].rstrip())
        assert native_font_metrics.text_width(fitted, 10, bold=True) <= 120

    def test_trimming_preserves_a_prefix_of_the_input(self):
        text = "runConfigurationParameterName"
        fitted = _fit_ea_label(text, 60, 10)
        assert text.startswith(fitted.removesuffix("...").rstrip())

    def test_returns_empty_when_not_even_ellipsis_fits(self):
        assert _fit_ea_label("AnythingAtAll", 7.0, 10, bold=True) == ""

    def test_input_text_is_not_mutated(self):
        text = LONG_NAME
        _fit_ea_label(text, 40, 10, bold=True)
        assert text == LONG_NAME


# ---------------------------------------------------------------------------
# EA-detail class headers
# ---------------------------------------------------------------------------


class TestEaDetailHeaderFitting:
    def test_short_header_labels_unchanged(self):
        node = make_node(name="Message", stereotype="interface", parent_name="Base", attributes=[])
        card = class_cards(render(make_diagram([node])))[0]
        texts = texts_of(card)
        assert {"Message", "«interface»", "Base"} <= texts
        assert not any(text.endswith("...") for text in texts if text)
        # No child titles were added to header text elements.
        assert all(len(element) == 0 for element in card.findall(f"{NS}text"))

    def test_tiny_proxy_connector_preserves_visible_name(self):
        card = class_cards(
            render(make_diagram([make_node(name="ProxyConnector", object_type="ProxyConnector", right=14)]))
        )[0]
        assert "ProxyConnector" in texts_of(card)
        assert all(len(e) == 0 for e in card.findall(f"{NS}text"))

    def test_long_class_and_parent_names_keep_existing_rendering(self):
        node = make_node(name=LONG_NAME, parent_name=LONG_NAME, attributes=[])
        card = class_cards(render(make_diagram([node])))[0]
        assert sum(e.text == LONG_NAME for e in card.findall(f"{NS}text")) == 2
        assert all(len(e) == 0 for e in card.findall(f"{NS}text"))

    def test_long_stereotype_truncated_with_full_value_in_child_title(self):
        node = make_node(name="Message", stereotype=LONG_STEREOTYPE, attributes=[])
        card = class_cards(render(make_diagram([node])))[0]
        full = f"«{LONG_STEREOTYPE}»"
        label = next(element for element in card.findall(f"{NS}text") if (element.text or "").endswith("..."))
        assert native_font_metrics.text_width(label.text, 10) <= 160 - 8
        assert full.startswith(label.text.removesuffix("...").rstrip())
        assert label.find(f"{NS}title").text == full
        assert card.find(f"{NS}title").text == "Message"

    def test_attribute_and_link_geometry_unchanged_by_truncation(self):
        connector = NativeDiagramConnector(
            connector_id=7,
            connector_type="Association",
            source_object_id=1,
            target_object_id=2,
            geometry=NativeLinkGeometry(),
            style=NativeLinkStyle(),
        )

        def build(name):
            first = make_node(
                name=name,
                attributes=[NativeDiagramAttribute(name="alpha", type="string", visibility="Public")],
            )
            second = make_node(name="Other", object_id=2, left=300, top=0, right=440, bottom=-90)
            return make_diagram([first, second], [connector])

        short_root = render(build("ShortName"))
        long_root = render(build(LONG_NAME))

        def node_facts(root):
            card = root.findall(f".//{NS}g[@class='node-class']")[0]
            rect = card.find(f"{NS}rect")
            attr_texts = sorted(
                (e.get("x"), e.get("y"), e.get("fill"), e.text or "")
                for e in card.findall(f"{NS}text")
                if e.get("font-size") == str(EA_STYLE.attr_font_size) and e.get("x") in ("5.0", "22.0")
            )
            connectors = sorted(
                ET.tostring(connector_group, encoding="unicode")
                for connector_group in root.findall(f".//{NS}g[@data-connector-id]")
            )
            assert connectors and attr_texts
            return (
                (
                    rect.get("x"),
                    rect.get("y"),
                    rect.get("width"),
                    rect.get("height"),
                    rect.get("fill"),
                    rect.get("stroke"),
                ),
                attr_texts,
                connectors,
            )

        assert node_facts(short_root) == node_facts(long_root)

    def test_diagram_model_not_mutated_by_rendering(self):
        node = make_node(name=LONG_NAME, stereotype=LONG_STEREOTYPE)
        diagram = make_diagram([node], name="P1: Some Diagram")
        before = diagram.model_dump()
        render_svg(diagram, style=EA_STYLE)
        assert diagram.model_dump() == before

    def test_default_style_rendering_unchanged(self):
        node = make_node(name=LONG_NAME, stereotype=LONG_STEREOTYPE)
        diagram = make_diagram([node])
        root = render(diagram, style=DEFAULT_STYLE)
        texts = {element.text for element in root.iter(f"{NS}text")}
        assert LONG_NAME in texts
        assert not any((text or "").endswith("...") for text in texts)


# ---------------------------------------------------------------------------
# EA page-frame title tab
# ---------------------------------------------------------------------------


def page_frame(root):
    group = root.find(f"{NS}g[@id='ea-page-frame']")
    polygon = group.find(f"{NS}polygon")
    title_text = group.find(f"{NS}text")
    points = [tuple(float(v) for v in pair.split(",")) for pair in polygon.get("points").split()]
    tab_right = max(x for x, _ in points)
    return tab_right, title_text


def frame_x_of(diagram):
    return min(node.rect_left for node in diagram.nodes) - 29


class TestPageFrameTitleFitting:
    def test_wide_tab_unchanged(self):
        title = "SYSTEM ARCHITECTURE FRAMEWORK"
        diagram = make_diagram([make_node(left=0, right=700)], name=title)
        root = render(diagram)
        frame_x = frame_x_of(diagram)
        expected_right = frame_x + ea_text_width(title, 10) + 20
        tab_right, title_text = page_frame(root)
        assert tab_right == expected_right
        assert title_text.text == title
        assert root.find(f"{NS}title").text == title

    def test_narrow_tab_capped_and_title_truncated(self):
        name = "TheVeryLongDiagramTitleDescribingTheWholeArchitectureOverview"
        diagram = make_diagram([make_node(left=0, right=200)], name=name)
        root = render(diagram)
        frame_x = frame_x_of(diagram)
        frame_right = 200 + 44
        tab_right, title_text = page_frame(root)
        assert tab_right == frame_right - 6
        assert title_text.text != name
        assert title_text.text.endswith("...")
        measured = native_font_metrics.text_width(title_text.text, 9.6, bold=True)
        assert measured <= tab_right - frame_x - 20
        # The full display name stays available through the root title.
        assert root.find(f"{NS}title").text == name

    def test_bold_title_does_not_cross_the_sloped_tab_edge(self):
        name = "InterfaceSequenceFrameDescriptor" * 3
        diagram = make_diagram([make_node(left=0, right=240)], name=name)
        root = render(diagram)
        frame_x = frame_x_of(diagram)
        tab_right, title_text = page_frame(root)
        measured = native_font_metrics.text_width(title_text.text, 9.6, bold=True)
        assert frame_x + 5 + measured <= tab_right - 13

    def test_expanded_tab_uses_measured_bold_width(self):
        # Lowercase-heavy names make the legacy heuristic under-measure bold text.
        name = "CounterMovementAndManeuver" * 8
        node = make_node(left=0, right=1400)
        diagram = make_diagram([node], name=name)
        root = render(diagram)
        frame_x = frame_x_of(diagram)
        legacy_right = frame_x + ea_text_width(name, 10) + 20
        measured = native_font_metrics.text_width(name, 9.6, bold=True)
        assert legacy_right - (frame_x + 5 + measured) < 8
        tab_right, title_text = page_frame(root)
        assert tab_right == frame_x + measured + 20
        assert title_text.text == name

    def test_uncapped_tab_keeps_full_title_when_clearance_is_sufficient(self):
        # Measured title exceeds legacy inner padding but fits the angled edge.
        name = "CounterMovement"
        diagram = make_diagram([make_node(right=700)], name=name)
        tab_right, title = page_frame(render(diagram))
        measured = native_font_metrics.text_width(name, 9.6, bold=True)
        legacy = ea_text_width(name, 10)
        assert 0 < measured - legacy < 7
        assert tab_right == frame_x_of(diagram) + legacy + 20
        assert title.text == name


# ---------------------------------------------------------------------------
# Measured-width wrapping
# ---------------------------------------------------------------------------


QUALIFIED_NAME = "UTC_MeasurementSystem::UTC_UnixEpochTime"


class TestBucketWidthRegression:
    def test_public_bucket_api_is_unchanged(self):
        assert ea_text_width("Message", 10) == 34.2
        assert ea_text_width("Interface", 10) == 34.6
        assert ea_text_width("Interface", 20) == 69.2
        assert ea_text_width("a b:c", 10) == 18.2


class TestMeasuredWrap:
    def test_wrap_breaks_exactly_where_measurement_implies(self):
        paragraph = "Enabling Unmanned Platform Control System"
        max_width = 147
        lines = _wrap_ea_text(paragraph, max_width, 10)
        assert lines == ["Enabling Unmanned Platform", "Control System"]
        for line in lines:
            assert _measured_text_width(line, 10) <= max_width
        # Greedy: each line plus the next word would have exceeded the width.
        for first, second in zip(lines, lines[1:]):
            overflowing = f"{first} {second.split()[0]}"
            assert _measured_text_width(overflowing, 10) > max_width

    def test_qualified_name_breaks_after_double_colon(self):
        max_width = _measured_text_width("UTC_MeasurementSystem::", 10)
        lines = _wrap_measured_text(QUALIFIED_NAME, max_width, 10)
        assert len(lines) >= 2
        assert lines[0].endswith("::")
        assert "".join(lines) == QUALIFIED_NAME
        for line in lines:
            assert _measured_text_width(line, 10) <= max_width + 1e-9

    def test_separator_stays_inside_when_token_fits(self):
        assert _wrap_measured_text("pkg::name", 1000, 10) == ["pkg::name"]

    def test_empty_paragraphs_yield_no_lines(self):
        assert _wrap_measured_text("", 100, 10) == []
        assert _wrap_measured_text("   ", 100, 10) == []

    def test_oversized_word_keeps_one_per_line_without_leading_space(self):
        lines = _wrap_measured_text("Supercalifragilistic word", 50, 10)
        assert lines[0] == "Supercalifragilistic"
        assert lines[1] == "word"
        assert not any(line.startswith(" ") for line in lines)


class TestFormattedNoteBoldMeasurement:
    def test_bold_run_wraps_using_bold_width(self):
        raw = "prefix <b>MeasurementSubsystem</b>"
        regular = _measured_text_width("prefix", 10) + _measured_text_width(" MeasurementSubsystem", 10)
        bold = _measured_text_width("prefix", 10) + _measured_text_width(" MeasurementSubsystem", 10, bold=True)
        assert regular < bold
        # The run fits when measured unbolded but not when measured bold.
        rows = _formatted_note_rows(raw, bold, 10)
        assert len(rows) == 1
        rows = _formatted_note_rows(raw, regular, 10)
        assert len(rows) == 2
        assert rows[0] == [("prefix", {})]
        assert rows[1] == [("MeasurementSubsystem", {"font-weight": "bold"})]
        # The same width keeps one row when the run is measured unbolded.
        assert len(_formatted_note_rows("prefix MeasurementSubsystem", regular, 10)) == 1


class TestEaDetailNameLineMeasurement:
    def test_long_qualified_name_wraps_inside_stored_box(self):
        node = make_node(name=QUALIFIED_NAME, right=200)
        lines = _ea_detail_name_lines(node)
        assert len(lines) >= 2
        assert lines[0].endswith("::")
        assert all(_measured_text_width(line, 10, bold=True) <= 200 - 10 for line in lines)

    def test_stored_font_size_wins_over_default(self):
        name = "Some Long Class Name Here"
        node = make_node(name=name, right=240).model_copy(update={"style": NativeObjectStyle(font_size=150)})
        assert len(_wrap_measured_text(name, 230, 10, bold=True)) == 1
        assert _ea_detail_name_lines(node) == _wrap_measured_text(name, 230, round(150 / 7.5), bold=True)
        assert len(_ea_detail_name_lines(node)) == 2
