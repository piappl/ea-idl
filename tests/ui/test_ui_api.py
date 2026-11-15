import json
import subprocess
import sys

from eaedit import Session
from eaedit.resolve import guid_of

STORE = "Model::core::data::Store"
IDENT = "Model::core::data::identifier"


def _guid(model_copy, name, kinds=("element",)):
    s = Session.open(model_copy, focus=[], policy="off")
    try:
        return guid_of(s.working.resolve(s.find(name, kinds=kinds)))
    finally:
        s.backend.close()


def test_tree_roots(client):
    r = client.get("/api/models/nafv4/tree")
    assert r.status_code == 200
    assert [n["name"] for n in r.json()] == ["Model"]


def test_tree_children(client):
    root = client.get("/api/models/nafv4/tree").json()[0]
    r = client.get("/api/models/nafv4/tree", params={"parent": root["guid"]})
    assert r.status_code == 200 and r.json()


def test_items_store(client, model_copy):
    r = client.get(f"/api/models/nafv4/items/{_guid(model_copy, STORE)}")
    assert r.status_code == 200
    assert len(r.json()["attributes"]) == 8


def test_diagram_identifier(client, model_copy):
    r = client.get(f"/api/models/nafv4/diagrams/{_guid(model_copy, IDENT, ('diagram',))}")
    assert r.status_code == 200
    assert len(r.json()["objects"]) == 5


def test_diagram_svg(client, model_copy):
    r = client.get(f"/api/models/nafv4/diagrams/{_guid(model_copy, IDENT, ('diagram',))}/svg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert "data-ea-diagram" in r.text


def test_unknown_guid_is_404(client):
    for path in ("items/nope", "diagrams/nope", "diagrams/nope/svg", "tree?parent=nope"):
        r = client.get(f"/api/models/nafv4/{path}")
        assert r.status_code == 404, path
        assert "detail" in r.json()


def test_unknown_model_is_404(client):
    for path in ("tree", "items/x", "diagrams/x", "diagrams/x/svg"):
        assert client.get(f"/api/models/typo/{path}").status_code == 404


def test_other_eaedit_error_is_400(client, monkeypatch):
    from eaedit.errors import InvalidOperationError
    from eaedit.ui import read

    def refuse(session, parent):
        raise InvalidOperationError("nope")

    monkeypatch.setattr(read, "children", refuse)
    r = client.get("/api/models/nafv4/tree")
    assert r.status_code == 400
    assert r.json() == {"detail": "nope"}


def test_reads_follow_file_on_disk(client, model_copy):
    guid = _guid(model_copy, STORE)
    assert client.get(f"/api/models/nafv4/items/{guid}").json()["name"] == "Store"
    s = Session.open(model_copy, focus=[], policy="off")
    s.run("update_element", el=guid, name="Renamed")
    s.commit()
    s.backend.close()
    assert client.get(f"/api/models/nafv4/items/{guid}").json()["name"] == "Renamed"


def test_large_non_ascii_notes_round_trip(client, model_copy):
    guid = _guid(model_copy, STORE)
    notes = ("Zażółć gęślą jaźń <b>bold</b>\r\n{\\rtf1\\ansi x}\r\n" * 400)[:20000]
    s = Session.open(model_copy, focus=[], policy="off")
    s.run("update_element", el=guid, notes=notes)
    s.commit()
    s.backend.close()
    assert client.get(f"/api/models/nafv4/items/{guid}").json()["notes"] == notes


def test_openapi_export_has_components():
    out = subprocess.run([sys.executable, "-m", "eaedit.ui.openapi"], capture_output=True, text=True, check=True).stdout
    schemas = json.loads(out)["components"]["schemas"]
    assert {"TreeNode", "Details", "DiagramView"} <= set(schemas)


def test_diagram_list(client, model_copy):
    r = client.get("/api/models/nafv4/diagrams")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 11
    ident = next(d for d in rows if d["guid"] == _guid(model_copy, IDENT, ("diagram",)))
    assert ident["name"] == "identifier" and ident["package"] == "Model::core::data"
    keys = [(d["package"].lower(), (d["name"] or "").lower()) for d in rows]
    assert keys == sorted(keys)
    by_name = {d["name"]: d["editable"] for d in rows}
    for name in ("identifier", "header", "L7", "flexible"):
        assert by_name[name] is True, name
    # the list's flag is the one the diagram view carries
    for d in rows:
        assert client.get(f"/api/models/nafv4/diagrams/{d['guid']}").json()["editable"] is d["editable"], d["name"]
