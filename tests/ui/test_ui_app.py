from click.testing import CliRunner
from fastapi.testclient import TestClient

from eaedit.cli import cli


def test_api_refuses_without_token(app):
    assert TestClient(app).get("/api/models").status_code == 401


def test_token_query_sets_cookie(app):
    c = TestClient(app)
    r = c.get("/?token=t")
    assert r.status_code == 200
    assert "eaedit_token" in r.cookies
    assert c.get("/api/models").status_code == 200


def test_wrong_token_refused(app):
    c = TestClient(app)
    c.cookies.set("eaedit_token", "x")
    assert c.get("/api/models").status_code == 401


def test_models_lists_default(client, model_copy):
    assert client.get("/api/models").json() == [
        {"name": "nafv4", "path": str(model_copy), "default": True, "layers": ["NAFv4"]}
    ]


def test_reader_serves_known_model(client):
    r = client.get("/api/models/nafv4/tree")
    assert r.status_code == 200
    assert r.json()


def test_reader_unknown_model_is_404(client):
    r = client.get("/api/models/typo/tree")
    assert r.status_code == 404
    assert "typo" in r.json()["detail"]


def test_serve_help():
    r = CliRunner().invoke(cli, ["serve", "--help"])
    assert r.exit_code == 0
    assert "--host" in r.output
