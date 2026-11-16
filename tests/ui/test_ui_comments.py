"""Comments: on a change or on an element, by author and reviewer alike, in a side file and never in the model."""

import hashlib
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml
import httpx
from fastapi.testclient import TestClient
from ui_server import serve

from eaedit.mcp import package
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config, Workspace
from eaedit.ui.app import create_app
from eaedit.ui import comments as comments_module
from eaedit.ui.comments import comments_file

DATA = Path(__file__).parent.parent / "data" / "nafv4.qea"
API = "/api/models/nafv4"
STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"
TEXT = "Why Shop and not Store? zq-comment-7"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def roles_app(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    return create_app(models, "t", review_token="r")


def _client(app, cookie: str, token: str) -> TestClient:
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(cookie, token)
    return c


@pytest.fixture
def author(roles_app):
    return _client(roles_app, roles_app.state.cookie, "t")


@pytest.fixture
def reviewer(roles_app):
    return _client(roles_app, roles_app.state.review_cookie, "r")


@pytest.fixture
def events(roles_app):
    seen = []
    publish = roles_app.state.events.publish
    roles_app.state.events.publish = lambda event: seen.append(event) or publish(event)
    return seen


def _post(client, target, text=TEXT, name="Ada"):
    return client.post(f"{API}/comments", json={"target": target, "name": name, "text": text})


def test_round_trip_on_an_element_and_on_a_change(author, reviewer, model_copy):
    assert author.get(f"{API}/comments").json() == []
    r = _post(reviewer, {"guid": STORE})
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["target"] == {"guid": STORE}
    assert first["author"] == "Ada" and first["text"] == TEXT and first["id"] and first["at"]
    author.post(f"{API}/session", json={})
    author.post(f"{API}/ops", json={"op": "update_element", "args": {"el": STORE, "name": "Shop"}})
    change = author.get(f"{API}/changes").json()[0]
    target = {"serial": change["serial"], "session_id": change["session_id"]}
    second = _post(author, target, text="Renamed on request", name="Bob").json()
    assert second["target"] == target and second["author"] == "Bob"
    listed = reviewer.get(f"{API}/comments").json()
    assert [c["id"] for c in listed] == [first["id"], second["id"]]
    assert listed[0] == first


def test_side_file_next_to_the_model_and_never_in_the_model(author, model_copy):
    before = _digest(model_copy)
    assert _post(author, {"guid": STORE}).status_code == 200
    side = model_copy.with_name("nafv4.eaedit-comments.yaml")
    assert comments_file(Workspace(Config(model=model_copy))) == side
    saved = yaml.safe_load(side.read_text(encoding="utf-8"))
    assert [c["text"] for c in saved["comments"]] == [TEXT]
    assert _digest(model_copy) == before
    # no session was opened for it, nothing staged
    assert author.get(f"{API}/session").json()["open"] is False
    assert not (model_copy.parent / "eaedit-out").exists()


def test_a_comment_is_an_event(reviewer, events):
    _post(reviewer, {"guid": STORE})
    assert [(e.type, e.touched) for e in events] == [("comment", [STORE])]


def test_bad_comments_are_refused(author):
    assert _post(author, {"guid": STORE}, name="  ").status_code == 422
    assert _post(author, {"guid": STORE}, text="").status_code == 422
    assert _post(author, {"guid": STORE}, text="x" * 20_001).status_code == 422
    assert _post(author, {}).status_code == 422
    assert _post(author, {"serial": 1}).status_code == 422
    assert author.get(f"{API}/comments").json() == []


def test_an_unreadable_side_file_is_left_alone(author, model_copy):
    side = model_copy.with_name("nafv4.eaedit-comments.yaml")
    side.write_text("comments: [unclosed", encoding="utf-8")
    assert author.get(f"{API}/comments").status_code == 400
    assert _post(author, {"guid": STORE}).status_code == 400
    assert side.read_text(encoding="utf-8") == "comments: [unclosed"


def test_unknown_model_is_404(author):
    assert author.get("/api/models/nope/comments").status_code == 404


def test_review_only_comments_go_next_to_the_package_and_apply_changes_ignores_them(tmp_path):
    """Comments on a package review sit beside its change file; applying the package for real neither reads nor
    carries them, so they never reach the model."""
    source = tmp_path / "author" / "nafv4.qea"
    source.parent.mkdir()
    shutil.copy(DATA, source)
    workspace = Workspace(Config(model=source))
    workspace.open_session()
    workspace.run("update_element", {"el": STORE, "name": "Shop"}, actor="ui")
    target = package.export_changes(workspace, "rename-store")
    workspace.discard()
    changes = target / package.CHANGES_FILE

    colleague = tmp_path / "colleague" / "nafv4.qea"
    colleague.parent.mkdir()
    shutil.copy(DATA, colleague)
    models = Models()
    models.add(Config(model=colleague), name="nafv4", default=True)
    models.get("nafv4").open_review(changes)
    app = create_app(models, "t", review_token="r", review_only=True)
    c = _client(app, app.state.review_cookie, "r")
    change = c.get(f"{API}/changes").json()[0]
    r = _post(c, {"serial": change["serial"], "session_id": change["session_id"]})
    assert r.status_code == 200, r.text
    side = target / "changes.comments.yaml"
    assert comments_file(models.get("nafv4")) == side
    assert TEXT in side.read_text(encoding="utf-8")
    assert not colleague.with_name("nafv4.eaedit-comments.yaml").exists()
    models.get("nafv4").close()

    # the author applies the package (comments beside it) to their model, and commits
    result = package.apply_changes(workspace, target)
    assert (result.resumed, result.total) == (1, 1)
    assert [op.name for op in workspace.session.log] == ["update_element"]
    workspace.commit()
    workspace.close()
    assert TEXT.encode() not in source.read_bytes()
    assert TEXT.encode("utf-16-le") not in source.read_bytes()


def test_names_and_texts_lose_control_and_bidi_characters(author):
    r = _post(author, {"guid": STORE}, name="Ada\u202e\u0007 \n Lovelace\u200b", text="line\u202e one\nline two\u0000")
    assert r.status_code == 200, r.text
    assert r.json()["author"] == "Ada Lovelace"
    assert r.json()["text"] == "line one\nline two"
    assert _post(author, {"guid": STORE}, name="\u202e\u2066").status_code == 422


def test_a_full_comments_file_refuses_more(author, monkeypatch):
    monkeypatch.setattr(comments_module, "MAX_COMMENTS", 2)
    assert _post(author, {"guid": STORE}).status_code == 200
    assert _post(author, {"guid": STORE}).status_code == 200
    r = _post(author, {"guid": STORE})
    assert r.status_code == 409 and "2 comments" in r.json()["detail"]
    assert len(author.get(f"{API}/comments").json()) == 2


def test_concurrent_posts_lose_none(roles_app):
    """Posts from many clients at once on a real server: each read-append-write runs under the app lock."""
    with serve(roles_app) as base:
        cookies = {roles_app.state.review_cookie: "r"}

        def post(i: int) -> int:
            with httpx.Client(base_url=base, cookies=cookies, headers={"X-Eaedit": "1"}) as c:
                body = {"target": {"guid": STORE}, "name": f"r{i}", "text": f"comment {i}"}
                return c.post(f"{API}/comments", json=body).status_code

        with ThreadPoolExecutor(8) as pool:
            assert set(pool.map(post, range(40))) == {200}
        with httpx.Client(base_url=base, cookies=cookies) as c:
            texts = sorted(x["text"] for x in c.get(f"{API}/comments").json())
    assert texts == sorted(f"comment {i}" for i in range(40))


def test_an_unwritable_side_file_is_a_readable_409(author, monkeypatch):
    def refuse(path, data):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(comments_module, "write_yaml", refuse)
    r = _post(author, {"guid": STORE})
    assert r.status_code == 409
    assert "could not be written" in r.json()["detail"] and "comments.yaml" in r.json()["detail"]
