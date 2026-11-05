"""Portable note formatting and EA package/glossary rendering regressions."""

import shutil
import sqlite3
from pathlib import Path
from xml.etree import ElementTree as ET

from eaidl import native_font_metrics
from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_model import NativeDiagram, NativeDiagramNode, NativeObjectStyle
from eaidl.native_diagram_svg import _formatted_note_rows, render_svg

NS = "{http://www.w3.org/2000/svg}"


def _node(**updates):
    values = dict(
        object_id=1,
        name="Example",
        object_type="Note",
        rect_left=0,
        rect_top=0,
        rect_right=300,
        rect_bottom=-200,
        style=NativeObjectStyle(),
    )
    values.update(updates)
    return NativeDiagramNode(**values)


def _render(node, style=None):
    diagram = NativeDiagram(
        diagram_id=1,
        name="Example diagram",
        diagram_type="Class",
        canvas_width=500,
        canvas_height=500,
        nodes=[node],
    )
    if style is None:
        style = NativeDiagramStyleConfig(ea_detail_nodes=True)
    return ET.fromstring(render_svg(diagram, style))


def test_explicit_blank_note_line_keeps_paragraph_gap():
    root = _render(_node(note_text="First paragraph.\r\n\r\nSecond paragraph."))
    labels = root.findall(f".//{NS}g[@class='node-note']/{NS}text")
    assert [label.text for label in labels] == ["First paragraph.", "Second paragraph."]
    assert float(labels[1].get("y")) - float(labels[0].get("y")) == 26


def test_note_inline_styles_survive_and_do_not_leak():
    root = _render(
        _node(note_text='<b>Bold</b> plain <i>italic</i> <u>underlined</u> <font color="#aabbcc">colour</font>')
    )
    label = root.find(f".//{NS}g[@class='node-note']/{NS}text")
    assert label.get("font-weight") == "bold"
    assert label.text == "Bold"
    spans = label.findall(NS + "tspan")
    assert [(span.text, span.get("font-weight")) for span in spans[:2]] == [(" plain", "normal"), (" italic", "normal")]
    assert spans[1].get("font-style") == "italic"
    assert spans[2].get("text-decoration") == "underline"
    assert spans[3].get("fill") == "#aabbcc"
    assert "".join(label.itertext()) == "Bold plain italic underlined colour"


def test_note_styles_continue_across_word_wrapping():
    root = _render(_node(note_text="<i>alpha beta gamma delta epsilon</i>", rect_right=65))
    labels = root.findall(f".//{NS}g[@class='node-note']/{NS}text")
    assert len(labels) > 1
    assert all(label.get("font-style") == "italic" for label in labels)
    assert " ".join("".join(label.itertext()) for label in labels) == "alpha beta gamma delta epsilon"


def test_explicit_note_object_font_flags_are_rendered():
    root = _render(_node(note_text="Styled", style=NativeObjectStyle(bold=True, italic=True, underline=True)))
    label = root.find(f".//{NS}g[@class='node-note']/{NS}text")
    assert label.get("font-weight") == "bold"
    assert label.get("font-style") == "italic"
    assert label.get("text-decoration") == "underline"


def test_glossary_entry_shows_documentation_without_notes_flag():
    root = _render(_node(object_type="Class", stereotype="GlossaryEntry", note_text="A term definition."))
    assert "A term definition." in "".join(root.itertext())
    group = root.find(f".//{NS}g[@class='node-class']")
    assert any(label.text == "A term definition." for label in group.findall(NS + "text"))


def test_glossary_entry_explicit_notes_off_is_respected():
    root = _render(
        _node(
            object_type="Class",
            stereotype="GlossaryEntry",
            note_text="A term definition.",
            style=NativeObjectStyle(extra={"Notes": "0"}),
        )
    )
    group = root.find(f".//{NS}g[@class='node-class']")
    assert not any(label.text == "A term definition." for label in group.findall(NS + "text"))


def test_package_tab_contents_expand_render_bounds_without_mutating_model():
    node = _node(
        object_type="Package",
        stereotype="GlossaryCategory",
        rect_bottom=-60,
        package_contents=[(f"Term {index}", "Class") for index in range(10)],
    )
    root = _render(node)
    group = root.find(f".//{NS}g[@class='node-package']")
    boxes = group.findall(NS + "rect")
    assert boxes[0].get("height") == "36"
    assert float(boxes[1].get("height")) == 166
    assert [label.text for label in group.findall(NS + "text")][2:] == [f"+ Term {index}" for index in range(10)]
    assert node.rect_bottom == -60
    frame = root.find(f".//{NS}g[@id='ea-page-frame']/{NS}rect")
    assert float(frame.get("y")) + float(frame.get("height")) >= 202


def test_tagged_package_keeps_existing_compartment_renderer():
    node = _node(
        object_type="Package",
        note_text="Package description.",
        package_contents=[(f"Child {index}", "Class") for index in range(20)],
        style=NativeObjectStyle(extra={"Tag": "1", "Notes": "10000"}),
    )
    root = _render(node)
    assert root.find(f".//{NS}g[@class='node-package']") is None
    group = root.find(f".//{NS}g[@class='node-class']")
    assert any(label.text == "Package description." for label in group.findall(NS + "text"))
    assert group.find(NS + "rect").get("height") == "200.0"


def test_architectural_description_hides_default_contents_without_expanding():
    node = _node(
        object_type="Package",
        stereotype="ArchitecturalDescription",
        rect_bottom=-80,
        package_contents=[(f"Child {index}", "Package") for index in range(20)],
    )
    root = _render(node)
    group = root.find(f".//{NS}g[@class='node-package']")
    assert [label.text for label in group.findall(NS + "text")] == ["«ArchitecturalDescription»", "Example"]
    assert float(group.findall(NS + "rect")[0].get("width")) == 119.2
    assert float(group.findall(NS + "rect")[1].get("height")) == 44
    assert len(node.package_contents) == 20
    assert node.rect_bottom == -80


def test_package_explicit_contents_off_also_hides_snapshot_children():
    root = _render(
        _node(
            object_type="Package",
            package_contents=[("Child", "Class")],
            style=NativeObjectStyle(extra={"PkgContents": "0"}),
        )
    )
    group = root.find(f".//{NS}g[@class='node-package']")
    assert [label.text for label in group.findall(NS + "text")] == ["Example"]


def test_html_list_indentation_does_not_insert_blank_display_rows():
    root = _render(
        _node(note_text="Introduction.\r\n<ul>\r\n\t<li>First item</li>\r\n\t<li>Second\r\nitem</li>\r\n</ul>")
    )
    labels = root.findall(f".//{NS}g[@class='node-note']/{NS}text")
    assert [label.text for label in labels] == ["Introduction.", "- First item", "- Second item"]
    assert [float(label.get("y")) for label in labels] == [24, 37, 50]


def test_default_note_keeps_dog_eared_fold_geometry():
    root = _render(_node(note_text="Plain"))
    polygons = root.findall(f".//{NS}g[@class='node-note']/{NS}polygon")
    assert len(polygons) == 2
    assert polygons[0].get("points") == "0.0,0.0 288.0,0.0 300.0,12.0 300.0,200.0 0.0,200.0"
    assert polygons[1].get("points") == "288.0,0.0 300.0,12.0 288.0,12.0"


def test_corner_shape_alias_is_the_default_dog_ear():
    root = _render(_node(note_text="Plain", style=NativeObjectStyle(shape="corner")))
    polygons = root.findall(f".//{NS}g[@class='node-note']/{NS}polygon")
    assert len(polygons) == 2
    assert polygons[0].get("points") == "0.0,0.0 288.0,0.0 300.0,12.0 300.0,200.0 0.0,200.0"


def test_square_note_shape_is_a_plain_rect_without_fold():
    root = _render(_node(note_text="Plain", style=NativeObjectStyle(shape="square")))
    polygons = root.findall(f".//{NS}g[@class='node-note']/{NS}polygon")
    assert len(polygons) == 1
    assert polygons[0].get("points") == "0.0,0.0 300.0,0.0 300.0,200.0 0.0,200.0"


def test_line_note_shape_has_no_box_and_only_an_underline():
    root = _render(_node(note_text="Plain", style=NativeObjectStyle(shape="line")))
    group = root.find(f".//{NS}g[@class='node-note']")
    assert group.findall(NS + "polygon") == []
    lines = group.findall(NS + "line")
    assert len(lines) == 1
    assert lines[0].get("y1") == lines[0].get("y2") == "200.0"
    assert lines[0].get("stroke") == "#658a99"
    assert any(label.text == "Plain" for label in group.findall(NS + "text"))


def test_forest_note_shape_folds_the_bottom_right_corner():
    root = _render(_node(note_text="Plain", style=NativeObjectStyle(shape="forest")))
    polygons = root.findall(f".//{NS}g[@class='node-note']/{NS}polygon")
    assert len(polygons) == 2
    box_points = polygons[0].get("points").split()
    assert box_points[0] == "0.0,0.0" and box_points[1] == "300.0,0.0"
    fold_ys = [float(point.split(",")[1]) for point in polygons[1].get("points").split()]
    assert all(fold_y > 100.0 for fold_y in fold_ys)


def test_owned_property_part_renders_bare_name_green_blue_body_and_owner_footer():
    root = _render(
        _node(
            name="Property",
            object_type="Part",
            stereotype="ReferencePointPart",
            display_context="UTC_MeasurementSystem",
        )
    )
    group = root.find(f".//{NS}g[@class='node-class']")
    names = [
        label
        for label in group.findall(NS + "text")
        if label.get("font-weight") == "bold" and label.text and "Property" in label.text
    ]
    assert [label.text for label in names] == ["Property"]
    footer = [
        label
        for label in group.findall(NS + "text")
        if label.get("font-style") == "italic" and label.text and label.text.startswith("(from ")
    ]
    assert footer[0].text == "(from UTC_MeasurementSystem)"
    assert float(footer[0].get("y")) > 200.0
    body = group.findall(NS + "rect")[1]
    assert body.get("fill") == "url(#ea-fill-daeafc)"
    assert root.find(f".//{NS}defs/{NS}linearGradient[@id='ea-fill-daeafc']") is not None


def _tagged_class_node(**updates):
    values = dict(
        object_type="Class",
        rect_right=300,
        rect_bottom=-200,
        style=NativeObjectStyle(extra={"Tag": "1"}),
        tags=[
            ("version", "0.1.0"),
            ("rel", "NATO UNCLASSIFIED releasable to IP"),
        ],
    )
    values.update(updates)
    return _node(**values)


def test_tagged_class_renders_tag_compartment():
    root = _render(_tagged_class_node())
    group = root.find(f".//{NS}g[@class='node-class']")
    labels = group.findall(NS + "text")
    captions = [
        label
        for label in labels
        if label.text == "tags" and label.get("font-style") == "italic" and label.get("text-anchor") == "middle"
    ]
    assert len(captions) == 1
    assert float(captions[0].get("font-size")) == 10
    assert any(label.text and label.text.startswith("version = 0.1.0") for label in labels)
    assert any(label.text and label.text.startswith("rel = NATO UNCLASSIFIED") for label in labels)
    # A compartment separator sits between the header and the caption.
    separator = [line for line in group.findall(NS + "line") if float(line.get("y1")) < float(captions[0].get("y"))]
    assert separator


def test_untagged_class_does_not_render_tag_caption():
    root = _render(_tagged_class_node(style=NativeObjectStyle()))
    group = root.find(f".//{NS}g[@class='node-class']")
    assert not any(label.text == "tags" for label in group.findall(NS + "text"))


def test_tagged_class_without_tag_rows_has_no_caption():
    root = _render(_tagged_class_node(tags=[]))
    group = root.find(f".//{NS}g[@class='node-class']")
    assert not any(label.text == "tags" for label in group.findall(NS + "text"))


def test_tag_values_wrap_within_box_width():
    width = 200
    root = _render(
        _tagged_class_node(
            rect_right=width,
            tags=[("classification", "NATO UNCLASSIFIED releasable to IP and PART RELEASABLE TO AU CAN NZ")],
        )
    )
    group = root.find(f".//{NS}g[@class='node-class']")
    labels = group.findall(NS + "text")
    caption_index = next(index for index, label in enumerate(labels) if label.text == "tags")
    tag_rows = labels[caption_index + 1 :]
    assert len(tag_rows) > 1
    assert "".join(label.text for label in tag_rows if label.text).startswith("classification = NATO")
    for label in tag_rows:
        size = float(label.get("font-size"))
        assert native_font_metrics.text_width(label.text, size) <= width - 10


NOTE_OVERFLOW_TEXT = (
    "The quick brown fox jumps over the lazy dog and then keeps on running "
    "far beyond the stored note bounds to force a second wrapped line of text."
)


def _overflow_note():
    return _node(note_text=NOTE_OVERFLOW_TEXT, rect_bottom=-30)


def _expected_wrapped_rows(width):
    return ["".join(text for text, _ in row) for row in _formatted_note_rows(NOTE_OVERFLOW_TEXT, width - 10, 10)]


def test_ea_detail_note_grows_box_instead_of_truncating():
    root = _render(_overflow_note())
    rows = _expected_wrapped_rows(300)
    assert len(rows) > 1
    group = root.find(f".//{NS}g[@class='node-note']")
    box_points = group.findall(NS + "polygon")[0].get("points")
    grown_bottom = max(float(point.split(",")[1]) for point in box_points.split())
    # first_baseline 24 + one line_height 13 per extra row + 8 px of slack.
    assert grown_bottom == 24 + (len(rows) - 1) * 13 + 8 > 30.0
    labels = group.findall(NS + "text")
    assert [label.text for label in labels] == rows
    assert not any((label.text or "").endswith("…") for label in labels)
    # The dog-ear fold keeps its original corner size.
    assert group.findall(NS + "polygon")[1].get("points") == "288.0,0.0 300.0,12.0 288.0,12.0"
    # The grown bottom participates in the EA page frame, so nothing clips.
    frame = root.find(f".//{NS}g[@id='ea-page-frame']/{NS}rect")
    assert float(frame.get("y")) + float(frame.get("height")) == grown_bottom + 27


def test_non_ea_detail_note_still_truncates_with_ellipsis():
    root = _render(_overflow_note(), NativeDiagramStyleConfig(ea_detail_nodes=False))
    group = root.find(f".//{NS}g[@class='node-note']")
    box_points = group.findall(NS + "polygon")[0].get("points")
    assert max(float(point.split(",")[1]) for point in box_points.split()) == 30.0
    labels = group.findall(NS + "text")
    assert len(labels) == 1
    assert labels[0].text.endswith("…")


def test_ea_detail_note_that_fits_keeps_stored_geometry():
    root = _render(_node(note_text="Plain"))
    polygons = root.findall(f".//{NS}g[@class='node-note']/{NS}polygon")
    assert polygons[0].get("points") == "0.0,0.0 288.0,0.0 300.0,12.0 300.0,200.0 0.0,200.0"
    assert polygons[1].get("points") == "288.0,0.0 300.0,12.0 288.0,12.0"


FIXTURE = Path(__file__).parent / "data" / "nafv4.qea"


def _extract_node_tags(db_path, diagram_id, object_id):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{db_path}")
    try:
        diagram = extractor.extract_by_id(diagram_id)
    finally:
        extractor.close()
    return next(node.tags for node in diagram.nodes if node.object_id == object_id)


def test_tag_order_survives_propertyid_renumbering(tmp_path):
    # Class 'TemperatureMeasurement' (Object_ID 37, diagram 4) carries two
    # valued tagged values in the fixture; add a third so the node holds >=3
    # tags, then rebuild its t_objectproperties rows with renumbered,
    # reordered PropertyIDs the way a database rebuild reassigns them.
    db = tmp_path / "copy.qea"
    shutil.copyfile(FIXTURE, db)
    con = sqlite3.connect(db)
    con.execute(
        "insert into t_objectproperties (PropertyID, Object_ID, Property, Value, Notes, ea_guid) "
        "values (900, 37, 'unit', 'Celsius', null, '{00000900-0000-0000-0000-000000000037}')"
    )
    con.commit()
    con.close()
    tags = _extract_node_tags(db, 4, 37)
    assert len(tags) >= 3

    # Simulate the rebuild: delete the object's property rows and re-insert
    # them with new absolute ids whose PropertyID order flips the relative
    # order of the valued tags (minimum/exclusive_maximum swap).
    con = sqlite3.connect(db)
    rows = con.execute("select Property, Value, Notes, ea_guid from t_objectproperties where Object_ID=37").fetchall()
    con.execute("delete from t_objectproperties where Object_ID=37")
    rebuild_sequence = {"exclusive_maximum": 0, "minimum": 1, "unit": 2}
    rebuilt_order = sorted(rows, key=lambda row: rebuild_sequence.get(row[0], 3))
    for offset, (prop, value, notes, guid) in enumerate(rebuilt_order):
        con.execute(
            "insert into t_objectproperties (PropertyID, Object_ID, Property, Value, Notes, ea_guid) "
            "values (?, 37, ?, ?, ?, ?)",
            (5000 + offset, prop, value, notes, guid),
        )
    con.commit()
    con.close()
    assert _extract_node_tags(db, 4, 37) == tags
