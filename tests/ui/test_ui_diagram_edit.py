"""The diagram edit surface: toolbox, per-diagram view settings in a side file, and the create-and-place op."""

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from eaedit import InvalidOperationError, Session
from eaedit.changefile import replay
from eaedit.diagrams.geometry import from_ea
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config
from eaedit.ops.common import stereotype_names
from eaedit.resolve import guid_of
from eaedit.ui.app import create_app
from eaedit.ui.view import toolbox

API = "/api/models/nafv4"
DATA = Path(__file__).parent.parent / "data"
IDENT = "Model::core::data::identifier"
P2 = "Model::p2::p2"
DATA_PACKAGE = "Model::core::data"
_MDG = "refs/naf_v4_ea_plugins/NAFv4 Core 2021.12/NAFv4-Core-MDG-2021.12.xml"
# refs/ is gitignored: a worktree reads the main checkout's copy (the checkout above .claude)
NAF_MDG = next(
    (p for p in (Path(__file__).parents[2] / _MDG, Path(__file__).parents[5] / _MDG) if p.exists()), Path(_MDG)
)
NOWHERE = "{00000000-0000-0000-0000-000000000000}"


@pytest.fixture
def naf_mdg_path() -> Path:
    if not NAF_MDG.exists():
        pytest.skip("NAF MDG not available")
    return NAF_MDG


def _client(tmp_path, **config) -> tuple[TestClient, Path]:
    model = tmp_path / "nafv4.qea"
    shutil.copy(DATA / "nafv4.qea", model)
    models = Models()
    models.add(Config(model=model, **config), name="nafv4", default=True)
    app = create_app(models, "t")
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(app.state.cookie, "t")
    return c, model


def _guid(model, name, kinds=("diagram",)):
    s = Session.open(model, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find(name, kinds=kinds)))
    finally:
        s.backend.close()


def _tools(body):
    return {t["id"]: t for section in body["sections"] for t in section["items"]}


@pytest.fixture
def idl_client(tmp_path):
    return _client(tmp_path, idl_configs=[DATA / "config.yaml"])


def test_toolbox_lists_idl_kinds_with_full_stereotype_sets(idl_client):
    c, model = idl_client
    body = c.get(f"{API}/diagrams/{_guid(model, IDENT)}/toolbox").json()
    tools = _tools(body)
    for keyword, stereotype in (
        ("struct", "idlStruct"),
        ("union", "idlUnion"),
        ("enum", "idlEnum"),
        ("typedef", "idlTypedef"),
        ("map", "idlMap"),
    ):
        tool = tools[f"idl:{keyword}"]
        assert tool["kind"] == "element" and tool["op"] == "create_and_place" and tool["icon"] == keyword
        # identifier is in a DataModel package: DataElement is implied, then the kind's own stereotype
        names = [s.rpartition("::")[2] for s in tool["args"]["stereotypes"]]
        assert names == ["DataElement", stereotype]
        assert tool["args"]["diagram"] == _guid(model, IDENT)
        assert tool["args"]["package"] == _guid(model, DATA_PACKAGE, kinds=("package",))
    assert {"plain:Class", "plain:Interface", "plain:Enumeration"} <= set(tools)
    assert tools["plain:Class"]["args"]["stereotypes"] == []


def test_toolbox_has_a_note_and_every_connector_kind_with_verified(idl_client):
    from eaedit.defaults import CONNECTOR_NAMES, EA_KINDS

    c, model = idl_client
    tools = _tools(c.get(f"{API}/diagrams/{_guid(model, IDENT)}/toolbox").json())
    assert tools["note"]["kind"] == "note" and tools["note"]["op"] == "add_note"
    assert tools["note"]["args"] == {"diagram": _guid(model, IDENT)}
    connectors = {t["args"]["type"]: t for t in tools.values() if t["kind"] == "connector"}
    wanted = {n for n, k in EA_KINDS.items() if k.table == "t_connector"} | CONNECTOR_NAMES
    # Aliases are not offered: Realization is Realisation, Transition is StateFlow.
    assert wanted - {"Realization", "Transition"} <= set(connectors)
    assert not {"Realization", "Transition", "Extend", "Include"} & set(connectors)
    assert connectors["Association"]["verified"] is True
    assert connectors["Generalization"]["verified"] is True
    # Verified by EA's connector probe; an aggregation's end flag is not yet.
    assert connectors["Dependency"]["verified"] is True
    assert connectors["Trace"]["verified"] is True
    assert connectors["Aggregation"]["verified"] is False
    assert all(t["op"] == "connect" for t in connectors.values())


def test_toolbox_warns_what_a_tool_writes_unusually(idl_client):
    """``warns``: what eaedit will warn about when the tool is used, as ``code: text`` (the canvas shows an amber
    mark with it) that ``verified`` does not say: kinds meant for activity nodes, ports or states."""
    c, model = idl_client
    tools = _tools(c.get(f"{API}/diagrams/{_guid(model, IDENT)}/toolbox").json())
    connectors = {
        t["args"]["type"]: t for t in tools.values() if t["kind"] == "connector" and "stereotype" not in t["args"]
    }
    codes = {name: [w.split(":")[0] for w in t["warns"]] for name, t in connectors.items()}
    for name in ("ControlFlow", "ObjectFlow", "Assembly", "Delegate", "StateFlow"):
        assert codes[name] == ["unusual-ends"], name
        assert "not two classes" in connectors[name]["warns"][0]
    for name in ("Aggregation", "Composition"):  # unverified: the tool's ``verified`` says so, not ``warns``
        assert codes[name] == [] and connectors[name]["verified"] is False, name
    assert codes["Association"] == codes["Dependency"] == []
    assert tools["plain:Class"]["warns"] == [] and tools["note"]["warns"] == []


def test_toolbox_without_idl_layer_has_no_idl_kinds(tmp_path):
    c, model = _client(tmp_path)
    tools = _tools(c.get(f"{API}/diagrams/{_guid(model, IDENT)}/toolbox").json())
    assert not [t for t in tools if t.startswith("idl:")]
    assert "plain:Class" in tools and "note" in tools


def test_toolbox_folds_the_connector_sections_only(tmp_path):
    """The → handle draws the common connectors: their sections start folded; the element sections do not."""
    c, model = _client(tmp_path)
    body = c.get(f"{API}/diagrams/{_guid(model, IDENT)}/toolbox").json()
    folded = {s["title"]: s["folded"] for s in body["sections"]}
    assert folded["Connectors"] is True and folded["Basic"] is False


def test_toolbox_of_a_sequence_diagram_offers_lifelines_messages_and_a_note(tmp_path):
    """A sequence diagram offers what EA's GUI was seen making there: a lifeline (an element of type Sequence), the
    three kinds of message (connector tools that run create_message), and a note; all verified, no IDL kinds."""
    c, model = _client(tmp_path, idl_configs=[DATA / "config.yaml"])
    p6 = _guid(model, "Model::p6::p6")
    body = c.get(f"{API}/diagrams/{p6}/toolbox").json()
    assert [(s["title"], [t["label"] for t in s["items"]], s["folded"]) for s in body["sections"]] == [
        ("Lifelines", ["Lifeline"], False),
        # open: no handle draws a message
        ("Messages", ["Message", "Async message", "Reply"], False),
        ("Basic", ["Note"], False),
    ]
    tools = _tools(body)
    assert all(t["verified"] and t["warns"] == [] for t in tools.values())
    lifeline = tools["lifeline"]
    assert (lifeline["kind"], lifeline["op"]) == ("element", "create_and_place")
    assert lifeline["args"]["type"] == "Sequence" and lifeline["args"]["diagram"] == p6
    for tool_id, kind in (("message:sync", "sync"), ("message:async", "async"), ("message:reply", "reply")):
        assert (tools[tool_id]["kind"], tools[tool_id]["op"]) == ("connector", "create_message")
        assert tools[tool_id]["args"] == {"diagram": p6, "kind": kind}


def test_toolbox_unknown_diagram_is_404(tmp_path):
    c, _ = _client(tmp_path)
    assert c.get(f"{API}/diagrams/{NOWHERE}/toolbox").status_code == 404


def test_naf_viewpoint_toolbox_comes_from_the_catalogue(tmp_path, naf_mdg_path):
    from eaedit.catalogue.mdg import parse_mdg

    c, model = _client(tmp_path, catalogues=[naf_mdg_path])
    body = c.get(f"{API}/diagrams/{_guid(model, P2)}/toolbox").json()
    (cat,) = parse_mdg(naf_mdg_path)
    box = next(t for t in cat.toolboxes if t.name == "NAFv4-Core-P2-Toolbox")
    first = body["sections"][0]
    assert first["title"].startswith("P2")
    offered = {t["id"]: t for t in first["items"]}
    tool = offered["element:NAFv4-Core::ResourceArtifact"]
    assert tool["op"] == "create_and_place" and tool["args"]["stereotypes"] == ["NAFv4-Core::ResourceArtifact"]
    # only items of the toolbox, and most of them (package and abstract ones are left out)
    ids = {i.removeprefix("element:").removeprefix("connector:") for i in offered}
    assert len(ids) > 10 and ids <= set(box.items)
    assert any(t["kind"] == "connector" for t in first["items"])


# --- view settings ---


def test_view_settings_default_then_round_trip(tmp_path):
    c, model = _client(tmp_path)
    guid = _guid(model, IDENT)
    assert c.get(f"{API}/diagrams/{guid}/view").json() == {"separate": [], "notes_on_shapes": False}
    r = c.put(f"{API}/diagrams/{guid}/view", json={"separate": ["a|b", "c|d"], "notes_on_shapes": True})
    assert r.status_code == 200 and r.json() == {"separate": ["a|b", "c|d"], "notes_on_shapes": True}
    assert c.get(f"{API}/diagrams/{guid}/view").json() == r.json()
    side = model.with_name("nafv4.eaedit-view.yaml")
    expected = {"diagrams": {guid: {"separate": ["a|b", "c|d"], "notes_on_shapes": True}}}
    assert yaml.safe_load(side.read_text()) == expected


def test_notes_on_shapes_is_applied_by_the_server(tmp_path):
    c, model = _client(tmp_path)
    guid = _guid(model, "Model::core::message::header")

    def notes():
        objects = c.get(f"{API}/diagrams/{guid}").json()["objects"]
        return {
            o["name"]: [r["text"] for k in o["compartments"] if k["kind"] == "notes" for r in k["rows"]]
            for o in objects
        }

    assert notes()["MessageHeader"] == []
    c.put(f"{API}/diagrams/{guid}/view", json={"separate": [], "notes_on_shapes": True})
    assert notes()["MessageHeader"] == ["Message header"]


def test_view_settings_never_touch_the_model(tmp_path):
    c, model = _client(tmp_path)
    before = model.read_bytes()
    c.put(f"{API}/diagrams/{_guid(model, IDENT)}/view", json={"separate": ["x"], "notes_on_shapes": True})
    assert model.read_bytes() == before
    assert c.get(f"{API}/session").json()["pending"] == 0


def test_view_settings_keep_unknown_keys_and_other_diagrams(tmp_path):
    c, model = _client(tmp_path)
    guid, other = _guid(model, IDENT), _guid(model, P2)
    side = model.with_name("nafv4.eaedit-view.yaml")
    existing = {
        "future": {"a": 1},
        "diagrams": {other: {"separate": ["z"], "zoom": 2}, guid: {"zoom": 3, "separate": ["q"]}},
    }
    side.write_text(yaml.safe_dump(existing))
    c.put(f"{API}/diagrams/{guid}/view", json={"separate": ["k"], "notes_on_shapes": True})
    data = yaml.safe_load(side.read_text())
    assert data["future"] == {"a": 1}
    assert data["diagrams"][other] == {"separate": ["z"], "zoom": 2}
    assert data["diagrams"][guid] == {"zoom": 3, "separate": ["k"], "notes_on_shapes": True}
    assert not list(side.parent.glob("*.tmp"))


def test_view_settings_unreadable_file_is_refused_not_overwritten(tmp_path):
    c, model = _client(tmp_path)
    side = model.with_name("nafv4.eaedit-view.yaml")
    side.write_text("diagrams: [unterminated\n")
    guid = _guid(model, IDENT)
    assert c.get(f"{API}/diagrams/{guid}/view").status_code == 400
    assert c.put(f"{API}/diagrams/{guid}/view", json={"separate": [], "notes_on_shapes": True}).status_code == 400
    assert side.read_text() == "diagrams: [unterminated\n"
    # the diagram itself is still drawn, with the default settings and a notice saying why
    r = c.get(f"{API}/diagrams/{guid}")
    assert r.status_code == 200, r.text
    assert r.json()["notice"].startswith("view settings ignored: nafv4.eaedit-view.yaml cannot be read")
    assert r.json()["objects"]


def test_view_settings_new_file_mode_leaves_umask_alone(tmp_path):
    """The process umask is never set while serving (it is process-wide: another thread could create a file
    under the wrong one); a new side file gets 0o666 minus the umask read once."""
    import os

    from eaedit.ui.view import _NEW_FILE_MODE

    c, model = _client(tmp_path)
    guid = _guid(model, IDENT)
    calls = []
    real = os.umask

    def spy(mask):
        calls.append(mask)
        return real(mask)

    os.umask = spy
    try:
        r = c.put(f"{API}/diagrams/{guid}/view", json={"separate": [], "notes_on_shapes": True})
    finally:
        os.umask = real
    assert r.status_code == 200, r.text
    assert calls == []
    side = model.with_name("nafv4.eaedit-view.yaml")
    assert side.stat().st_mode & 0o777 == _NEW_FILE_MODE


def test_view_settings_unknown_diagram_is_404(tmp_path):
    c, _ = _client(tmp_path)
    assert c.get(f"{API}/diagrams/{NOWHERE}/view").status_code == 404
    assert c.put(f"{API}/diagrams/{NOWHERE}/view", json={"separate": [], "notes_on_shapes": False}).status_code == 404


def test_view_put_emits_a_view_event(tmp_path):
    c, model = _client(tmp_path)
    seen = []
    original = c.app.state.events.publish

    def spy(event):
        seen.append(event)
        return original(event)

    c.app.state.events.publish = spy
    guid = _guid(model, IDENT)
    c.put(f"{API}/diagrams/{guid}/view", json={"separate": [], "notes_on_shapes": True})
    assert [(e.type, e.touched, e.actor) for e in seen] == [("view", [guid], "ui")]


# --- create_and_place ---


@pytest.fixture
def s(tmp_path):
    model = tmp_path / "m.qea"
    shutil.copy(DATA / "nafv4.qea", model)
    return Session.open(model, focus=[], policy="off")


def _objects(s, diagram):
    key = s.working.resolve(s.find(diagram, kinds=("diagram",))).key
    return [from_ea(o.values) for o in s.working.records("t_diagramobjects") if o.values["attr_diagram_id"].key == key]


def _count(s, table):
    return len(list(s.working.records(table)))


def test_create_and_place_is_one_log_entry_and_one_undo(s):
    elements, placed = _count(s, "t_object"), _count(s, "t_diagramobjects")
    guid = s.create_and_place(IDENT, DATA_PACKAGE, "Fresh", type="Class", stereotypes=["DataElement", "idlStruct"]).guid
    assert len(s.log) == 1 and s.log[0].name == "create_and_place" and s.log[0].args["guid"] == guid
    element = s.working.resolve(s.find(guid, kinds=("element",)))
    assert element.values["attr_name"] == "Fresh"
    assert [n for n, _ in stereotype_names(s, element)] == ["DataElement", "idlStruct"]
    assert _count(s, "t_diagramobjects") == placed + 1
    s.undo()
    assert _count(s, "t_object") == elements and _count(s, "t_diagramobjects") == placed
    assert not s.log


def test_create_and_place_free_slot_does_not_overlap(s):
    before = _objects(s, IDENT)
    a = s.create_and_place(IDENT, DATA_PACKAGE, "A", type="Class").guid
    b = s.create_and_place(IDENT, DATA_PACKAGE, "B", type="Class").guid
    new = _objects(s, IDENT)[len(before) :]
    assert len(new) == 2 and a != b

    def apart(p, q):
        return p[2] <= q[0] or q[2] <= p[0] or p[3] <= q[1] or q[3] <= p[1]

    assert apart(new[0], new[1])
    assert all(apart(n, old) for n in new for old in before)


def test_create_and_place_explicit_rect(s):
    before = len(_objects(s, IDENT))
    s.create_and_place(IDENT, DATA_PACKAGE, "R", type="Class", rect=[500, 40, 620, 100])
    assert tuple(_objects(s, IDENT)[before]) == (500, 40, 620, 100)


def test_create_and_place_failure_leaves_nothing(s):
    elements = _count(s, "t_object")
    with pytest.raises(Exception):
        s.create_and_place(IDENT, DATA_PACKAGE, "Bad", type="Class", rect=[-5, 0, 10, 10])
    assert _count(s, "t_object") == elements and not s.log


def test_create_and_place_replays_with_the_same_guid(s, tmp_path):
    guid = s.create_and_place(IDENT, DATA_PACKAGE, "Again", type="Class", stereotypes=["DataElement"]).guid
    log = list(s.log)
    model = tmp_path / "replay.qea"
    shutil.copy(DATA / "nafv4.qea", model)
    again = Session.open(model, focus=[], policy="off")
    replay(again, log)
    assert guid_of(again.working.resolve(again.find("Model::core::data::Again", kinds=("element",)))) == guid
    assert again.log[0].created == log[0].created[1:]  # the primary GUID is passed, not minted


def test_create_and_place_through_the_api_is_one_change_and_undoable(tmp_path):
    c, model = _client(tmp_path)
    assert c.post(f"{API}/session", json={"focus": [DATA_PACKAGE], "policy": "package"}).status_code == 200
    args = {"diagram": _guid(model, IDENT), "package": DATA_PACKAGE, "name": "Made", "type": "Class"}
    r = c.post(f"{API}/ops", json={"op": "create_and_place", "args": args})
    assert r.status_code == 200, r.text
    assert c.get(f"{API}/session").json()["pending"] == 1
    assert len(c.get(f"{API}/changes").json()) == 1
    assert c.post(f"{API}/ops/undo").status_code == 200
    assert c.get(f"{API}/session").json()["pending"] == 0


# --- IDL config handling ---


def _config(tmp_path, extra: str) -> Path:
    path = tmp_path / "idl.yaml"
    path.write_text((DATA / "config.yaml").read_text() + "\n" + extra)
    return path


def _idl_names(c, model, diagram=IDENT):
    body = c.get(f"{API}/diagrams/{_guid(model, diagram)}/toolbox").json()
    struct = _tools(body)["idl:struct"]
    return [s.rpartition("::")[2] for s in struct["args"]["stereotypes"]], body["warnings"]


def test_idl_toolbox_uses_the_names_of_the_loaded_config(tmp_path):
    config = _config(tmp_path, "stereotypes:\n  main_class: Elem\n")
    c, model = _client(tmp_path, idl_configs=[config])
    assert _idl_names(c, model) == (["Elem", "idlStruct"], [])


def test_idl_toolbox_implies_nothing_outside_the_data_model_package(tmp_path):
    c, model = _client(tmp_path, idl_configs=[DATA / "config.yaml"])
    assert _idl_names(c, model, P2) == (["idlStruct"], [])  # Model::p2 is no DataModel and has none above
    config = _config(tmp_path, "stereotypes:\n  package: NoSuchPackageStereotype\n")
    c, model = _client(tmp_path, idl_configs=[config])
    assert _idl_names(c, model) == (["idlStruct"], [])


def test_broken_idl_config_warns_and_uses_defaults(tmp_path, caplog):
    broken = tmp_path / "broken.yaml"
    broken.write_text("stereotypes: [not, a, mapping]\n")
    c, model = _client(tmp_path, idl_configs=[broken])
    with caplog.at_level("WARNING"):
        names, warnings = _idl_names(c, model)
    assert names == ["DataElement", "idlStruct"]
    assert len(warnings) == 1 and "broken.yaml" in warnings[0] and "using default stereotype names" in warnings[0]
    assert "broken.yaml" in caplog.text
    missing = tmp_path / "gone.yaml"
    c, model = _client(tmp_path, idl_configs=[missing])
    assert "gone.yaml" in _idl_names(c, model)[1][0]


def test_idl_config_is_parsed_once_until_it_changes(tmp_path, monkeypatch):
    import os

    from eaedit.mcp import idl

    config = _config(tmp_path, "")
    c, model = _client(tmp_path, idl_configs=[config])
    calls = []
    real = idl.load
    monkeypatch.setattr(idl, "load", lambda *a, **k: calls.append(a) or real(*a, **k))
    _idl_names(c, model)
    _idl_names(c, model)
    assert len(calls) == 1
    config.write_text(config.read_text() + "stereotypes:\n  main_class: Changed\n")
    os.utime(config, ns=(1, config.stat().st_mtime_ns + 5_000_000_000))
    assert _idl_names(c, model)[0] == ["Changed", "idlStruct"] and len(calls) == 2


# --- view settings: key, permissions, validation ---


def test_view_settings_key_is_normalised(tmp_path):
    c, model = _client(tmp_path)
    guid = _guid(model, IDENT)
    c.put(f"{API}/diagrams/{guid.lower()}/view", json={"separate": ["a"], "notes_on_shapes": True})
    assert c.get(f"{API}/diagrams/{guid}/view").json()["separate"] == ["a"]
    data = yaml.safe_load(model.with_name("nafv4.eaedit-view.yaml").read_text())
    assert list(data["diagrams"]) == [guid]


def test_view_settings_file_has_normal_permissions(tmp_path):
    import os
    import stat

    c, model = _client(tmp_path)
    guid = _guid(model, IDENT)
    mask = os.umask(0o022)
    try:
        c.put(f"{API}/diagrams/{guid}/view", json={"separate": [], "notes_on_shapes": True})
        side = model.with_name("nafv4.eaedit-view.yaml")
        assert stat.S_IMODE(side.stat().st_mode) == 0o644
        side.chmod(0o664)
        c.put(f"{API}/diagrams/{guid}/view", json={"separate": [], "notes_on_shapes": False})
        assert stat.S_IMODE(side.stat().st_mode) == 0o664
    finally:
        os.umask(mask)


@pytest.mark.parametrize("separate", ["a", [1], [{"x": 1}], ["x" * 501], ["k"] * 1001])
def test_view_settings_refuse_a_bad_separate_list(tmp_path, separate):
    c, model = _client(tmp_path)
    r = c.put(f"{API}/diagrams/{_guid(model, IDENT)}/view", json={"separate": separate, "notes_on_shapes": False})
    assert r.status_code in (400, 422)
    assert not model.with_name("nafv4.eaedit-view.yaml").exists()


# --- a point instead of a rect: eaedit's default size for the kind ---


def test_create_and_place_at_a_point_takes_the_default_size(s):
    before = len(_objects(s, IDENT))
    s.create_and_place(IDENT, DATA_PACKAGE, "P", type="Class", at=[400, 52])
    assert tuple(_objects(s, IDENT)[before]) == (400, 52, 490, 122)  # a class is 90 x 70


def test_add_note_at_a_point_takes_the_note_size(s):
    before = len(_objects(s, IDENT))
    s.add_note(IDENT, "", at=[10, 20])
    assert tuple(_objects(s, IDENT)[before]) == (10, 20, 125, 75)  # a note is 115 x 55


def test_place_at_a_point(s):
    header = "Model::core::message::MessageHeader"
    before = len(_objects(s, IDENT))
    s.place(IDENT, header, at=[600, 8])
    assert tuple(_objects(s, IDENT)[before]) == (600, 8, 690, 78)


def test_place_refuses_a_rect_and_a_point_together(s):
    with pytest.raises(InvalidOperationError, match="rect or at"):
        s.place(IDENT, "Model::core::message::MessageHeader", rect=[0, 0, 90, 70], at=[1, 1])


def test_place_refuses_a_negative_point(s):
    with pytest.raises(InvalidOperationError, match="0 <= left"):
        s.place(IDENT, "Model::core::message::MessageHeader", at=[-4, 0])


# --- a default name: eaedit picks New<label><n>, the first n unused in the package ---


def _name(s, guid):
    return s.working.resolve(s.find(guid, kinds=("element",))).values["attr_name"]


def test_create_and_place_without_a_name_takes_the_first_unused_number(s):
    s.create_element(DATA_PACKAGE, "NewStruct1", type="Class")
    s.create_element(DATA_PACKAGE, "NewStruct3", type="Class")
    a = s.create_and_place(IDENT, DATA_PACKAGE, type="Class", label="Struct", at=[400, 40]).guid
    b = s.create_and_place(IDENT, DATA_PACKAGE, type="Class", label="Struct", at=[500, 40]).guid
    assert (_name(s, a), _name(s, b)) == ("NewStruct2", "NewStruct4")


def test_default_name_without_a_label_uses_the_type(s):
    guid = s.create_and_place(IDENT, DATA_PACKAGE, type="Class", at=[400, 40]).guid
    assert _name(s, guid) == "NewClass1"


def test_default_name_keeps_letters_and_digits_of_the_label(s):
    guid = s.create_and_place(IDENT, DATA_PACKAGE, type="Class", label="Resource Artifact", at=[400, 40]).guid
    assert _name(s, guid) == "NewResourceArtifact1"


def test_toolbox_element_tools_carry_their_label(idl_client):
    c, model = idl_client
    tools = _tools(c.get(f"{API}/diagrams/{_guid(model, IDENT)}/toolbox").json())
    assert tools["idl:struct"]["args"]["label"] == "Struct"
    assert tools["plain:Class"]["args"]["label"] == "Class"


def test_a_default_name_is_logged_so_replay_onto_another_base_keeps_it(s, tmp_path):
    guid = s.create_and_place(IDENT, DATA_PACKAGE, type="Class", label="Struct", at=[400, 40]).guid
    assert s.log[0].args["name"] == "NewStruct1"
    log = list(s.log)
    model = tmp_path / "other.qea"
    shutil.copy(DATA / "nafv4.qea", model)
    other = Session.open(model, focus=[], policy="off")
    other.create_element(DATA_PACKAGE, "NewStruct1", type="Class")  # base B already has the name
    replay(other, log)
    assert _name(other, guid) == "NewStruct1"  # as recorded, not NewStruct2


def test_default_name_counts_elements_only_not_sub_packages(s):
    s.create_package(DATA_PACKAGE, "NewStruct1")
    guid = s.create_and_place(IDENT, DATA_PACKAGE, type="Class", label="Struct", at=[400, 40]).guid
    assert _name(s, guid) == "NewStruct1"


# --- Requirement on a Logical diagram (probe5) ---

PROBE5 = DATA / "nafv4-probe5-before.qea"
PROBE5_CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"  # Logical: Alpha, Zeta, Mid, REQ-1
PROBE5_REQ = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"  # Requirement REQ-1, made by EA (through its API)
PROBE5_CLASSES = {  # the classes EA's API placed beside REQ-1
    "Alpha": "{E56D4E40-2434-4220-9F64-EB3D947560B1}",
    "Zeta": "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}",
    "Mid": "{06207E99-C2A1-4789-B474-745918A41194}",
}
#: Columns eaedit sets itself for each new element, or that the probe chose (REQ-1's notes).
_OWN_COLUMNS = {
    "attr_ea_guid",
    "attr_name",
    "attr_createddate",
    "attr_modifieddate",
    "attr_author",
    "attr_note",
}
#: Columns where eaedit's new Requirement differs from EA's REQ-1, with the reason. None so far.
_KNOWN_REQUIREMENT_DIFFERENCES: dict[str, str] = {}
_API_PLACEMENT = "EA's API placed REQ-1; eaedit writes the GUI placement form it writes for a Class (nafv4.qea)"
#: Where eaedit's placement of a new Requirement differs from EA's placement of REQ-1 (``size`` is width x height).
#: The GUI's default size for a Requirement is unverified: eaedit uses its default 90 x 70.
_KNOWN_PLACEMENT_DIFFERENCES = {
    "attr_sequence": _API_PLACEMENT,
    "attr_objectstyle": _API_PLACEMENT,
    "size": _API_PLACEMENT,
}


def _probe5_client(tmp_path) -> tuple[TestClient, Path]:
    model = tmp_path / "nafv4.qea"
    shutil.copy(PROBE5, model)
    models = Models()
    models.add(Config(model=model), name="nafv4", default=True)
    app = create_app(models, "t")
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(app.state.cookie, "t")
    return c, model


def test_toolbox_of_a_logical_diagram_offers_a_verified_requirement(tmp_path):
    c, model = _probe5_client(tmp_path)
    tools = _tools(c.get(f"{API}/diagrams/{PROBE5_CANVAS}/toolbox").json())
    tool = tools["plain:Requirement"]
    assert tool["kind"] == "element" and tool["op"] == "create_and_place" and tool["label"] == "Requirement"
    assert tool["args"]["type"] == "Requirement" and tool["args"]["stereotypes"] == []
    assert tool["args"]["diagram"] == PROBE5_CANVAS
    assert tool["verified"] is True


def test_toolbox_of_a_diagram_without_requirements_offers_none(idl_client):
    c, model = idl_client
    # identifier is a Custom diagram showing no Requirement
    tools = _tools(c.get(f"{API}/diagrams/{_guid(model, IDENT)}/toolbox").json())
    assert "plain:Requirement" not in tools


def test_toolbox_offers_a_requirement_on_any_diagram_showing_one(tmp_path):
    model = tmp_path / "m.qea"
    shutil.copy(DATA / "nafv4.qea", model)
    s = Session.open(model, focus=[], policy="off")
    s.create_and_place(IDENT, DATA_PACKAGE, "REQ-9", type="Requirement")
    workspace = SimpleNamespace(config=SimpleNamespace(idl_configs=[]))
    diagram = guid_of(s.working.resolve(s.find(IDENT, kinds=("diagram",))))
    tools = {t.id for section in toolbox(s, workspace, diagram).sections for t in section.items}
    assert "plain:Requirement" in tools


def test_create_and_place_requirement_matches_ea(tmp_path):
    model = tmp_path / "probe5.qea"
    shutil.copy(PROBE5, model)
    s = Session.open(model, focus=[], policy="off")
    ea = s.working.get("t_object", PROBE5_REQ).values
    package = guid_of(s.working.resolve(ea["attr_package_id"]))
    result = s.run("create_and_place", diagram=PROBE5_CANVAS, package=package, name="REQ-2", type="Requirement")
    assert not [w for w in result.warnings if w.code in ("unverified-default", "unverified-kind")]
    ours = s.working.get("t_object", result.guid).values
    assert set(ours) == set(ea)
    differ = {
        column: (ours[column], ea[column]) for column in ea if column not in _OWN_COLUMNS and ours[column] != ea[column]
    }
    assert differ == {k: differ[k] for k in _KNOWN_REQUIREMENT_DIFFERENCES}, differ


def _placement(s, diagram: str, element: str) -> dict:
    """The element's t_diagramobjects row on ``diagram`` with its size, without what a placement sets itself."""
    (row,) = [
        o.values
        for o in s.working.records("t_diagramobjects")
        if o.values["attr_diagram_id"].key == diagram and o.values["attr_object_id"].key == element
    ]
    left, top, right, bottom = from_ea(row)
    own = {"attr_object_id", "attr_rectleft", "attr_recttop", "attr_rectright", "attr_rectbottom"}
    return {**{k: v for k, v in row.items() if k not in own}, "size": (right - left, bottom - top)}


def test_placed_requirement_matches_eas_placement_but_for_the_api_form(tmp_path):
    model = tmp_path / "probe5.qea"
    shutil.copy(PROBE5, model)
    s = Session.open(model, focus=[], policy="off")
    ea = _placement(s, PROBE5_CANVAS, PROBE5_REQ)
    assert (ea["attr_sequence"], ea["attr_objectstyle"], ea["size"]) == (999999, None, (120, 70))
    # EA's API placed the classes beside it the same way: the differences come from the placement, not the kind
    for name, element in PROBE5_CLASSES.items():
        assert _placement(s, PROBE5_CANVAS, element) == ea, name
    package = guid_of(s.working.resolve(s.working.get("t_object", PROBE5_REQ).values["attr_package_id"]))
    guid = s.create_and_place(PROBE5_CANVAS, package, "REQ-2", type="Requirement").guid
    ours = _placement(s, PROBE5_CANVAS, guid)
    assert set(ours) == set(ea)
    differ = {column: (ours[column], ea[column]) for column in ea if ours[column] != ea[column]}
    assert set(differ) == set(_KNOWN_PLACEMENT_DIFFERENCES), differ
    # the GUI form, as for a Class
    assert ours["attr_objectstyle"] == f"DUID={ours['attr_objectstyle'][5:13]};HideIcon=0;"
    assert ours["size"] == (90, 70)
