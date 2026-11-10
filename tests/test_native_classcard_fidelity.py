"""KD-06 regression: EA object-instance class cards keep header and slots.

MIP diagrams place ``t_object`` rows with ``Object_Type='Object'`` whose Name
is NULL and whose slot values live in ``RunState`` (``@VAR;Variable=name;
Value=value;Op==;@ENDVAR;``), never in ``t_attribute``.  EA renders each such
card with a bold ``instance: Classifier`` header (``:Classifier`` when the
Name is NULL) and grey ``variable = value`` rows in RunState order without a
visibility glyph.  The extractor dropped classifier and slots, so cards
rendered blank; class attributes keep their ``+ name: Type`` format.
"""

import sqlite3
from pathlib import Path
from xml.etree import ElementTree as ET

from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import NativeDiagramExtractor
from eaidl.native_diagram_model import (
    NativeDiagram,
    NativeDiagramAttribute,
    NativeDiagramNode,
    NativeObjectStyle,
)
from eaidl.native_diagram_svg import render_svg

NS = "{http://www.w3.org/2000/svg}"
TEST_DB = Path(__file__).parent / "data" / "nafv4.qea"

# Tables the extractor touches while resolving one class diagram.
SCHEMA_TABLES = (
    "t_diagram",
    "t_diagramlinks",
    "t_diagramobjects",
    "t_object",
    "t_attribute",
    "t_connector",
    "t_objectproperties",
    "t_package",
    "t_xref",
)

RUNSTATE = (
    "@VAR;Variable=modelName;Value=Nautilus;Op==;@ENDVAR;"
    "@VAR;Variable=propellerQuantity;Value=[Unknown];Op==;@ENDVAR;"
    "@VAR;Variable=;Value=deleted;Op==;@ENDVAR;"
    "@VAR;Variable=reportableItemIdentifier;Value=EA24AB;Op==;@ENDVAR;"
)

EA_STYLE = NativeDiagramStyleConfig(ea_detail_nodes=True, respect_ea_colors=True)


def make_node(
    name="", object_type="Object", classifier_name=None, attributes=(), left=0, top=0, right=160, bottom=-140, **updates
):
    return NativeDiagramNode(
        object_id=updates.pop("object_id", 1),
        name=name,
        object_type=object_type,
        classifier_name=classifier_name,
        attributes=list(attributes),
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=updates.pop("style", NativeObjectStyle()),
        **updates,
    )


def make_diagram(nodes, name="Diagram", **updates):
    return NativeDiagram(
        diagram_id=1,
        name=name,
        diagram_type=updates.pop("diagram_type", "Class"),
        canvas_width=1000,
        canvas_height=800,
        nodes=list(nodes),
        **updates,
    )


def render(diagram, style=EA_STYLE):
    return ET.fromstring(render_svg(diagram, style=style))


def node_texts(root, object_id):
    group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='{object_id}']")
    assert group is not None, f"node group {object_id} missing"
    return [text.text for text in group.iter(f"{NS}text")]


def slot(name, value, position, slot_op="=="):
    return NativeDiagramAttribute(name=name, type=value, position=position, slot_op=slot_op)


def build_model_db(tmp_path, object_rows):
    """Minimal EA schema (from the nafv4 fixture) with the given Object rows.

    ``object_rows`` are tuples of ``(Object_ID, Name, Classifier, Classifier_guid,
    RunState)``; each gets a classifier class row 200 ids above when the FK is set.
    """
    db_path = tmp_path / "classcard.qea"
    source = sqlite3.connect(TEST_DB)
    db = sqlite3.connect(db_path)
    try:
        for (table,) in source.execute("select name from sqlite_master where type='table' order by name"):
            if table in SCHEMA_TABLES:
                sql = source.execute("select sql from sqlite_master where name=?", (table,)).fetchone()[0]
                db.execute(sql)
        db.execute("insert into t_package (Package_ID, Name) values (1, 'KD06')")
        db.execute(
            "insert into t_diagram (Diagram_ID, Package_ID, Diagram_Type, Name, cx, cy, ShowForeign)"
            " values (1, 1, 'Class', 'KD06', 1000, 800, 1)"
        )
        for object_id, name, classifier, classifier_guid, run_state in object_rows:
            if classifier:
                db.execute(
                    "insert into t_object (Object_ID, Name, Object_Type, Package_ID, ea_guid)"
                    " values (?, 'Vessel', 'Class', 1, ?)",
                    (classifier, "{CLS-%d}" % classifier),
                )
            elif classifier_guid == "{CLS-900}":  # the one guid the fixture can resolve.
                db.execute(
                    "insert into t_object (Object_ID, Name, Object_Type, Package_ID, ea_guid)"
                    " values (?, 'MaritimeMine', 'Class', 1, ?)",
                    (900, classifier_guid),
                )
            db.execute(
                "insert into t_object (Object_ID, Name, Object_Type, Package_ID, Stereotype,"
                " Classifier, Classifier_guid, RunState, ea_guid)"
                " values (?, ?, 'Object', 1, 'cls', ?, ?, ?, ?)",
                (object_id, name, classifier, classifier_guid, run_state, "{OBJ-%d}" % object_id),
            )
            db.execute(
                "insert into t_diagramobjects (Diagram_ID, Object_ID, RectLeft, RectTop, RectRight,"
                " RectBottom, Sequence) values (1, ?, 100, -160, 300, -300, 1)",
                (object_id,),
            )
        db.commit()
    finally:
        db.close()
        source.close()
    return db_path


def extract(db_path):
    extractor = NativeDiagramExtractor.from_url(f"sqlite:///{Path(db_path).as_posix()}")
    try:
        return extractor.extract_by_id(1)
    finally:
        extractor.close()


class TestExtractorObjectResolution:
    def test_classifier_fk_and_runstate_slots(self, tmp_path):
        diagram = extract(build_model_db(tmp_path, [(301, None, 501, None, RUNSTATE)]))
        node = next(n for n in diagram.nodes if n.object_id == 301)
        assert node.name == ""
        assert node.classifier_name == "Vessel"
        # Slots keep RunState order; the empty-Variable slot is dropped.
        assert [(a.name, a.type, a.slot_op, a.visibility, a.stereotype) for a in node.attributes] == [
            ("modelName", "Nautilus", "==", None, None),
            ("propellerQuantity", "[Unknown]", "==", None, None),
            ("reportableItemIdentifier", "EA24AB", "==", None, None),
        ]

    def test_classifier_guid_fallback_when_fk_unset(self, tmp_path):
        diagram = extract(build_model_db(tmp_path, [(302, "mm2", 0, "{CLS-900}", RUNSTATE)]))
        node = next(n for n in diagram.nodes if n.object_id == 302)
        assert node.name == "mm2"
        assert node.classifier_name == "MaritimeMine"

    def test_unresolvable_classifier_leaves_slots_present(self, tmp_path):
        diagram = extract(build_model_db(tmp_path, [(303, None, 0, "{MISSING}", "")]))
        node = next(n for n in diagram.nodes if n.object_id == 303)
        assert node.classifier_name is None
        assert node.attributes == []

    def test_end_to_end_render_from_db(self, tmp_path):
        diagram = extract(build_model_db(tmp_path, [(301, None, 501, None, RUNSTATE)]))
        texts = node_texts(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 301)
        assert ":Vessel" in texts
        assert "modelName = Nautilus" in texts


class TestObjectHeaderName:
    def test_null_name_renders_colon_classifier(self):
        node = make_node(classifier_name="Equipment", stereotype="cls")
        texts = node_texts(render(make_diagram([node])), 1)
        assert ":Equipment" in texts

    def test_named_instance_renders_instance_colon_classifier(self):
        node = make_node(name="mm2", classifier_name="MaritimeMine")
        texts = node_texts(render(make_diagram([node])), 1)
        assert "mm2: MaritimeMine" in texts

    def test_object_without_classifier_keeps_bare_name(self):
        node = make_node(name="inst")
        texts = node_texts(render(make_diagram([node])), 1)
        assert "inst" in texts


class TestSlotValueRows:
    def test_slots_render_equals_without_visibility_glyph(self):
        node = make_node(classifier_name="Equipment", attributes=[slot("markingColourCode", "[Unknown]", 0)])
        root = render(make_diagram([node]))
        group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='1']")
        rows = [text for text in group.iter(f"{NS}text") if text.text and "=" in text.text]
        assert [(float(text.get("x")), text.text) for text in rows] == [(5.0, "markingColourCode = [Unknown]")]

    def test_slots_keep_runstate_order(self):
        node = make_node(
            classifier_name="Equipment",
            attributes=[slot("zulu", "1", 0), slot("alpha", "2", 1), slot("mike", "3", 2)],
        )
        texts = node_texts(render(make_diagram([node])), 1)
        slot_lines = [text for text in texts if " = " in text]
        assert slot_lines == ["zulu = 1", "alpha = 2", "mike = 3"]

    def test_non_equals_op_is_rendered_verbatim(self):
        node = make_node(classifier_name="Equipment", attributes=[slot("count", "4", 0, slot_op="!=")])
        texts = node_texts(render(make_diagram([node])), 1)
        assert "count != 4" in texts

    def test_two_slot_rows_fit_small_card_with_compact_layout(self):
        # MIP diagram 140 stores these cards 62 px tall; EA shows both slot
        # rows with a 12 px header gap and 11 px pitch (the class-field
        # 14/13 layout clipped the second row at baseline 64 > 57).
        node = make_node(
            classifier_name="Equipment",
            attributes=[slot("categoryCode", "Left", 0), slot("angleNumber", "23", 1)],
            bottom=-62,
        )
        root = render(make_diagram([node]))
        group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='1']")
        rows = [text for text in group.iter(f"{NS}text") if text.text and "=" in text.text]
        assert [(text.text, float(text.get("y"))) for text in rows] == [
            ("categoryCode = Left", 49.0),
            ("angleNumber = 23", 60.0),
        ]
        assert all(float(text.get("y")) <= 62 - 2 for text in rows)

    def test_class_attributes_keep_the_14_13_layout(self):
        node = make_node(
            name="Vessel",
            object_type="Class",
            attributes=[
                NativeDiagramAttribute(name="draft", type="Length", position=0, visibility="Public"),
                NativeDiagramAttribute(name="name", type="String", position=1, visibility="Public"),
            ],
            bottom=-200,
        )
        root = render(make_diagram([node]))
        group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='1']")
        rows = [
            text
            for text in group.iter(f"{NS}text")
            if text.text and text.text != "+ " and ("draft" in text.text or "name:" in text.text)
        ]
        # Header 37 + 14 = 51, then 13 px pitch, unchanged by the slot layout.
        assert sorted((text.text, float(text.get("y"))) for text in rows) == [
            ("draft: Length", 51.0),
            ("name: String", 64.0),
        ]

    def test_class_attributes_keep_glyph_and_colon_format(self):
        node = make_node(
            name="Vessel",
            object_type="Class",
            attributes=[NativeDiagramAttribute(name="draft", type="Length", position=0, visibility="Public")],
        )
        root = render(make_diagram([node]))
        group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='1']")
        rows = [text for text in group.iter(f"{NS}text") if text.text and ("draft" in text.text or text.text == "+ ")]
        assert sorted(text.text for text in rows) == ["+ ", "draft: Length"]
        assert {float(text.get("x")) for text in rows} == {5.0, 22.0}


def build_inheritance_db(tmp_path, child_style, child_height=200, style_ex="SIA=1;"):
    """KD-05 fixture: Class Child (1 own attr) Generalizes Parent (2 attrs).

    Same DDL source as ``build_model_db``; ``child_style`` is the Child's
    stored ``t_diagramobjects.ObjectStyle``, ``style_ex`` the diagram
    ``StyleEx`` (SIA on by default, empty to test the AttInh precedence) and
    ``child_height`` the Child's stored box height (EA sizes class boxes to
    visible content: 200 px fits the grouped inherited block, an own-only box
    is 59 px tall).
    """
    db_path = tmp_path / "inheritance.qea"
    source = sqlite3.connect(TEST_DB)
    db = sqlite3.connect(db_path)
    try:
        for (table,) in source.execute("select name from sqlite_master where type='table' order by name"):
            if table in SCHEMA_TABLES:
                sql = source.execute("select sql from sqlite_master where name=?", (table,)).fetchone()[0]
                db.execute(sql)
        db.execute("insert into t_package (Package_ID, Name) values (1, 'KD05')")
        db.execute(
            "insert into t_diagram (Diagram_ID, Package_ID, Diagram_Type, Name, cx, cy, ShowForeign, StyleEx)"
            " values (1, 1, 'Class', 'KD05', 1000, 800, 1, ?)",
            (style_ex,),
        )
        for object_id, name in ((20, "Parent"), (21, "Child")):
            db.execute(
                "insert into t_object (Object_ID, Name, Object_Type, Package_ID, ea_guid) values (?, ?, 'Class', 1, ?)",
                (object_id, name, "{OBJ-%d}" % object_id),
            )
            # EA stores Y negative with RectTop the larger number; the Child
            # box carries the caller's stored height, the Parent is 200 tall.
            height = child_height if object_id == 21 else 200
            db.execute(
                "insert into t_diagramobjects (Diagram_ID, Object_ID, RectLeft, RectTop, RectRight,"
                " RectBottom, Sequence, ObjectStyle) values (1, ?, 100, -60, 300, ?, ?, ?)",
                (object_id, -60 - height, object_id, "DUID=OBJ%02d;HideIcon=0;" % object_id),
            )
        db.execute(
            "insert into t_attribute (Object_ID, Name, Type, Scope, Stereotype, LowerBound,"
            " UpperBound, Pos) values (20, 'alpha', 'string', 'Public', 'optional', '0', '1', 1)"
        )
        db.execute(
            "insert into t_attribute (Object_ID, Name, Type, Scope, Pos) values (20, 'beta', 'int', 'Public', 2)"
        )
        db.execute(
            "insert into t_attribute (Object_ID, Name, Type, Scope, Pos) values (21, 'own', 'string', 'Public', 1)"
        )
        db.execute(
            "insert into t_connector (Connector_ID, Connector_Type, Start_Object_ID, End_Object_ID)"
            " values (1, 'Generalization', 21, 20)"
        )
        db.execute("update t_diagramobjects set ObjectStyle = ? where Object_ID = 21", (child_style,))
        db.commit()
    finally:
        db.close()
        source.close()
    return db_path


class TestInheritedAttributeEmission:
    """KD-05: explicit AttInh wins; an absent AttInh defers to diagram SIA."""

    def test_style_without_attinh_flag_emits_parent_rows(self, tmp_path):
        diagram = extract(build_inheritance_db(tmp_path, "DUID=OBJ21;HideIcon=0;"))
        child = next(n for n in diagram.nodes if n.object_id == 21)
        # Absent AttInh on the SIA=1 diagram resolves to "show".
        assert child.style.show_inherited_attrs is True
        assert len(child.attributes) == 3
        inherited = [attr for attr in child.attributes if attr.inherited_from]
        assert sorted(attr.name for attr in inherited) == ["alpha", "beta"]
        assert {attr.inherited_from for attr in inherited} == {"Parent"}
        assert {attr.inheritance_depth for attr in inherited} == {1}

    def test_rendered_child_card_shows_parent_block(self, tmp_path):
        diagram = extract(build_inheritance_db(tmp_path, "DUID=OBJ21;HideIcon=0;"))
        texts = node_texts(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 21)
        assert "::Parent" in texts
        assert "«optional»" in texts
        assert "alpha: string [0..1]" in texts
        assert "beta: int" in texts
        assert "own: string" in texts

    def test_no_flag_and_no_sia_hides_parent_rows(self, tmp_path):
        """Precedence rule 3: absent AttInh on a diagram without SIA hides."""
        diagram = extract(build_inheritance_db(tmp_path, "DUID=OBJ21;HideIcon=0;", style_ex="DUID=DIAG1;"))
        child = next(n for n in diagram.nodes if n.object_id == 21)
        assert child.style.show_inherited_attrs is False
        assert [attr.name for attr in child.attributes] == ["own"]
        texts = node_texts(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 21)
        assert "::Parent" not in texts
        assert "own: string" in texts

    def test_attinh_zero_suppresses_parent_rows(self, tmp_path):
        """Precedence rule 1: AttInh=0 hides even on a diagram with SIA=1."""
        diagram = extract(build_inheritance_db(tmp_path, "DUID=OBJ21;AttInh=0;HideIcon=0;"))
        child = next(n for n in diagram.nodes if n.object_id == 21)
        assert [attr.name for attr in child.attributes] == ["own"]
        texts = node_texts(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 21)
        assert "::Parent" not in texts
        assert "beta: int" not in texts

    def test_attinh_one_emits_parent_rows(self, tmp_path):
        """Precedence rule 2: explicit AttInh=1 shows without diagram SIA."""
        diagram = extract(build_inheritance_db(tmp_path, "DUID=OBJ21;AttInh=1;HideIcon=0;", style_ex=""))
        child = next(n for n in diagram.nodes if n.object_id == 21)
        assert child.style.show_inherited_attrs is True
        assert len(child.attributes) == 3
        texts = node_texts(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 21)
        assert "::Parent" in texts
        assert "beta: int" in texts

    def test_small_stored_box_hides_parent_block(self, tmp_path):
        """EA-sized-box rule: a box sized to own rows alone never shows the
        inherited block, even with no AttInh flag in the object style."""
        diagram = extract(build_inheritance_db(tmp_path, "DUID=OBJ21;HideIcon=0;", child_height=60))
        child = next(n for n in diagram.nodes if n.object_id == 21)
        # The extractor still carries the inherited rows...
        assert len(child.attributes) == 3
        assert sorted(attr.name for attr in child.attributes if attr.inherited_from) == ["alpha", "beta"]
        # ...but the inherited block's last baseline exceeds the stored 60 px
        # box by far more than EA's export resize at the original spacing (110
        # vs 74) and overfits it at the compact one (97 vs 55), so the
        # renderer drops it back to the own-only layout.
        texts = node_texts(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 21)
        assert "::Parent" not in texts
        assert "«optional»" not in texts
        assert "alpha: string [0..1]" not in texts
        assert "beta: int" not in texts
        assert "own: string" in texts
        # The box keeps its stored height: no growth from inherited rows.
        group = ET.fromstring(render_svg(diagram, style=EA_STYLE)).find(
            f".//{NS}g[@class='node-class'][@data-object-id='21']"
        )
        body = group.findall(f"{NS}rect")[-1]
        assert float(body.get("height")) == 60


def build_genlink_db(tmp_path, genlinks):
    """KD-07 fixture: Class ScalarOperands with ``t_object.GenLinks`` = ``genlinks``."""
    db_path = tmp_path / "genlink.qea"
    source = sqlite3.connect(TEST_DB)
    db = sqlite3.connect(db_path)
    try:
        for (table,) in source.execute("select name from sqlite_master where type='table' order by name"):
            if table in SCHEMA_TABLES:
                sql = source.execute("select sql from sqlite_master where name=?", (table,)).fetchone()[0]
                db.execute(sql)
        db.execute("insert into t_package (Package_ID, Name) values (1, 'KD07')")
        db.execute(
            "insert into t_diagram (Diagram_ID, Package_ID, Diagram_Type, Name, cx, cy, ShowForeign)"
            " values (1, 1, 'Class', 'KD07', 1000, 800, 1)"
        )
        db.execute(
            "insert into t_object (Object_ID, Name, Object_Type, Package_ID, GenLinks, ea_guid)"
            " values (31, 'ScalarOperands', 'Class', 1, ?, '{OBJ-31}')",
            (genlinks,),
        )
        db.execute(
            "insert into t_diagramobjects (Diagram_ID, Object_ID, RectLeft, RectTop, RectRight,"
            " RectBottom, Sequence, ObjectStyle) values (1, 31, 100, -160, 300, -300, 1,"
            " 'DUID=OBJ31;HideIcon=0;')"
        )
        db.commit()
    finally:
        db.close()
        source.close()
    return db_path


class TestGenLinkAnnotations:
    """KD-07: EA draws t_object.GenLinks Parent= entries on the class card."""

    @staticmethod
    def _group(root, object_id):
        group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='{object_id}']")
        assert group is not None, f"node group {object_id} missing"
        return group

    @staticmethod
    def _text(group, text):
        for element in group.iter(f"{NS}text"):
            if element.text == text:
                return element
        raise AssertionError(f"text {text!r} missing")

    def test_extractor_reads_compound_parent(self, tmp_path):
        diagram = extract(build_genlink_db(tmp_path, "Parent=sequence<ScalarExpression>;"))
        node = next(n for n in diagram.nodes if n.object_id == 31)
        assert node.genlink_parent == "sequence<ScalarExpression>"

    def test_compound_renders_italic_line_above_name(self, tmp_path):
        diagram = extract(build_genlink_db(tmp_path, "Parent=sequence<ScalarExpression>;"))
        group = self._group(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 31)
        annotation = self._text(group, "sequence<ScalarExpression>")
        assert annotation.get("font-style") == "italic"
        name = self._text(group, "ScalarOperands")
        assert float(annotation.get("y")) < float(name.get("y"))

    def test_plain_renders_right_aligned_corner_tag(self, tmp_path):
        diagram = extract(build_genlink_db(tmp_path, "Parent=string;"))
        node = next(n for n in diagram.nodes if n.object_id == 31)
        assert node.genlink_parent == "string"
        group = self._group(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 31)
        corner = self._text(group, "string")
        assert corner.get("text-anchor") == "end"
        assert corner.get("font-style") == "italic"

    def test_missing_genlinks_renders_nothing_extra(self, tmp_path):
        diagram = extract(build_genlink_db(tmp_path, None))
        node = next(n for n in diagram.nodes if n.object_id == 31)
        assert node.genlink_parent is None
        texts = node_texts(ET.fromstring(render_svg(diagram, style=EA_STYLE)), 31)
        assert texts == ["ScalarOperands"]


def build_enum_db(tmp_path):
    """KD-12 fixture: Enumeration with three literal rows (Name and Pos only).

    Rows are inserted out of Pos order (and in an order that differs from
    the alphabetical class-field sort) to prove both the load and the render
    follow ``t_attribute.Pos``.
    """
    db_path = tmp_path / "enum.qea"
    source = sqlite3.connect(TEST_DB)
    db = sqlite3.connect(db_path)
    try:
        for (table,) in source.execute("select name from sqlite_master where type='table' order by name"):
            if table in SCHEMA_TABLES:
                sql = source.execute("select sql from sqlite_master where name=?", (table,)).fetchone()[0]
                db.execute(sql)
        db.execute("insert into t_package (Package_ID, Name) values (1, 'KD12')")
        db.execute(
            "insert into t_diagram (Diagram_ID, Package_ID, Diagram_Type, Name, cx, cy, ShowForeign)"
            " values (1, 1, 'Class', 'KD12', 1000, 800, 1)"
        )
        db.execute(
            "insert into t_object (Object_ID, Name, Object_Type, Package_ID, ea_guid)"
            " values (60, 'SensorTypeEnum', 'Enumeration', 1, '{OBJ-60}')"
        )
        db.execute(
            "insert into t_diagramobjects (Diagram_ID, Object_ID, RectLeft, RectTop, RectRight,"
            " RectBottom, Sequence, ObjectStyle) values (1, 60, 100, -160, 300, -300, 1,"
            " 'DUID=OBJ60;HideIcon=0;')"
        )
        for pos, name in ((2, "ACOUSTIC"), (3, "LIGHT"), (1, "RADIO")):
            db.execute("insert into t_attribute (Object_ID, Name, Pos) values (60, ?, ?)", (name, pos))
        db.commit()
    finally:
        db.close()
        source.close()
    return db_path


class TestEnumerationAndUnionBodies:
    """KD-12/KD-13: EA enum literal compartments and union member listings."""

    def test_extractor_loads_enum_literals_in_pos_order(self, tmp_path):
        diagram = extract(build_enum_db(tmp_path))
        node = next(n for n in diagram.nodes if n.object_id == 60)
        assert [attr.name for attr in node.attributes] == ["RADIO", "ACOUSTIC", "LIGHT"]
        # Literals are Name-only rows: Type NULL loads as '', no Stereotype.
        assert all(attr.type == "" and attr.stereotype is None for attr in node.attributes)

    def test_enum_card_renders_literal_rows_in_pos_order(self, tmp_path):
        diagram = extract(build_enum_db(tmp_path))
        group = ET.fromstring(render_svg(diagram, style=EA_STYLE)).find(
            f".//{NS}g[@class='node-class'][@data-object-id='60']"
        )
        assert group is not None
        rows = [
            (text.text, float(text.get("y")))
            for text in group.iter(f"{NS}text")
            if text.text in ("RADIO", "ACOUSTIC", "LIGHT")
        ]
        # Header 37 + 14, pitch 13, in t_attribute.Pos order.
        assert rows == [("RADIO", 211.0), ("ACOUSTIC", 224.0), ("LIGHT", 237.0)]
        # Untyped literal rows carry no ': Type' separator but keep the glyph.
        assert all(":" not in text for text, _ in rows)
        assert "+ " in [text.text for text in group.iter(f"{NS}text")]

    def test_union_members_render_as_plain_lines(self):
        members = ["ConstraintEnumerationValue", "ConstraintRangeValue", "ConstraintBooleanValue"]
        node = make_node(
            name="ConstraintValue",
            object_type="Class",
            stereotype="union",
            note_text="Union members: " + " | ".join(members),
        )
        root = render(make_diagram([node]))
        group = root.find(f".//{NS}g[@class='node-class'][@data-object-id='1']")
        assert group is not None
        rows = sorted(
            ((text.text, float(text.get("x")), float(text.get("y"))) for text in group.iter(f"{NS}text")),
            key=lambda row: row[2],
        )
        member_rows = [row for row in rows if row[0] in members]
        # Plain text at x+5, first baseline header+14, pitch 13 — the class
        # field layout without any visibility glyph.
        assert [row[0] for row in member_rows] == members
        assert {row[1] for row in member_rows} == {5.0}
        assert [row[2] for row in member_rows] == [51.0, 64.0, 77.0]
        assert "+ " not in [text.text for text in group.iter(f"{NS}text")]

    def test_union_stereotype_without_note_renders_nothing_extra(self):
        node = make_node(name="U", object_type="Class", stereotype="union")
        texts = node_texts(render(make_diagram([node])), 1)
        assert set(texts) == {"«union»", "U"}

    def test_idlunion_card_without_note_renders_unchanged(self):
        node = make_node(name="U", object_type="Class", stereotype="idlUnion")
        texts = node_texts(render(make_diagram([node])), 1)
        assert set(texts) == {"«idlUnion»", "U"}

    def test_idlunion_with_union_note_renders_no_members(self):
        node = make_node(name="U", object_type="Class", stereotype="idlUnion", note_text="Union members: A | B | C")
        texts = node_texts(render(make_diagram([node])), 1)
        assert "A" not in texts
        assert "B" not in texts
        assert "C" not in texts
