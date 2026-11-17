"""IDL per element and the IDL diff of the session, from the workspace's eaidl configs."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eaedit import resolve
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
    assert client.get(f"{API}/items/{STORE}/idl").json() == {
        "available": False,
        "text": "",
        "error": None,
        "config": None,
    }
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
    _add(client)
    review = client.get(f"{API}/review")
    assert review.status_code == 200
    assert review.json()["groups"]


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


def _guid(client, qualified):
    rs = client.app.state.models.get("nafv4").snapshot().working
    return resolve.guid_of(rs.resolve(resolve.find(rs, qualified)))


def _idl(client, qualified):
    return client.get(f"{API}/items/{_guid(client, qualified)}/idl").json()


def test_definition_wins_over_forward_declaration(idl_client):
    body = _idl(idl_client, "Model::core::recursion::Node")
    assert "struct Node {" in body["text"] and "children;" in body["text"]
    assert body["config"] == "config.yaml"


def test_block_comment_is_whole(idl_client):
    text = _idl(idl_client, "Model::core::common::types::Time")["text"]
    lines = [line.strip() for line in text.splitlines()]
    assert lines[0] == "/**" and "ISO timestamp" in text and lines.count("*/") == lines.count("/**") == 1
    assert lines[-1].endswith("Time;")


def test_enum_literal_has_prefixed_name():
    """eaidl writes an enum's literals prefixed with the enum's name: literal ONE_VALUE of enum E is E_ONE_VALUE."""
    text = "module a {\n    enum E {\n        E_ONE_VALUE,\n        E_OTHER_VALUE\n    };\n};\n"
    assert element_idl(text, "E", ["a"], "ONE_VALUE").strip() == "E_ONE_VALUE,"
    assert element_idl(text, "E", ["a"], "OTHER_VALUE").strip() == "E_OTHER_VALUE"
    assert element_idl(text, "E", ["a"], "MISSING") is None


def test_enum_literal_idl_endpoint(idl_client):
    enum = _guid(idl_client, "Model::core::data::FlexibleNameValues")
    literals = idl_client.get(f"{API}/items/{enum}").json()["attributes"]
    one = next(a for a in literals if a["name"].endswith("ONE_VALUE"))
    assert idl_client.get(f"{API}/items/{one['guid']}/idl").json()["text"].strip().rstrip(",") == (
        "FlexibleNameValues_ONE_VALUE"
    )


def test_duplicate_message_names(idl_client):
    core = _idl(idl_client, "Model::core::message::Message")
    assert "struct Message {" in core["text"] and "header" in core["text"]
    other = _idl(idl_client, "Model::L7::Message")
    assert other["text"] == "" and other["error"] is None


def test_member_matching_skips_comments():
    text = "module a {\n    struct S {\n        // note\n        /* id */\n        long id;\n    };\n};\n"
    assert element_idl(text, "S", ["a"], "note") is None
    assert element_idl(text, "S", ["a"], "id").strip().endswith("long id;")
    assert element_idl("module a {\n  struct S;\n  struct S {\n    long x;\n  };\n};\n", "S", ["a"]).count("x;") == 1
    assert element_idl("module a {\n  struct S;\n};\n", "S", ["a"]).strip() == "struct S;"


def test_after_side_generated_once(idl_client, monkeypatch):
    from eaedit.mcp import idl as gen

    _open(idl_client)
    _add(idl_client)
    calls = []
    real = gen._generate
    monkeypatch.setattr(gen, "_generate", lambda *a, **k: calls.append(a[1].name) or real(*a, **k))
    assert idl_client.get(f"{API}/items/{STORE}/idl").json()["error"] is None
    assert idl_client.get(f"{API}/review/idl").json()["diffs"][0]["error"] is None
    assert len(calls) == 2  # after (shared) + before; not three


def test_generation_does_not_hold_the_lock(model_copy, monkeypatch):
    """A write goes through while IDL is being generated; the result of the older version is not kept."""
    import json
    import threading
    import urllib.request

    from ui_server import serve

    from eaedit.mcp import idl as gen

    models = Models()
    models.add(Config(model=model_copy, idl_configs=[CONFIG]), name="nafv4", default=True)
    app = create_app(models, "t")
    started, release = threading.Event(), threading.Event()
    real = gen._generate
    calls = []

    def slow(*a, **k):
        calls.append(1)
        started.set()
        assert release.wait(20), "never released"
        return real(*a, **k)

    monkeypatch.setattr(gen, "_generate", slow)

    def call(base, method, path, body=None):
        req = urllib.request.Request(
            f"{base}{API}{path}?token=t",
            method=method,
            headers={"X-Eaedit": "1", "content-type": "application/json"},
            data=json.dumps(body).encode() if body is not None else None,
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())

    with serve(app) as base:
        call(base, "POST", "/session", {"focus": [], "policy": "connected"})
        got = {}
        reader = threading.Thread(target=lambda: got.setdefault("idl", call(base, "GET", f"/items/{STORE}/idl")))
        reader.start()
        assert started.wait(15)
        # the generation is waiting: a write must not be
        op = call(
            base, "POST", "/ops", {"op": "add_attribute", "args": {"el": STORE, "name": "zazolc", "type": "long"}}
        )
        assert op["index"] == 0
        release.set()
        reader.join(30)
        assert "struct Store" in got["idl"]["text"] and "zazolc" not in got["idl"]["text"]
        # generated for the old version: not kept, the next ask generates the new one
        assert "zazolc" in call(base, "GET", f"/items/{STORE}/idl")["text"]
        assert len(calls) == 2


def _fail_second_prepare(monkeypatch):
    """``Prepared`` raises on its second use only (a model copy that fails once)."""
    from eaedit.mcp import idl as gen

    real, uses = gen.Prepared, []

    def prepared(session):
        uses.append(1)
        if len(uses) == 2:
            raise OSError("disk full")
        return real(session)

    monkeypatch.setattr(gen, "Prepared", prepared)


def test_a_failed_copy_is_an_idl_error_and_leaves_no_job_behind(model_copy, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    second = tmp_path / "second.yaml"
    second.write_text(CONFIG.read_text())
    client = _client(model_copy, [CONFIG, second])
    _open(client)
    _add(client)
    _fail_second_prepare(monkeypatch)
    with ThreadPoolExecutor(1) as pool:
        body = pool.submit(lambda: client.get(f"{API}/review/idl")).result(timeout=120).json()
        assert [d["config"] for d in body["diffs"]] == ["config.yaml", "second.yaml"]
        assert body["diffs"][0]["error"] is None and "zazolc" in body["diffs"][0]["unified"]
        assert body["diffs"][1]["error"] == "OSError: disk full"
        # nothing claimed is left waiting: the next ask runs (the copy works again)
        again = pool.submit(lambda: client.get(f"{API}/review/idl")).result(timeout=120).json()
    assert [d["error"] for d in again["diffs"]] == [None, None]
    from eaedit.ui import idlview

    assert idlview._RUNNING == {}


def test_a_failed_copy_for_an_item_is_its_error(idl_client, monkeypatch):
    from eaedit.mcp import idl as gen

    def broken(session):
        raise OSError("disk full")

    monkeypatch.setattr(gen, "Prepared", broken)
    body = idl_client.get(f"{API}/items/{STORE}/idl").json()
    assert body == {"available": True, "text": "", "error": "OSError: disk full", "config": "config.yaml"}


def test_concurrent_asks_share_one_generation(model_copy, monkeypatch):
    import json
    import threading
    import time
    import urllib.request

    from ui_server import serve

    from eaedit.mcp import idl as gen

    models = Models()
    models.add(Config(model=model_copy, idl_configs=[CONFIG]), name="nafv4", default=True)
    app = create_app(models, "t")
    started, release = threading.Event(), threading.Event()
    real, calls = gen._generate, []

    def slow(*a, **k):
        calls.append(1)
        started.set()
        assert release.wait(20), "never released"
        return real(*a, **k)

    monkeypatch.setattr(gen, "_generate", slow)
    with serve(app) as base:

        def ask():
            with urllib.request.urlopen(f"{base}{API}/items/{STORE}/idl?token=t", timeout=60) as r:
                return json.loads(r.read())

        results = []
        threads = [threading.Thread(target=lambda: results.append(ask())) for _ in range(2)]
        threads[0].start()
        assert started.wait(15)
        threads[1].start()
        time.sleep(0.5)  # the second ask is in, waiting on the first's generation
        release.set()
        for t in threads:
            t.join(60)
    assert len(results) == 2 and all("struct Store" in r["text"] for r in results)
    assert len(calls) == 1
