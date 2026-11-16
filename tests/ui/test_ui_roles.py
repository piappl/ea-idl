"""The read-only reviewer role: a second token whose holder may read everything and write nothing (but comments)."""

import re

import pytest
from click.testing import CliRunner
from fastapi import APIRouter, Request
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from eaedit.cli import cli
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config
from eaedit.ui.app import SAFE_METHODS, cookie_name, create_app, reviewer_writable

READ_ONLY = {"detail": "read-only review link"}

#: Write routes a reviewer may call, as (method, path). Comments (a later addition) are the only ones meant to be here.
REVIEWER_WRITES: set[tuple[str, str]] = set()


@pytest.fixture
def roles_app(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    return create_app(models, "t", review_token="r")


@pytest.fixture
def reviewer(roles_app):
    c = TestClient(roles_app, headers={"X-Eaedit": "1"})
    c.cookies.set(roles_app.state.review_cookie, "r")
    return c


@pytest.fixture
def author(roles_app):
    c = TestClient(roles_app, headers={"X-Eaedit": "1"})
    c.cookies.set(roles_app.state.cookie, "t")
    return c


def _routes(app):
    """Every route of the app, those of included routers too, with its full path, methods and endpoint."""
    return [route for route in iter_route_contexts(app.routes) if route.methods]


def _writes(app) -> list[tuple[str, str]]:
    return sorted(
        (method, route.path) for route in _routes(app) for method in route.methods if method not in SAFE_METHODS
    )


def _url(path: str) -> str:
    """``path`` with its parameters filled: the model by name, every other one by a placeholder."""
    return re.sub(r"\{(\w+)(:\w+)?\}", lambda m: "nafv4" if m[1] == "model" else "1", path)


def test_me_names_the_role(author, reviewer):
    assert author.get("/api/me").json() == {"role": "author"}
    assert reviewer.get("/api/me").json() == {"role": "reviewer"}


def test_the_write_routes_are_the_known_ones(roles_app):
    """A sanity check on the enumeration below: the routes it walks include each kind of write."""
    writes = _writes(roles_app)
    for expected in (
        ("POST", "/api/models/{model}/session"),
        ("DELETE", "/api/models/{model}/session"),
        ("POST", "/api/models/{model}/session/commit"),
        ("POST", "/api/models/{model}/ops"),
        ("POST", "/api/models/{model}/ops/undo"),
        ("POST", "/api/models/{model}/ops/{index}/revert"),
        ("PUT", "/api/models/{model}/diagrams/{guid}/view"),
        ("POST", "/api/models/{model}/text/{scope}/{guid}/apply"),
    ):
        assert expected in writes


def test_every_write_route_refuses_the_reviewer(roles_app, reviewer):
    """Walks the app's routes, so a write route added later without the author guard fails here."""
    writes = _writes(roles_app)
    assert writes
    for method, path in writes:
        if (method, path) in REVIEWER_WRITES:
            continue
        r = reviewer.request(method, _url(path), json={})
        assert r.status_code == 403, (method, path, r.status_code, r.text)
        assert r.json() == READ_ONLY, (method, path)


def test_reviewer_writable_routes_are_exactly_the_allowed_ones(roles_app):
    marked = {
        (method, route.path)
        for route in _routes(roles_app)
        if getattr(route.endpoint, "reviewer_writable", False)
        for method in route.methods
        if method not in SAFE_METHODS
    }
    assert marked == REVIEWER_WRITES


def test_a_route_marked_reviewer_writable_takes_the_reviewers_write(model_copy):
    """The opt-in a reviewer write (comments) uses: marked on an included router's endpoint, it passes the guard."""
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    router = APIRouter(prefix="/api/models/{model}")

    @router.post("/probe")
    @reviewer_writable
    def probe(request: Request, model: str) -> dict:
        return {"role": request.state.role}

    @router.post("/probe-unmarked")
    def unmarked(model: str) -> dict:
        return {}

    app = create_app(models, "t", review_token="r")
    app.include_router(router)
    app.router.routes.insert(0, app.router.routes.pop())  # ahead of the static mount, which would shadow it
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(app.state.review_cookie, "r")
    assert c.post("/api/models/nafv4/probe").json() == {"role": "reviewer"}
    assert c.post("/api/models/nafv4/probe-unmarked").json() == READ_ONLY


def test_reviewer_refused_before_the_body_is_read(reviewer):
    """No body, a malformed one: still the role's 403, not a 422 telling the reviewer what the route wants."""
    assert reviewer.post("/api/models/nafv4/ops").json() == READ_ONLY
    assert reviewer.post("/api/models/nafv4/ops", content=b"{not json").json() == READ_ONLY


def test_reviewer_reads(reviewer):
    for path in ("/api/models", "/api/models/nafv4/tree", "/api/models/nafv4/session", "/api/models/nafv4/review"):
        assert reviewer.get(path).status_code == 200, path


def test_author_unaffected(author):
    assert author.post("/api/models/nafv4/session", json={}).status_code == 200
    assert author.get("/api/models/nafv4/session").json()["open"] is True
    assert author.delete("/api/models/nafv4/session").status_code == 200


def test_reviewer_cannot_escalate_with_the_author_cookie_name(roles_app):
    """The author's cookie name carrying the review token is not the author: the value is checked, not the name."""
    c = TestClient(roles_app, headers={"X-Eaedit": "1"})
    c.cookies.set(roles_app.state.cookie, "r")
    assert c.get("/api/me").status_code == 401
    assert c.post("/api/models/nafv4/session", json={}).status_code == 401
    # nor does holding both cookies, the author's with the review token, make one an author
    c.cookies.set(roles_app.state.review_cookie, "r")
    assert c.get("/api/me").json() == {"role": "reviewer"}
    assert c.post("/api/models/nafv4/session", json={}).json() == READ_ONLY


def test_review_token_in_the_author_cookie_and_query(roles_app):
    """The review token given as ``?token=`` is the reviewer, whatever cookie name it might later travel under."""
    c = TestClient(roles_app, headers={"X-Eaedit": "1"})
    assert c.get("/api/me?token=r").json() == {"role": "reviewer"}
    assert c.post("/api/models/nafv4/session?token=r", json={}).json() == READ_ONLY


def test_review_link_sets_the_reviewer_cookie_and_drops_the_author_one(roles_app):
    """One browser holds one role at a time: the link opened last."""
    c = TestClient(roles_app, headers={"X-Eaedit": "1"})
    assert c.get("/?token=t").status_code == 200
    assert c.get("/api/me").json() == {"role": "author"}
    r = c.get("/?token=r")
    assert r.status_code == 200
    assert roles_app.state.review_cookie == cookie_name("r")
    assert c.cookies.get(roles_app.state.review_cookie) == "r"
    assert roles_app.state.cookie not in c.cookies
    assert c.get("/api/me").json() == {"role": "reviewer"}
    assert c.post("/api/models/nafv4/session", json={}).json() == READ_ONLY
    header = r.headers.get_list("set-cookie")[0]
    assert header.startswith(f"{roles_app.state.review_cookie}=r;")
    assert "HttpOnly" in header
    # and back
    c.get("/?token=t")
    assert c.get("/api/me").json() == {"role": "author"}


def test_review_token_random_by_default_and_never_the_author_token(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    one, two = create_app(models, "t"), create_app(models, "t")
    assert one.state.review_token != two.state.review_token
    assert one.state.review_token != "t"
    with pytest.raises(ValueError, match="differ"):
        create_app(models, "t", review_token="t")


def _serve(monkeypatch, tmp_path, *args, review: str | None = "rev"):
    seen = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(app=app))
    monkeypatch.setenv("EAEDIT_UI_TOKEN", "tok")
    if review is None:
        monkeypatch.delenv("EAEDIT_UI_REVIEW_TOKEN", raising=False)
    else:
        monkeypatch.setenv("EAEDIT_UI_REVIEW_TOKEN", review)
    model = tmp_path / "m.qea"
    model.write_bytes(b"")
    r = CliRunner().invoke(cli, ["serve", str(model), "--port", "8765", *args])
    assert r.exit_code == 0, r.output
    return r.output, seen["app"]


def test_serve_prints_the_review_link_on_loopback(monkeypatch, tmp_path):
    out, app = _serve(monkeypatch, tmp_path)
    assert "http://127.0.0.1:8765/?token=tok" in out
    assert "review link (read-only): http://127.0.0.1:8765/?token=rev" in out
    assert "only reachable from this machine" in out
    assert app.state.review_token == "rev"


def test_serve_prints_the_review_link_on_other_hosts(monkeypatch, tmp_path):
    out, _ = _serve(monkeypatch, tmp_path, "--host", "0.0.0.0", "--url-host", "10.0.0.5")
    assert "review link (read-only): http://10.0.0.5:8765/?token=rev" in out
    assert "only reachable from this machine" not in out
    assert "reachable from other machines" in out


def test_serve_random_review_token(monkeypatch, tmp_path):
    out, app = _serve(monkeypatch, tmp_path, review=None)
    token = app.state.review_token
    assert token and token != "tok"
    assert f"review link (read-only): http://127.0.0.1:8765/?token={token}" in out


def test_serve_refuses_one_token_for_both_roles(monkeypatch, tmp_path):
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: None)
    monkeypatch.setenv("EAEDIT_UI_TOKEN", "same")
    monkeypatch.setenv("EAEDIT_UI_REVIEW_TOKEN", "same")
    model = tmp_path / "m.qea"
    model.write_bytes(b"")
    r = CliRunner().invoke(cli, ["serve", str(model)])
    assert r.exit_code != 0
    assert "EAEDIT_UI_REVIEW_TOKEN" in r.output
