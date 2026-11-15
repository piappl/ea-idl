from click.testing import CliRunner
from fastapi.testclient import TestClient

from eaedit.cli import cli
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config
from eaedit.ui.app import create_app


def test_api_refuses_without_token(app):
    assert TestClient(app).get("/api/models").status_code == 401


def test_token_query_sets_cookie(app):
    c = TestClient(app)
    r = c.get("/?token=t")
    assert r.status_code == 200
    assert app.state.cookie in r.cookies
    assert c.get("/api/models").status_code == 200


def test_wrong_token_refused(app):
    c = TestClient(app)
    c.cookies.set(app.state.cookie, "x")
    assert c.get("/api/models").status_code == 401


def test_cookie_name_per_token_httponly_strict(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    first, second = create_app(models, "one"), create_app(models, "two")
    assert first.state.cookie != second.state.cookie
    assert first.state.cookie.startswith("eaedit_")
    for app, token in ((first, "one"), (second, "two")):
        header = TestClient(app).get(f"/?token={token}").headers["set-cookie"]
        assert header.startswith(f"{app.state.cookie}={token};")
        assert "HttpOnly" in header
        assert "SameSite=strict" in header or "SameSite=Strict" in header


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


def test_serve_token_from_environment(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(kw))
    monkeypatch.setenv("EAEDIT_UI_TOKEN", "fixed-token")
    model = tmp_path / "m.qea"
    model.write_bytes(b"")
    r = CliRunner().invoke(cli, ["serve", str(model), "--port", "8123"])
    assert r.exit_code == 0, r.output
    assert "http://127.0.0.1:8123/?token=fixed-token" in r.output


def _serve_output(monkeypatch, tmp_path, *args):
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: None)
    monkeypatch.setenv("EAEDIT_UI_TOKEN", "tok")
    model = tmp_path / "m.qea"
    model.write_bytes(b"")
    r = CliRunner().invoke(cli, ["serve", str(model), "--port", "8765", *args])
    assert r.exit_code == 0, r.output
    return r.output


def test_url_host_printed(monkeypatch, tmp_path):
    assert "http://localhost:8765/?token=tok" in _serve_output(monkeypatch, tmp_path, "--host", "0.0.0.0")
    assert "http://localhost:8765/?token=tok" in _serve_output(monkeypatch, tmp_path, "--host", "::")
    out = _serve_output(monkeypatch, tmp_path, "--host", "0.0.0.0", "--url-host", "10.0.0.5")
    assert "http://10.0.0.5:8765/?token=tok" in out
    assert "http://[::1]:8765/?token=tok" in _serve_output(monkeypatch, tmp_path, "--host", "::1")
    assert "http://[fd00::5]:8765/?token=tok" in _serve_output(
        monkeypatch, tmp_path, "--host", "::", "--url-host", "fd00::5"
    )
    assert "http://[fd00::5]:8765/?token=tok" in _serve_output(monkeypatch, tmp_path, "--url-host", "[fd00::5]")


def test_writes_need_the_eaedit_header(app):
    """A cross-site form or request cannot set a custom header: every write must carry X-Eaedit: 1."""
    c = TestClient(app)
    c.cookies.set(app.state.cookie, "t")
    api = "/api/models/nafv4/session"
    assert c.get(api).status_code == 200
    for method in ("post", "delete"):
        r = getattr(c, method)(api)
        assert r.status_code == 403, method
        assert r.json() == {"detail": "missing X-Eaedit header"}
    assert c.post(api, headers={"X-Eaedit": "0"}, json={}).status_code == 403
    assert c.post(api, headers={"X-Eaedit": "1"}, json={}).status_code == 200
    # the token is still checked first
    stranger = TestClient(app, headers={"X-Eaedit": "1"})
    assert stranger.post(api, json={}).status_code == 401
