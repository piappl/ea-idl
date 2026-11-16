"""IDL per element and the IDL diff of the session, from the workspace's eaidl configs."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eaedit.mcp.idl import element_idl
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config
from eaedit.ui.app import create_app

API = "/api/models/nafv4"
STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"
CONFIG = Path(__file__).parent.parent / "data" / "config.yaml"


def _client(model_copy, configs):
    models = Models()
    models.add(Config(model=model_copy, idl_configs=configs), name="nafv4", default=True)
    app = create_app(models, "t")
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(app.state.cookie, "t")
    return c


@pytest.fixture
def idl_client(model_copy):
    return _client(model_copy, [CONFIG])


def _open(client):
    r = client.post(f"{API}/session", json={"focus": ["Model::core"], "policy": "package"})
    assert r.status_code == 200, r.text


def _add(client):
    r = client.post(f"{API}/ops", json={"op": "add_attribute", "args": {"el": STORE, "name": "zazolc", "type": "long"}})
    assert r.status_code == 200, r.text


def test_no_config_is_unavailable(client):
    assert client.get(f"{API}/items/{STORE}/idl").json() == {"available": False, "text": "", "error": None}
    assert client.get(f"{API}/review/idl").json() == {"available": False, "diffs": []}


def test_element_idl(idl_client):
    body = idl_client.get(f"{API}/items/{STORE}/idl").json()
    assert body["available"] and body["error"] is None
    assert "struct Store" in body["text"] and "sequence_regular" in body["text"]
    assert "struct Message" not in body["text"]


def test_attribute_idl_is_its_line(idl_client):
    _open(idl_client)
    _add(idl_client)
    assert "zazolc" in idl_client.get(f"{API}/items/{STORE}/idl").json()["text"]
    rows = idl_client.get(f"{API}/items/{STORE}").json()["attributes"]
    attr = next(a for a in rows if a["name"] == "zazolc")["guid"]
    body = idl_client.get(f"{API}/items/{attr}/idl").json()
    assert "zazolc" in body["text"] and "struct" not in body["text"] and body["error"] is None


def test_diff_shows_added_attribute(idl_client):
    _open(idl_client)
    _add(idl_client)
    body = idl_client.get(f"{API}/review/idl").json()
    assert body["available"] and len(body["diffs"]) == 1
    diff = body["diffs"][0]
    assert diff["config"] == "config.yaml" and diff["error"] is None
    assert "+" in diff["unified"] and "zazolc" in diff["unified"]


def test_broken_config_is_an_error_not_a_500(model_copy, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("no_such_option: 1\n", encoding="utf-8")
    client = _client(model_copy, [bad])
    body = client.get(f"{API}/items/{STORE}/idl").json()
    assert body["available"] and body["error"] and body["text"] == ""
    _open(client)
    diff = client.get(f"{API}/review/idl").json()["diffs"][0]
    assert diff["error"] and diff["unified"] == ""


def test_unknown_item_is_404(idl_client):
    assert idl_client.get(f"{API}/items/{{nope}}/idl").status_code == 404


SAMPLE = """module a {
    module b {
        @optional
        struct Store {
            @key
            long id;
            sequence<long> items[2];
        };
    };
    module c {
        struct Store {
            long other;
        };
        enum Color {
            RED,
            GREEN
        };
    };
};
"""


def test_slicing():
    store = element_idl(SAMPLE, "Store", ["a", "b"])
    assert store.splitlines()[0].strip() == "@optional" and "id;" in store and "other" not in store
    assert "other" in element_idl(SAMPLE, "Store", ["c"])
    assert element_idl(SAMPLE, "Store", ["b"], "id").strip().splitlines() == ["@key", "long id;"]
    assert element_idl(SAMPLE, "Store", ["b"], "items").strip() == "sequence<long> items[2];"
    assert element_idl(SAMPLE, "Color", ["c"], "GREEN").strip() == "GREEN"
    assert element_idl(SAMPLE, "Missing", []) is None
