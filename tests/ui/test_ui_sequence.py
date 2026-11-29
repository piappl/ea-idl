"""Sequence diagrams on the canvas: p6's lifelines, fragment, notes and messages, where the server renderer puts
them, and the message order as eaedit's ``set_message_order`` leaves it."""

import re

import pytest

from eaedit import Session
from eaedit.diagrams.render import render_working
from eaedit.ui.read import diagram

API = "/api/models/nafv4"
D_P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"  # a sequence diagram: two Parts, a fragment, two notes, 3 messages
ASSET1 = "{787820BD-43DC-424c-81C3-BA7A076C417C}"
ASSET2 = "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}"
FRAGMENT = "{1D767722-FAF4-4264-A66D-A8AED18CC004}"
MSG_1 = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"
MSG_2 = "{CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39}"
MSG_3 = "{D0DF914E-4850-404c-98F5-D518EDDF0EFF}"


@pytest.fixture
def s(model_copy):
    return Session.open(model_copy, focus=[], policy="off")


def _svg(s):
    return render_working(s, [D_P6])[D_P6].svg


def test_p6_is_on_the_canvas_with_lifelines_a_fragment_and_notes(s):
    v = diagram(s, D_P6)
    assert v.type == "Sequence" and v.editable is True
    shapes = {o.element: (o.kind, o.shape) for o in v.objects}
    assert shapes[ASSET1] == shapes[ASSET2] == ("Part", "lifeline")
    assert shapes[FRAGMENT] == ("InteractionFragment", "fragment")
    assert sorted(shape for kind, shape in shapes.values() if kind == "Note") == ["note", "note"]
    by = {o.element: o for o in v.objects}
    # the texts the renderer writes in a lifeline's head and a fragment's tab, its fill and no compartments
    assert by[ASSET1].display_name == "Asset1"
    assert by[FRAGMENT].display_name == "alt InteractionFragment1"
    assert by[ASSET1].fill == "#4a7ab5" and by[FRAGMENT].fill is None
    assert by[ASSET1].compartments == [] and by[ASSET1].drawn_height == 355


def test_p6_shapes_are_where_the_renderer_puts_them(s):
    rects = dict(re.findall(r'data-ea-guid="([^"]+)"[^>]*?data-ea-rect="([^"]+)"', _svg(s)))
    v = diagram(s, D_P6)
    assert {o.element for o in v.objects} == set(rects)
    for o in v.objects:
        assert ",".join(map(str, o.rect)) == rects[o.element], o.name


def _drawn_messages(svg):
    """(order, y, label) of each message as the renderer draws it."""
    found = re.findall(
        r'<g class="seq-message" data-seq="(\d+)">\s*<path d="M [\d.]+,([\d.]+) [^"]*"[^>]*/>\s*<text[^>]*>([^<]*)<',
        svg,
    )
    return [(int(seq), round(float(y)), label) for seq, y, label in found]


def test_p6_messages_are_where_the_renderer_draws_them(s):
    v = diagram(s, D_P6)
    assert [(m.order, m.y, m.label) for m in v.messages] == _drawn_messages(_svg(s))
    assert [(m.guid, m.name, m.source, m.target, m.kind) for m in v.messages] == [
        (MSG_1, "Message1", ASSET1, ASSET2, "reply"),  # PDATA4='1': EA's return flag
        (MSG_2, "Message2", ASSET2, ASSET1, "async"),
        (MSG_3, "AlternativeMessage", ASSET1, ASSET2, "async"),
    ]
    assert [m.returns for m in v.messages] == [None, "return_value", None]
    # messages are not lines
    assert {line.connector for line in v.lines}.isdisjoint({MSG_1, MSG_2, MSG_3})


def test_reordered_messages_take_the_places_in_their_new_order(s):
    s.run("set_message_order", diagram=D_P6, connectors=[MSG_3, MSG_1])
    v = diagram(s, D_P6)
    assert [(m.guid, m.order, m.y) for m in v.messages] == [(MSG_3, 1, 174), (MSG_1, 2, 286), (MSG_2, 3, 374)]


def test_message_kinds_as_the_renderer_reads_them(s, monkeypatch):
    from eaedit.ui.read import message_kind

    assert message_kind("Synchronous", "0") == "sync"
    assert message_kind("Asynchronous", "0") == "async"
    assert message_kind("Reply", None) == message_kind("reply", None) == "reply"
    assert message_kind(None, None) == "sync"
    # EA marks a return with PDATA4='1', whatever PDATA1 says
    assert message_kind("Synchronous", "1") == "reply"
    assert message_kind("Asynchronous", "1") == "reply"


def test_p6_has_exactly_one_reply(s):
    assert [m.guid for m in diagram(s, D_P6).messages if m.kind == "reply"] == [MSG_1]


def test_message_order_from_the_api_and_its_review(client):
    r = client.post(f"{API}/session", json={"focus": [], "policy": "off"})
    assert r.status_code == 200, r.text
    r = client.post(f"{API}/ops", json={"op": "set_message_order", "args": {"diagram": D_P6, "connectors": [MSG_2]}})
    assert r.status_code == 200, r.text
    view = client.get(f"{API}/diagrams/{D_P6}").json()
    assert [m["guid"] for m in view["messages"]] == [MSG_2, MSG_1, MSG_3]
    (group,) = client.get(f"{API}/review").json()["groups"]
    (change,) = group["changes"]
    assert change["op"] == "set_message_order" and change["diagrams"] == [D_P6]
    after = client.get(f"{API}/review/diagrams/{D_P6}", params={"side": "after"}).json()
    assert [m["guid"] for m in after["view"]["messages"]] == [MSG_2, MSG_1, MSG_3]
    before = client.get(f"{API}/review/diagrams/{D_P6}", params={"side": "before"}).json()
    assert [m["guid"] for m in before["view"]["messages"]] == [MSG_1, MSG_2, MSG_3]


def test_p6_as_stored_has_no_notice(s):
    assert diagram(s, D_P6).notice is None


def test_a_reorder_says_the_stored_positions_lag(s):
    """set_message_order writes SeqNo only (EA parity): the Server SVG keeps the stored positions, and the view says
    so."""
    s.run("set_message_order", diagram=D_P6, connectors=[MSG_3])
    notice = diagram(s, D_P6).notice
    assert notice and "Server SVG" in notice and "not known yet" in notice
    s.run("set_message_order", diagram=D_P6, connectors=[MSG_1, MSG_2, MSG_3])
    assert diagram(s, D_P6).notice is None


def test_a_lifeline_moved_off_its_messages_says_so_too(s):
    s.run("set_bounds", diagram=D_P6, element=ASSET1, rect=[131, 50, 221, 405])
    assert "Server SVG" in (diagram(s, D_P6).notice or "")


def test_a_lifeline_moved_only_down_keeps_its_messages_in_place(s):
    s.run("set_bounds", diagram=D_P6, element=ASSET1, rect=[91, 54, 181, 409])
    assert diagram(s, D_P6).notice is None


def test_the_notice_comes_with_the_view_settings_notice(client):
    view = client.get(f"{API}/diagrams/{D_P6}").json()
    assert view["notice"] is None


def _post_op(client, op, **args):
    return client.post(f"{API}/ops", json={"op": op, "args": args})


def test_the_browser_cannot_place_an_element_on_a_sequence_diagram(client):
    """EA's ground truth for a dropped element covers a class only, as an instance or as itself (their own ops): the
    browser's place (a tree drop) is refused on a sequence diagram, alone or in a batch, and so is creating anything
    but a lifeline or a note there; eaedit's own place is unchanged (the SVG import and agents use it)."""
    r = client.post(f"{API}/session", json={"focus": [], "policy": "off"})
    assert r.status_code == 200, r.text
    store = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"
    for op, args in (
        ("place", {"diagram": D_P6, "element": store, "at": [600, 60]}),
        ("batch", {"ops": [{"op": "place", "args": {"diagram": D_P6, "element": store, "at": [600, 60]}}]}),
        ("create_and_place", {"diagram": D_P6, "package": "Model::p6", "type": "Class", "at": [600, 60]}),
    ):
        r = _post_op(client, op, **args)
        assert r.status_code == 400, (op, r.text)
        assert "only a class can be dropped on a sequence diagram" in r.json()["detail"], op
    assert client.get(f"{API}/changes").json() == []
    # a note still goes on it, and the Lifeline tool makes a lifeline
    r = _post_op(client, "add_note", diagram=D_P6, text="hello", at=[600, 200])
    assert r.status_code == 200, r.text
    r = _post_op(client, "create_and_place", diagram=D_P6, package="Model::p6", type="Sequence", at=[700, 60])
    assert r.status_code == 200, r.text


#: EA's GUI lifeline (the sequence probe's Object1, made with the toolbox's Lifeline on a sequence diagram): its
#: t_object columns, less those that name it, date it or say who made it, and where.
EA_GUI_LIFELINE = {
    "attr_object_type": "Sequence",
    "attr_diagram_id": 0,
    "attr_alias": None,
    "attr_version": "1.0",
    "attr_note": None,
    "attr_stereotype": None,
    "attr_ntype": 0,
    "attr_complexity": "1",
    "attr_effort": 0,
    "attr_style": None,
    "attr_backcolor": -1,
    "attr_borderstyle": 0,
    "attr_borderwidth": -1,
    "attr_fontcolor": -1,
    "attr_bordercolor": -1,
    "attr_status": "Proposed",
    "attr_abstract": "0",
    "attr_tagged": 0,
    "attr_pdata1": None,
    "attr_pdata2": None,
    "attr_pdata3": None,
    "attr_pdata4": None,
    "attr_pdata5": None,
    "attr_concurrency": None,
    "attr_visibility": None,
    "attr_persistence": None,
    "attr_cardinality": None,
    "attr_gentype": "<none>",
    "attr_genfile": None,
    "attr_header1": None,
    "attr_header2": None,
    "attr_phase": "1.0",
    "attr_scope": "Public",
    "attr_genoption": None,
    "attr_genlinks": None,
    "attr_classifier": 0,
    "attr_parentid": 0,
    "attr_runstate": None,
    "attr_classifier_guid": None,
    "attr_tpos": None,
    "attr_isroot": 0,
    "attr_isleaf": 0,
    "attr_isspec": 0,
    "attr_isactive": 0,
    "attr_stateflags": None,
    "attr_packageflags": None,
    "attr_multiplicity": None,
    "attr_styleex": None,
    "attr_actionflags": None,
    "attr_eventflags": None,
}
#: The columns EA_GUI_LIFELINE leaves out: the name, GUID, author, dates, row id and package.
_LIFELINE_OWN = {
    "attr_name",
    "attr_ea_guid",
    "attr_author",
    "attr_createddate",
    "attr_modifieddate",
    "attr_object_id",
    "attr_package_id",
}


def _object(s, guid):
    (obj,) = [
        o
        for o in s.working.records("t_diagramobjects")
        if o.values.get("attr_object_id") == s.find(guid, kinds=("element",))
    ]
    return obj


def test_a_new_lifeline_is_written_as_eas_gui_writes_one(s):
    guid = s.run("create_and_place", diagram=D_P6, package="Model::p6", type="Sequence", label="Lifeline").guid
    row = s.working.resolve(s.find(guid, kinds=("element",))).values
    assert {k: v for k, v in row.items() if k not in _LIFELINE_OWN} == EA_GUI_LIFELINE
    assert row["attr_name"] == "NewLifeline1"
    # EA writes the DUID alone in its diagram object's style, and puts it in front
    obj = _object(s, guid).values
    assert re.fullmatch(r"DUID=[0-9A-F]{8};", obj["attr_objectstyle"])
    assert obj["attr_sequence"] == 1


def test_a_new_lifeline_starts_at_the_top_margin_and_ends_with_the_others(s):
    """90 wide, at the diagram's SeqTopMargin (p6's StyleEx has SeqTopMargin=50), down to the other lifelines'
    bottom (p6's two end at 405), right of the rightmost lifeline or note (a note ends at 646; Asset1 at 443) by the
    usual 30; the fragment, which spans the lifelines, does not count."""
    guid = s.run("create_and_place", diagram=D_P6, package="Model::p6", type="Sequence").guid
    obj = _object(s, guid).values
    assert (obj["attr_rectleft"], obj["attr_recttop"], obj["attr_rectright"], obj["attr_rectbottom"]) == (
        676,
        -50,
        766,
        -405,
    )
    # a drop gives its left; its top is not used: a lifeline starts at the margin
    guid = s.run("create_and_place", diagram=D_P6, package="Model::p6", type="Sequence", at=[700, 300]).guid
    obj = _object(s, guid).values
    assert (obj["attr_rectleft"], obj["attr_recttop"], obj["attr_rectright"], obj["attr_rectbottom"]) == (
        700,
        -50,
        790,
        -405,
    )


def test_a_first_lifeline_is_60_tall_at_the_diagrams_own_top_margin(s):
    from eacore.records import Record
    from eaedit.ops.diagrams import _lifeline_rect

    diagram = s.run("create_diagram", owner="Model::p6", name="seq", type="Sequence").guid
    guid = s.run("create_and_place", diagram=diagram, package="Model::p6", type="Sequence").guid
    obj = _object(s, guid).values
    assert (obj["attr_rectleft"], obj["attr_recttop"], obj["attr_rectright"], obj["attr_rectbottom"]) == (
        30,
        -50,
        120,
        -110,
    )
    # the margin is the diagram's own when its StyleEx sets one (the bottom still the other lifeline's)
    record = s.working.resolve(s.find(diagram, kinds=("diagram",)))
    style = re.sub(r"SeqTopMargin=\d+;", "SeqTopMargin=80;", record.values["attr_styleex"])
    assert style != record.values["attr_styleex"]
    moved = Record("t_diagram", record.key, {**record.values, "attr_styleex": style}, record.rid)
    assert _lifeline_rect(s, moved, None) == (150, 80, 240, 110)


def test_ea_lifeline_element_is_drawn_as_a_lifeline(s):
    """EA's own Lifeline element is stored as Object_Type "Sequence"; the Lifeline tool's is drawn as one too."""
    from eaedit.ui.read import shape_of

    assert shape_of("Sequence", True) == "lifeline"
    assert shape_of("Sequence") == "box"  # off a sequence diagram: a generic box
    guid = s.create_and_place(D_P6, "Model", name="L", type="Lifeline", rect=[700, 50, 790, 405]).guid
    made = s.run("create_and_place", diagram=D_P6, package="Model::p6", type="Sequence").guid
    drawn = {o.element: (o.kind, o.shape) for o in diagram(s, D_P6).objects}
    assert drawn[guid] == drawn[made] == ("Sequence", "lifeline")


def test_no_room_is_made_on_a_sequence_diagram(s):
    """The canvas makes room past a diagram's corner only where eaedit can (shift_diagram refuses a sequence
    diagram)."""
    assert diagram(s, D_P6).can_make_room is False
    l7 = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}"
    assert diagram(s, l7).can_make_room is True


def _svg_message_ys(svg):
    """The y of each message's line as the renderer draws it, in its order."""
    found = re.findall(r'<g class="seq-message" data-seq="(\d+)">\s*<path d="M [\d.]+,([\d.]+) ', svg)
    return [round(float(y)) for _, y in sorted(found, key=lambda f: int(f[0]))]


def _svg_lifeline_bottoms(svg):
    """Per lifeline's GUID, how far down the renderer draws its dashed line."""
    found = re.findall(r'<g class="lifeline"[^>]*data-ea-guid="([^"]+)".*?<line [^>]*y2="([\d.]+)"', svg, re.S)
    return {guid: round(float(y)) for guid, y in found}


def test_created_messages_on_a_new_diagram_go_below_the_heads_on_the_canvas_and_in_the_svg(s):
    """Messages without a stored place (EA lays them out when it saves): the first 40 px below the lifelines' heads
    (top 50 + head 50), then 40 px apart; the lifelines (stored 60 tall) are drawn down to 40 px below the last.
    The canvas and the Server SVG agree, nothing is written, and no notice."""
    new = s.run("create_diagram", owner="Model::p6", name="seq", type="Sequence").guid
    a = s.run("create_and_place", diagram=new, package="Model::p6", name="A", type="Sequence").guid
    b = s.run("create_and_place", diagram=new, package="Model::p6", name="B", type="Sequence").guid
    for kind in ("sync", "async", "reply"):
        s.create_message(new, a, b, kind=kind)
    v = diagram(s, new)
    assert [m.y for m in v.messages] == [140, 180, 220]
    assert v.notice is None
    drawn = {o.element: (o.rect, o.rect[1] + o.drawn_height) for o in v.objects}
    assert drawn == {a: ((30, 50, 120, 110), 260), b: ((150, 50, 240, 110), 260)}
    svg = render_working(s, [new])[new].svg
    assert _svg_message_ys(svg) == [140, 180, 220]
    assert _svg_lifeline_bottoms(svg) == {a: 260, b: 260}


def test_a_message_created_on_p6_goes_last_with_no_notice(s):
    """After the stored places, 40 px below the last; the canvas and the Server SVG agree (the SVG lays every message
    out in its order when one has no stored place), so no notice; the lifelines reach 40 px below it."""
    guid = s.create_message(D_P6, ASSET1, ASSET2).guid
    v = diagram(s, D_P6)
    assert [(m.guid, m.y) for m in v.messages][-1] == (guid, 414)
    assert v.notice is None
    assert _svg_message_ys(_svg(s)) == [m.y for m in v.messages] == [174, 286, 374, 414]
    by = {o.element: o for o in v.objects}
    assert by[ASSET1].rect[1] + by[ASSET1].drawn_height == 454
    assert _svg_lifeline_bottoms(_svg(s))[ASSET1] == 454


def test_p6_reversed_with_every_message_placed_says_the_positions_lag(s):
    s.run("set_message_order", diagram=D_P6, connectors=[MSG_3, MSG_2, MSG_1])
    assert "Server SVG" in (diagram(s, D_P6).notice or "")
