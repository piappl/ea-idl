"""What the browser reads for plan 10's sequence edits: bound message labels, lifeline classifiers, operands, the
options the properties pane offers, the drop choices, and the review of each edit."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eaedit import Session
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config
from eaedit.ui.app import create_app
from eaedit.ui.read import details, diagram

DATA = Path(__file__).parent.parent / "data"
API = "/api/models/probe"
P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}"
ASSET1 = "{787820BD-43DC-424c-81C3-BA7A076C417C}"
ASSET2 = "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}"
MSG1 = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}"  # Message1 (paramvalues=Argument1), Asset1 -> Asset2
FRAGMENT = "{1D767722-FAF4-4264-A66D-A8AED18CC004}"
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
COMPUTE = "{9CDDE8AC-8F54-4563-920E-DB709038AB1F}"


@pytest.fixture
def path(tmp_path) -> Path:
    dest = tmp_path / "probe.qea"
    shutil.copyfile(DATA / "nafv4-probe.qea", dest)
    return dest


@pytest.fixture
def s(path):
    return Session.open(path, focus=[], policy="off")


@pytest.fixture
def client(path):
    models = Models()
    models.add(Config(model=path), name="probe", default=True)
    app = create_app(models, "t")
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(app.state.cookie, "t")
    assert c.post(f"{API}/session", json={"focus": [], "policy": "off"}).status_code == 200
    return c


def _message(view, guid):
    return next(m for m in view.messages if m.guid == guid)


def test_bound_message_label_takes_its_arguments_inside_the_brackets(s):
    s.set_classifier(ASSET2, ALPHA)
    guid = s.create_message(P6, ASSET1, ASSET2, operation=COMPUTE).guid
    assert _message(diagram(s, P6), guid).label == "compute()"  # not compute()()
    s.set_message_arguments(guid, arguments="42", assign_to="r")
    assert _message(diagram(s, P6), guid).label == "compute(42)"
    assert _message(diagram(s, P6), MSG1).label == "Message1(Argument1)"  # a name without brackets: as before


def test_classified_lifelines_name_their_classifier(s):
    instance = s.create_instance_lifeline(P6, ALPHA).guid
    s.place_lifeline(P6, ALPHA)
    by = {o.element: o for o in diagram(s, P6).objects}
    assert by[instance].shape == "lifeline" and by[instance].display_name == ": Alpha"
    assert by[ALPHA].shape == "lifeline" and by[ALPHA].display_name == "Alpha"


def test_fragment_operands_top_to_bottom(s):
    first = s.add_operand(FRAGMENT, "a").guid
    second = s.add_operand(FRAGMENT, "b").guid  # added at the bottom
    (fragment,) = [o for o in diagram(s, P6).objects if o.element == FRAGMENT]
    assert [(o.guid, o.guard, o.size) for o in fragment.operands] == [(first, "a", 40), (second, "b", 40)]
    d = details(s, FRAGMENT)
    assert [o.guid for o in d.operands] == [first, second]
    assert details(s, ASSET1).operands is None  # not a fragment


def test_message_details_offer_the_target_classifiers_operations(s):
    d = details(s, MSG1)
    assert d.operation_options == [] and "operation" not in d.refs  # Asset2 has no classifier yet
    s.set_classifier(ASSET2, ALPHA)
    d = details(s, MSG1)
    assert [(o.value, o.label) for o in d.operation_options] == [(COMPUTE, "compute()")]
    s.set_message_operation(MSG1, COMPUTE)
    s.set_message_arguments(MSG1, arguments="7", assign_to="r")
    d = details(s, MSG1)
    assert d.refs["operation"] == COMPUTE
    assert (d.fields["arguments"], d.fields["assign_to"]) == ("7", "r")


def test_lifeline_details_offer_classifiers(s):
    lifeline = s.create_and_place(P6, "{2C45CBAF-87B9-46b2-B01C-8A04E5964CD4}", name="L", type="Sequence").guid
    d = details(s, lifeline)
    assert ALPHA in [o.value for o in d.classifier_options]
    assert all(o.label for o in d.classifier_options)
    s.set_classifier(lifeline, ALPHA)
    assert details(s, lifeline).refs["classifier"] == ALPHA
    assert details(s, ALPHA).classifier_options == []  # a class is not classified


def test_sequence_view_offers_the_class_drops(s):
    drops = diagram(s, P6).drops
    assert [(d.label, d.op, d.element_arg, d.types) for d in drops] == [
        ("As instance", "create_instance_lifeline", "classifier", ["Class"]),
        ("As link", "place_lifeline", "element", ["Class"]),
    ]
    assert all(d.args == {"diagram": P6} for d in drops)
    other = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}"  # L7, a class diagram
    assert diagram(s, other).drops == []


def _op(client, op, **args):
    r = client.post(f"{API}/ops", json={"op": op, "args": args})
    assert r.status_code == 200, r.text
    return r.json()


def _groups(client):
    return client.get(f"{API}/review").json()["groups"]


def test_review_shows_each_edit_under_its_item(client):
    _op(client, "set_classifier", target=ASSET2, classifier=ALPHA)
    made = _op(client, "create_message", diagram=P6, source=ASSET1, target=ASSET2, operation=COMPUTE)["guid"]
    _op(client, "add_operand", fragment=FRAGMENT, guard="x > 2")
    groups = {g["guid"]: g for g in _groups(client)}
    (change,) = groups[made]["changes"]
    assert change["op"] == "create_message" and change["kind"] == "add"
    whats = {(e["what"], e["name"]) for e in change["effects"]}
    assert ("tag", "operation_guid") in whats and ("tag", "ea_guid") in whats
    (change,) = groups[FRAGMENT]["changes"]
    assert change["op"] == "add_operand"
    # the drops run one op each; undo takes each back whole
    _op(client, "create_instance_lifeline", diagram=P6, classifier=ALPHA, at=[700, 0])
    assert client.post(f"{API}/ops/undo").status_code == 200
    assert len(client.get(f"{API}/changes").json()) == 3


def test_server_svg_draws_the_same_texts(s):
    from eaedit.diagrams.render import render_working

    s.set_classifier(ASSET2, ALPHA)
    guid = s.create_message(P6, ASSET1, ASSET2, operation=COMPUTE).guid
    s.set_message_arguments(guid, arguments="42")
    s.create_instance_lifeline(P6, ALPHA)
    s.add_operand(FRAGMENT, "x > 2")
    svg = render_working(s, [P6])[P6].svg
    assert ">compute(42)<" in svg and ": Alpha" in svg and "[x &gt; 2]" in svg


def test_a_lost_binding_reads_as_missing(s):
    s.set_classifier(ASSET2, ALPHA)
    s.set_message_operation(MSG1, COMPUTE)
    d = details(s, MSG1)
    assert d.operation_state == "bound"
    s.set_classifier(ASSET2, None)
    d = details(s, MSG1)
    assert d.operation_state == "missing" and d.refs["operation"] == COMPUTE
    # the bound value stays a choice, so the select shows it and picking another one rebinds
    assert [(o.value, o.label) for o in d.operation_options] == [(COMPUTE, "compute() (missing)")]
    assert details(s, "{CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39}").operation_state == "unbound"


def test_xmi_exports_offer_no_sequence_edits(tmp_path):
    path = tmp_path / "model.xmi"
    shutil.copyfile(DATA / "nafv4-model.xmi", path)
    x = Session.open(path, focus=[], policy="off")
    assert diagram(x, P6).drops == []
    assert details(x, FRAGMENT).operands is None
    assert details(x, MSG1).operation_state is None
