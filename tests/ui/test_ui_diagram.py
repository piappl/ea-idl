import re

import pytest

from eacore.records import Record, Ref
from eaedit import Session
from eaedit.ops import OPERATIONS
from eaedit.diagrams.render import render_working
from eaedit.diagrams.geometry import from_ea
from eaedit.resolve import guid_of
from eaedit.ui.read import details, diagram

IDENT = "Model::core::data::identifier"
MESSAGE = "Model::core::message::message"
HEADER = "Model::core::message::header"


@pytest.fixture
def s(model_copy):
    return Session.open(model_copy, focus=[], policy="off")


def _g(s, name):
    return guid_of(s.working.resolve(s.find(name, kinds=("diagram",))))


def _links(s, guid):
    d = s.working.resolve(s.find(guid, kinds=("diagram",)))
    return [r for r in s.working.records("t_diagramlinks") if r.values.get("attr_diagramid") == Ref("t_diagram", d.key)]


def _tamper(s, monkeypatch, change):
    """Apply ``change(session)`` inside a throwaway operation: put and drop only work while one runs."""
    monkeypatch.setitem(OPERATIONS, "test_tamper", lambda session: change(session))
    s.run("test_tamper")


def test_identifier_diagram_objects(s):
    v = diagram(s, _g(s, IDENT))
    assert len(v.objects) == 5
    assert v.type and v.editable is True
    by_name = {o.name: o for o in v.objects}
    assert by_name["IdentifierOrName"].rect == (142, 193, 313, 263)
    assert sum(o.kind == "Note" for o in v.objects) == 1


def test_objects_carry_their_duid(s):
    """The canvas names a placement by its DUID: an element placed twice is otherwise ambiguous to the ops."""
    guid = _g(s, IDENT)
    v = diagram(s, guid)
    duids = [o.duid for o in v.objects]
    assert all(d and re.fullmatch(r"[0-9A-F]{8}", d) for d in duids)
    assert len(set(duids)) == len(duids)
    moved = next(o for o in v.objects if o.name == "IdentifierOrName")
    left, t, r, b = moved.rect
    s.run("set_bounds", diagram=guid, element=moved.duid, rect=[left + 8, t, r + 8, b])
    assert next(o for o in diagram(s, guid).objects if o.duid == moved.duid).rect == (left + 8, t, r + 8, b)


def test_diagram_packages(s):
    """The diagram's own package first, then every package owning an element shown on it: a canvas session's focus."""

    def pkg(name):
        return guid_of(s.working.resolve(s.find(name, kinds=("package",))))

    v = diagram(s, _g(s, IDENT))
    assert v.packages == [pkg("Model::core::data"), pkg("Model::core::common::types")]
    l7 = next(guid_of(d) for d in s.working.records("t_diagram") if d.values.get("attr_name") == "L7")
    assert diagram(s, l7).packages[0] == pkg("Model::L7")
    assert pkg("Model::core::message") in diagram(s, l7).packages


def test_notes_on_shapes(s):
    """With the view option on, every class shows its notes as a placement set to show them does (Notes=1)."""
    header = _g(s, HEADER)
    off = {o.name: o for o in diagram(s, header).objects}
    on = {o.name: o for o in diagram(s, header, notes_on_shapes=True).objects}
    assert not any(c.kind == "notes" for o in off.values() for c in o.compartments)
    notes = [c for c in on["MessageHeader"].compartments if c.kind == "notes"]
    assert [r.text for r in notes[0].rows] == ["Message header"]
    assert on["MessageHeader"].drawn_height >= off["MessageHeader"].drawn_height
    # a diagram note is not a class: unchanged
    assert all(o.compartments == [] for o in on.values() if o.kind == "Note")


def test_message_diagram_counts(s):
    assert len(diagram(s, _g(s, MESSAGE)).objects) == 14


def test_sequence_diagram_draws_messages_not_lines(s):
    seq = [d for d in s.working.records("t_diagram") if d.values.get("attr_diagram_type") == "Sequence"]
    assert seq
    v = diagram(s, guid_of(seq[0]))
    assert v.editable is True
    assert all(line.type != "Sequence" for line in v.lines)
    assert len(v.messages) == 3


def test_hidden_link_not_drawn(s):
    guid = _g(s, IDENT)
    before = {line.connector for line in diagram(s, guid).lines}
    assert len(before) >= 2
    victim = sorted(before)[0]
    s.run("hide_connector", diagram=guid, connector=victim)
    after = {line.connector for line in diagram(s, guid).lines}
    assert after == before - {victim}


def test_unlinked_connector_still_drawn(s, monkeypatch):
    guid = _g(s, IDENT)
    links = _links(s, guid)
    assert links
    row = links[0]
    conn = guid_of(s.working.resolve(row.values["attr_connectorid"]))
    _tamper(s, monkeypatch, lambda session: session.drop("t_diagramlinks", row.key))
    assert conn in {line.connector for line in diagram(s, guid).lines}


def test_dangling_object(s, monkeypatch):
    guid = _g(s, IDENT)
    d = s.working.resolve(s.find(guid, kinds=("diagram",)))
    obj = next(
        r for r in s.working.records("t_diagramobjects") if r.values.get("attr_diagram_id") == Ref("t_diagram", d.key)
    )
    changed = Record(obj.table, obj.key, {**obj.values, "attr_object_id": "999999"}, obj.rid)
    _tamper(s, monkeypatch, lambda session: session.put(changed))
    v = diagram(s, guid)
    assert len(v.objects) == 5
    dangling = [o for o in v.objects if o.element is None]
    assert len(dangling) == 1
    assert dangling[0].kind == "Unknown"
    assert dangling[0].rect == from_ea(obj.values)
    assert dangling[0].off_diagram == 0


def test_off_diagram_badge(s):
    v = diagram(s, _g(s, MESSAGE))
    placed = {o.element for o in v.objects if o.element}
    conns = list(s.working.records("t_connector"))

    def expected(el_guid):
        ref = Ref("t_object", s.working.resolve(s.find(el_guid)).key)
        n = 0
        for c in conns:
            a, b = c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id")
            if ref not in (a, b):
                continue
            other = b if a == ref else a
            other_rec = s.working.resolve(other) if isinstance(other, Ref) else None
            if other_rec is None or guid_of(other_rec) not in placed:
                n += 1
        return n

    counts = {o.element: o.off_diagram for o in v.objects if o.element}
    assert any(n >= 1 for n in counts.values())
    for el, n in counts.items():
        assert n == expected(el)


def _group(svg, gid):
    m = re.search(rf'<g id="{gid}".*?(?=<g id="|</svg>)', svg, re.S)
    return m.group(0) if m else ""


def test_matches_server_svg(s):
    editable = [guid_of(d) for d in s.working.records("t_diagram") if diagram(s, guid_of(d)).editable]
    assert len(editable) >= 3
    for guid in editable:
        v = diagram(s, guid)
        svg = render_working(s, [guid])[guid].svg
        # a sequence diagram has its shapes in their own groups, and its NoteLinks in "note-connectors"
        sequence = v.type == "Sequence"
        groups = ("fragments", "lifelines", "notes") if sequence else ("nodes",)
        shapes = "".join(_group(svg, g) for g in groups)
        rects = dict(re.findall(r'data-ea-guid="([^"]+)"[^>]*?data-ea-rect="([^"]+)"', shapes))
        assert rects
        by_el = {o.element: o for o in v.objects if o.element}
        for g, r in rects.items():
            assert ",".join(map(str, by_el[g].rect)) == r
        lines = _group(svg, "note-connectors" if sequence else "connectors")
        drawn = set(re.findall(r'data-ea-guid="([^"]+)"[^>]*?data-ea-hidden="0"', lines))
        assert drawn == {line.connector for line in v.lines}


def test_stereotypes_match_details(s):
    """Every element on every diagram lists the same stereotypes as its properties; some have two or more."""
    multi = 0
    for d in s.working.records("t_diagram"):
        for o in diagram(s, guid_of(d)).objects:
            if o.element:
                assert o.stereotypes == details(s, o.element).stereotypes
                multi += len(o.stereotypes) > 1
    assert multi


def _svg_nodes(s, name):
    """Per element GUID, the server SVG node's first fill and its text lines."""
    svg = next(iter(render_working(s, [name]).values())).svg
    nodes = {}
    for m in re.finditer(r'<g class="node-[^"]*"[^>]*data-ea-guid="([^"]+)"[^>]*>(.*?)</g>', svg, re.S):
        fill = re.search(r'<(?:rect|polygon)[^>]*fill="(#[0-9a-f]{6})"', m.group(2))
        texts = re.findall(r"<text[^>]*>([^<]*)</text>", m.group(2))
        nodes[m.group(1)] = (fill.group(1) if fill else None, texts)
    return nodes


@pytest.mark.parametrize("name", [IDENT, MESSAGE])
def test_fill_matches_renderer(s, name):
    svg = _svg_nodes(s, name)
    classes = [o for o in diagram(s, _g(s, name)).objects if o.kind == "Class"]
    assert classes
    for o in classes:
        assert o.fill is not None
        assert o.fill == svg[o.element][0], o.name


def test_data_element_fill_is_naf_orange(s):
    by_name = {o.name: o for o in diagram(s, _g(s, IDENT)).objects}
    assert by_name["IdentifierOrName"].fill == "#ef7d00"


def test_line_direction_is_connector_direction(s):
    v = diagram(s, _g(s, IDENT))
    for line in v.lines:
        conn = s.working.get("t_connector", line.connector)
        assert line.direction == conn.values.get("attr_direction")
    assert {line.direction for line in v.lines} >= {"Source -> Destination", "Unspecified"}


@pytest.mark.parametrize("name", [IDENT, MESSAGE])
def test_display_name_matches_svg(s, name):
    svg = _svg_nodes(s, name)
    names = {}
    for o in diagram(s, _g(s, name)).objects:
        if o.kind == "Class":
            assert o.display_name in svg[o.element][1], (o.display_name, svg[o.element][1])
            names[o.name] = o.display_name
    if name == IDENT:
        assert names["Name"] == "types::Name"
        assert names["IdentifierOrName"] == "IdentifierOrName"


def test_editable_whatever_kinds_it_shows(s):
    assert diagram(s, _g(s, "Model::p2::p2")).editable is True  # holds Parts: generic boxes
    assert diagram(s, _g(s, "Model::p6::p6")).editable is True  # a Sequence diagram
    assert diagram(s, _g(s, IDENT)).editable is True
    assert diagram(s, _g(s, HEADER)).editable is True


#: Every nafv4 diagram the canvas draws: all of them, the Sequence diagram (p6) too.
CANVAS_DIAGRAMS = {
    "identifier",
    "header",
    "L7",
    "flexible",
    "message",
    "measurement",
    "sequences",
    "uuid",
    "recursion",
    "p2",
    "p6",
}


def test_editable_diagrams(s):
    """Compartments come from the server now: the diagrams with stereotype groups and inherited attributes
    (message, measurement, ...) are drawn on the canvas too."""
    editable = {d.values.get("attr_name") for d in s.working.records("t_diagram") if diagram(s, guid_of(d)).editable}
    assert editable == CANVAS_DIAGRAMS


#: The canvas end kind of each marker the server SVG draws.
_MARKER_ENDS = {
    "arrow-open": "arrow",
    "arrow-open-start": "arrow",
    "arrow-generalization": "triangle",
    "arrow-control": "filled-arrow",
    "arrow-information": "arrow",
    "arrow-state": "arrow",
    "diamond-open-start": "diamond",
    "diamond-open-end": "diamond",
    "diamond-filled-start": "filled-diamond",
    "diamond-filled-end": "filled-diamond",
}
_SIGNS = ("+ ", "- ", "# ", "~ ")


def _merged(texts):
    """SVG texts with each visibility sign joined to its attribute label, as a compartment row holds them."""
    out = []
    for t in texts:
        if out and out[-1] in _SIGNS:
            out[-1] += t
        else:
            out.append(t)
    return out


def _short(name):
    return name.rsplit("::", 1)[-1]


def _assert_parity(s, guid):
    """The canvas data equals the server SVG: per object its header texts, its compartment texts in order and its
    drawn box height; per line its end markers."""
    v = diagram(s, guid)
    svg = render_working(s, [guid])[guid].svg
    groups = {
        m.group(1): m.group(2)
        for m in re.finditer(
            r'<g class="(?:node-[^"]*|lifeline|fragment)"[^>]*data-ea-guid="([^"]+)"[^>]*>(.*?)</g>', svg, re.S
        )
    }
    checked = 0
    for o in v.objects:
        if o.element is None or o.kind == "Note":
            assert o.compartments == []
            continue
        body = groups[o.element]
        if o.shape in ("lifeline", "fragment"):  # the head's or the tab's text, no compartments
            assert re.findall(r"<text[^>]*>([^<]*)</text>", body) == [o.display_name], o.name
            assert o.compartments == []
            checked += 1
            continue
        texts = _merged(re.findall(r"<text[^>]*>([^<]*)</text>", body))
        rows = [t for c in o.compartments for t in ([c.title] if c.title else []) + [r.text for r in c.rows]]
        header = texts[: len(texts) - len(rows)]
        assert texts[len(header) :] == rows, (o.name, texts, rows)
        stereo = [f"«{','.join(_short(n) for n in o.stereotypes)}»"] if o.stereotypes else []
        names = header[(1 if o.parent_name else 0) + len(stereo) :]
        assert header == ([o.parent_name] if o.parent_name else []) + stereo + names, (o.name, header)
        assert " ".join(names) == o.display_name, (o.name, header)
        height = re.search(r'<rect [^>]*height="([^"]+)"', body).group(1)
        assert float(height) == o.drawn_height, o.name
        for c in o.compartments:
            for r in c.rows:
                if c.kind != "notes":
                    assert r.attribute is not None and r.text[:2] in _SIGNS
        checked += 1
    connectors = {
        m.group(1): m.group(2)
        for m in re.finditer(r'<g class="connector"[^>]*data-ea-guid="([^"]+)"[^>]*>(.*?)</g>', svg, re.S)
    }
    for line in v.lines:
        path = re.search(r"<path [^>]*>", connectors[line.connector]).group(0)
        ends = []
        for side in ("start", "end"):
            m = re.search(rf'marker-{side}="url\(#([^)]+)\)"', path)
            ends.append(_MARKER_ENDS[m.group(1)] if m else "none")
        assert [line.source_end.kind, line.target_end.kind] == ends, (line.connector, line.type)
        dash = re.search(r'stroke-dasharray="([^"]+)"', path)
        assert line.dash == (dash.group(1) if dash else None), (line.connector, line.type)
    return v, checked


def test_compartments_and_ends_match_server_svg(s):
    """Over every diagram the canvas draws: compartment texts, header texts, box heights and end markers."""
    rows = groups = 0
    for d in s.working.records("t_diagram"):
        if d.values.get("attr_name") not in CANVAS_DIAGRAMS:
            continue
        v, checked = _assert_parity(s, guid_of(d))
        assert checked
        rows += sum(len(c.rows) for o in v.objects for c in o.compartments)
        groups += sum(c.kind == "stereotype-group" for o in v.objects for c in o.compartments)
    assert rows > 50 and groups > 3


def test_message_compartments(s):
    by_name = {o.name: o for o in diagram(s, _g(s, MESSAGE)).objects}
    data = by_name["DataMessage"]
    assert diagram(s, _g(s, MESSAGE)).editable
    inherited = [c for c in data.compartments if c.title == "::Message"]
    assert inherited and inherited[0].kind == "attributes"
    assert [r.text for r in inherited[0].rows] == [
        "+ header: MessageHeader",
        "+ nationality: Nationality",
        "+ uuid: AnyGUID",
    ]
    store = by_name["Store"]
    assert [c.kind for c in store.compartments] == ["attributes", "stereotype-group"]
    assert store.compartments[1].title == "«optional»"
    assert store.compartments[0].rows[0].text == "+ one: Identifier"
    assert store.compartments[0].rows[1].text == "+ sequence_bound: Identifier [1..5]"
    # on L7 EA grows DataMessage's box for its inherited rows; the stored placement is left as it is
    l7 = next(guid_of(d) for d in s.working.records("t_diagram") if d.values.get("attr_name") == "L7")
    grown = next(o for o in diagram(s, l7).objects if o.name == "DataMessage")
    assert grown.drawn_height > grown.rect[3] - grown.rect[1]


def test_message_ends(s):
    lines = diagram(s, _g(s, MESSAGE)).lines
    kinds = {(line.type, line.source_end.kind, line.target_end.kind) for line in lines}
    assert ("Generalization", "none", "triangle") in kinds
    assert any(t == "Association" and "arrow" in (a, b) for t, a, b in kinds)


def _replace(s, monkeypatch, record, **values):
    changed = Record(record.table, record.key, {**record.values, **values}, record.rid)
    _tamper(s, monkeypatch, lambda session: session.put(changed))


def _ident_placement(s, name):
    d = s.working.resolve(s.find(_g(s, IDENT), kinds=("diagram",)))
    element = s.working.resolve(s.find(name, kinds=("element",)))
    return next(
        r
        for r in s.working.records("t_diagramobjects")
        if r.values.get("attr_diagram_id") == Ref("t_diagram", d.key)
        and r.values.get("attr_object_id") == Ref("t_object", element.key)
    )


def _ident_attribute(s):
    element = s.working.resolve(s.find("Model::core::data::IdentifierOrName", kinds=("element",)))
    return next(
        a
        for a in s.working.records("t_attribute")
        if a.values.get("attr_object_id") == Ref("t_object", element.key) and a.values.get("attr_name") == "identifier"
    )


def test_hidden_attributes(s, monkeypatch):
    d = s.working.resolve(s.find(_g(s, IDENT), kinds=("diagram",)))
    _replace(s, monkeypatch, d, attr_pdata=(d.values.get("attr_pdata") or "").replace("HideAtts=0", "HideAtts=1"))
    assert "HideAtts=1" in s.working.get(d.table, d.key).values["attr_pdata"]
    v, _ = _assert_parity(s, _g(s, IDENT))
    assert v.editable is True
    assert all(o.compartments == [] for o in v.objects)


@pytest.mark.parametrize("flag", ["AttPub=0", "AttPri=0", "AttPro=0", "AttPkg=0", "AttInh=1", "Notes=1"])
def test_filtered_attributes(s, monkeypatch, flag):
    row = _ident_placement(s, "Model::core::data::IdentifierOrName")
    _replace(s, monkeypatch, row, attr_objectstyle=(row.values.get("attr_objectstyle") or "") + flag + ";")
    v, _ = _assert_parity(s, _g(s, IDENT))
    assert v.editable is True
    ion = next(o for o in v.objects if o.name == "IdentifierOrName")
    if flag == "AttPub=0":
        assert ion.compartments == []


def test_notes_compartment(s, monkeypatch):
    """A placement with ``Notes=1`` shows its class notes, wrapped, below the attributes."""
    row = _ident_placement(s, "Model::core::data::IdentifierOrName")
    element = s.working.resolve(s.find("Model::core::data::IdentifierOrName", kinds=("element",)))
    _replace(
        s,
        monkeypatch,
        row,
        attr_objectstyle=(row.values.get("attr_objectstyle") or "") + "Notes=1;",
        attr_rectbottom=row.values["attr_rectbottom"] - 80,
    )
    _replace(s, monkeypatch, element, attr_note="Either an identifier or a name, " * 3)
    v, _ = _assert_parity(s, _g(s, IDENT))
    ion = next(o for o in v.objects if o.name == "IdentifierOrName")
    assert ion.compartments[-1].kind == "notes"
    assert len(ion.compartments[-1].rows) > 1
    assert all(r.attribute is None for r in ion.compartments[-1].rows)


@pytest.mark.parametrize("scope", ["Private", "Protected", "Package"])
def test_non_public_attribute(s, monkeypatch, scope):
    _replace(s, monkeypatch, _ident_attribute(s), attr_scope=scope)
    v, _ = _assert_parity(s, _g(s, IDENT))
    ion = next(o for o in v.objects if o.name == "IdentifierOrName")
    sign = {"Private": "-", "Protected": "#", "Package": "~"}[scope]
    assert f"{sign} identifier: Identifier" in [r.text for c in ion.compartments for r in c.rows]


def test_stereotyped_attribute(s, monkeypatch):
    _replace(s, monkeypatch, _ident_attribute(s), attr_stereotype="optional")
    v, _ = _assert_parity(s, _g(s, IDENT))
    ion = next(o for o in v.objects if o.name == "IdentifierOrName")
    assert [(c.kind, c.title) for c in ion.compartments] == [("attributes", None), ("stereotype-group", "«optional»")]
    attribute = guid_of(_ident_attribute(s))
    assert ion.compartments[1].rows[0].attribute == attribute


def test_parent_name_when_general_class_is_not_placed(s):
    s.run("remove_from_diagram", diagram=_g(s, MESSAGE), element="Model::core::message::Message")
    v, _ = _assert_parity(s, _g(s, MESSAGE))
    assert next(o for o in v.objects if o.name == "DataMessage").parent_name == "Message"


@pytest.mark.parametrize(
    ("values", "ends"),
    [
        ({"attr_connector_type": "Aggregation"}, ("none", "diamond")),
        ({"attr_connector_type": "Composition"}, ("none", "filled-diamond")),
        ({"attr_sourceisaggregate": 2}, ("filled-diamond", "none")),
        ({"attr_sourceisaggregate": 1, "attr_destisaggregate": 0}, ("diamond", "none")),
        ({"attr_direction": "Bi-Directional", "attr_sourcestyle": None, "attr_deststyle": None}, ("arrow", "arrow")),
        ({"attr_direction": "Unspecified", "attr_deststyle": "Navigable=Navigable;"}, ("none", "arrow")),
        ({"attr_direction": "Source -> Destination", "attr_deststyle": "Navigable=Non-Navigable;"}, ("none", "none")),
        ({"attr_connector_type": "Dependency"}, ("none", "arrow")),
        ({"attr_connector_type": "Realisation"}, ("none", "triangle")),
        ({"attr_connector_type": "NoteLink"}, ("none", "none")),
        ({"attr_connector_type": "ControlFlow"}, ("none", "filled-arrow")),
        ({"attr_connector_type": "InformationFlow"}, ("none", "arrow")),
        ({"attr_connector_type": "ObjectFlow"}, ("none", "arrow")),
        ({"attr_connector_type": "StateFlow"}, ("none", "arrow")),
    ],
)
def test_connector_ends(s, monkeypatch, values, ends):
    guid = _g(s, IDENT)
    line = next(line for line in diagram(s, guid).lines if line.type == "Association")
    conn = s.working.get("t_connector", line.connector)
    _replace(s, monkeypatch, conn, **values)
    v, _ = _assert_parity(s, guid)
    changed = next(x for x in v.lines if x.connector == line.connector)
    assert (changed.source_end.kind, changed.target_end.kind) == ends


@pytest.mark.parametrize(
    ("type_", "dash"),
    [
        ("Association", None),
        ("Generalization", None),
        ("Dependency", "5,3"),
        ("Usage", "5,3"),
        ("Abstraction", "5,3"),
        ("Realisation", "5,3"),
        ("InformationFlow", "6,3"),
        ("ControlFlow", None),
        ("NoteLink", "4,3"),
    ],
)
def test_line_dash_is_the_renderers(s, monkeypatch, type_, dash):
    """Each line carries the dash array the server SVG draws it with (``_assert_parity`` checks it against the SVG)."""
    guid = _g(s, IDENT)
    line = next(line for line in diagram(s, guid).lines if line.type == "Association")
    _replace(s, monkeypatch, s.working.get("t_connector", line.connector), attr_connector_type=type_)
    v, _ = _assert_parity(s, guid)
    assert next(x for x in v.lines if x.connector == line.connector).dash == dash


def test_note_fill_matches_renderer(s):
    svg = _svg_nodes(s, IDENT)
    notes = [o for o in diagram(s, _g(s, IDENT)).objects if o.kind == "Note"]
    assert notes
    for o in notes:
        assert o.fill == svg[o.element][0] == "#fffde7"


def test_non_numeric_show_foreign(s, monkeypatch):
    guid = _g(s, IDENT)
    d = s.working.resolve(s.find(guid, kinds=("diagram",)))
    changed = Record(d.table, d.key, {**d.values, "attr_showforeign": "yes"}, d.rid)
    _tamper(s, monkeypatch, lambda session: session.put(changed))
    names = {o.name: o.display_name for o in diagram(s, guid).objects if o.kind == "Class"}
    assert names["Name"] == "Name"


def test_text_objects_are_drawn_as_generic_boxes():
    from eaedit.ui.read import shape_of

    assert shape_of("Text") == "box"
    assert (shape_of("Class"), shape_of("Note")) == ("class", "note")


def _svg_connector_texts(s, name):
    """Per connector GUID, the server SVG's texts other than role labels (``+role``)."""
    svg = next(iter(render_working(s, [name]).values())).svg
    out = {}
    for m in re.finditer(r'<g class="connector"[^>]*data-ea-guid="([^"]+)"[^>]*>(.*?)</g>', svg, re.S):
        texts = re.findall(r"<text[^>]*>([^<]*)</text>", m.group(2))
        out[m.group(1)] = [t for t in texts if not t.startswith("+")]
    return out


@pytest.mark.parametrize("name", [IDENT, MESSAGE])
def test_connector_mid_labels_match_svg(s, name):
    svg = _svg_connector_texts(s, name)
    lines = diagram(s, _g(s, name)).lines
    for line in lines:
        shown = [t for t in (line.mid_top, line.mid_bottom) if t]
        assert sorted(shown) == sorted(svg.get(line.connector, [])), line.connector
    if name == MESSAGE:
        assert any(line.mid_bottom == "«union»" and line.stereotype == "union" for line in lines)


def test_non_numeric_sequence_is_z_zero(s, monkeypatch):
    row = _ident_placement(s, "Model::core::data::IdentifierOrName")
    _replace(s, monkeypatch, row, attr_sequence="top")
    by_name = {o.name: o for o in diagram(s, _g(s, IDENT)).objects}
    assert by_name["IdentifierOrName"].z == 0


def _rename_part(s, monkeypatch, name, note):
    part = next(r for r in s.working.records("t_object") if r.values.get("attr_name") == "Asset1")
    changed = Record(part.table, part.key, {**part.values, "attr_name": name, "attr_note": note}, part.rid)
    _tamper(s, monkeypatch, lambda session: session.put(changed))


def test_a_box_without_a_name_shows_its_first_note_line(s, monkeypatch):
    """An element with no name (an EA Text element, say) shows its notes' first line, as plain text."""
    _rename_part(s, monkeypatch, "", "<b>Read me</b> first\r\nsecond line")
    (box,) = [o for o in diagram(s, _g(s, "Model::p2::p2")).objects if o.kind == "Part" and not o.name]
    assert box.display_name == "Read me first"


def test_a_box_without_a_name_or_notes_shows_its_kind(s, monkeypatch):
    _rename_part(s, monkeypatch, None, None)
    (box,) = [o for o in diagram(s, _g(s, "Model::p2::p2")).objects if o.kind == "Part" and not o.name]
    assert box.display_name == "Part"


def test_a_line_carries_all_its_stereotypes(s):
    """For the line's tooltip («Implements» Abstraction): every stereotype, primary first, by its short name."""
    l7, implements = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}", "{F610F724-B54B-493b-B763-ED4BD6079B71}"
    line = next(line for line in diagram(s, l7).lines if line.connector == implements)
    assert (line.type, line.stereotypes) == ("Abstraction", ["Implements"])
    s.add_stereotype(implements, "trace")
    line = next(line for line in diagram(s, l7).lines if line.connector == implements)
    assert line.stereotypes == ["Implements", "trace"]
    assert all(line.stereotypes == [] for line in diagram(s, l7).lines if not line.stereotype)
