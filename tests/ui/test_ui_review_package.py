"""A review-only session: ``eaedit serve --review CHANGES MODEL`` replays a change package into a session nobody can
commit, discard or edit, and the model file and its working file are never written."""

import hashlib
import shutil
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner
from fastapi.testclient import TestClient

from eaedit.cli import cli
from eaedit.errors import EaeditError
from eaedit.mcp import package
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import REVIEW_ONLY, WORKING_FILE, Config, Workspace
from eaedit.ui.app import create_app

DATA = Path(__file__).parent.parent / "data" / "nafv4.qea"
API = "/api/models/nafv4"
STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"
FLEX_NAME = "{94C34A94-F3BE-4b45-93DA-124E424CDD55}"
MISSING = "{00000000-0000-0000-0000-000000000000}"
READ_ONLY = {"detail": "read-only review link"}


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def changes(tmp_path) -> Path:
    """A change package made on its own copy of the model: Store renamed, FlexibleName's notes set."""
    source = tmp_path / "author" / "nafv4.qea"
    source.parent.mkdir()
    shutil.copy(DATA, source)
    workspace = Workspace(Config(model=source))
    workspace.open_session()
    workspace.run("update_element", {"el": STORE, "name": "Shop"}, actor="ui")
    workspace.run("update_element", {"el": FLEX_NAME, "notes": "flexible"}, actor="ui")
    target = package.export_changes(workspace, "rename-store")
    workspace.discard()
    workspace.close()
    return target / package.CHANGES_FILE


@pytest.fixture
def reviewer_model(tmp_path) -> Path:
    """The colleague's own copy of the model."""
    model = tmp_path / "colleague" / "nafv4.qea"
    model.parent.mkdir()
    shutil.copy(DATA, model)
    return model


def _app(model: Path, changes: Path):
    models = Models()
    models.add(Config(model=model), name="nafv4", default=True)
    models.get("nafv4").open_review(changes)
    return create_app(models, "t", review_token="r", review_only=True)


def _client(app, cookie: str, token: str) -> TestClient:
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(cookie, token)
    return c


@pytest.fixture
def review_app(reviewer_model, changes):
    return _app(reviewer_model, changes)


@pytest.fixture
def holder(review_app):
    """Whoever holds the first (author) token of a review-only server: a reviewer all the same."""
    return _client(review_app, review_app.state.cookie, "t")


def test_everyone_is_a_reviewer(review_app, holder):
    assert holder.get("/api/me").json() == {"role": "reviewer"}
    other = _client(review_app, review_app.state.review_cookie, "r")
    assert other.get("/api/me").json() == {"role": "reviewer"}


def test_the_change_list_is_the_packages_ops(holder, changes):
    listed = holder.get(f"{API}/changes").json()
    assert [c["op"] for c in listed] == ["update_element", "update_element"]
    saved = yaml.safe_load(changes.read_text(encoding="utf-8"))
    assert [c["serial"] for c in listed] == [op["serial"] for op in saved["ops"]]
    # the package's session id: a comment on a change names the same change after a restart
    assert {c["session_id"] for c in listed} == {saved["session_id"]}
    review = holder.get(f"{API}/review").json()
    assert review["pending"] == 2
    assert review["package"] == "rename-store/changes.yaml"  # not the server's own path
    assert review["failing"] is None
    assert [g["name"] for g in review["groups"]] == ["Shop", "FlexibleName"]
    session = holder.get(f"{API}/session").json()
    assert session["open"] is True and session["pending"] == 2


def test_before_is_the_model_file_after_the_replayed_package(holder):
    shop = holder.get(f"{API}/items/{STORE}").json()
    assert shop["name"] == "Shop"
    group = holder.get(f"{API}/review").json()["groups"][0]
    diagram = group["changes"][0]["diagrams"][0]
    before = holder.get(f"{API}/review/diagrams/{diagram}", params={"side": "before"}).json()
    after = holder.get(f"{API}/review/diagrams/{diagram}", params={"side": "after"}).json()
    assert STORE in after["marks"]["changed"]
    names = {o["element"]: o["name"] for o in before["view"]["objects"]}
    assert names[STORE] == "Store"
    assert {o["element"]: o["name"] for o in after["view"]["objects"]}[STORE] == "Shop"


def test_commit_discard_and_ops_are_refused(holder):
    for method, path, body in (
        ("POST", f"{API}/session/commit", None),
        ("DELETE", f"{API}/session", None),
        ("POST", f"{API}/session", {}),
        ("POST", f"{API}/ops", {"op": "update_element", "args": {"el": STORE, "name": "X"}}),
        ("POST", f"{API}/ops/undo", None),
        ("POST", f"{API}/ops/0/revert", {"serial": 1, "session_id": "x"}),
    ):
        r = holder.request(method, path, json=body)
        assert r.status_code == 403, (method, path, r.text)
        assert r.json() == READ_ONLY
    assert holder.get(f"{API}/review").json()["pending"] == 2


def test_the_workspace_itself_refuses_every_write(reviewer_model, changes):
    """The second line, under the role: the review-only workspace never edits, saves, commits or discards."""
    workspace = Workspace(Config(model=reviewer_model))
    workspace.open_review(changes)
    for call in (
        lambda: workspace.run("update_element", {"el": STORE, "name": "X"}),
        workspace.commit,
        workspace.discard,
        workspace.undo,
        workspace.save,
        lambda: workspace.revert(0),
        lambda: workspace.open_session(),
        lambda: package.apply_changes(workspace, changes),
    ):
        with pytest.raises(EaeditError, match=REVIEW_ONLY):
            call()
    assert workspace.session is not None and len(workspace.session.log) == 2
    workspace.close()


def test_nothing_is_written(reviewer_model, changes):
    before = _digest(reviewer_model)
    package_files = sorted(p.name for p in changes.parent.iterdir())
    app = _app(reviewer_model, changes)
    c = _client(app, app.state.cookie, "t")
    c.get(f"{API}/review")
    c.post(f"{API}/session/commit")
    c.delete(f"{API}/session")
    app.state.models.get("nafv4").close()
    assert _digest(reviewer_model) == before
    out_dir = reviewer_model.parent / "eaedit-out"
    assert not (out_dir / WORKING_FILE).exists()
    assert not out_dir.exists()
    assert sorted(p.name for p in changes.parent.iterdir()) == package_files


def test_a_failing_op_is_reported_and_earlier_ops_still_reviewed(reviewer_model, changes):
    """A package from another copy of the model that no longer applies: the ops before the failing one replay."""
    data = yaml.safe_load(changes.read_text(encoding="utf-8"))
    bad = dict(data["ops"][0], serial=2, args={"el": MISSING, "name": "Gone"})
    later = dict(data["ops"][1], serial=3)
    data["ops"] = [data["ops"][0], bad, later]
    data["next_serial"] = 4
    changes.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    app = _app(reviewer_model, changes)
    c = _client(app, app.state.review_cookie, "r")
    review = c.get(f"{API}/review").json()
    assert review["pending"] == 1
    assert [g["name"] for g in review["groups"]] == ["Shop"]
    assert review["failing"].startswith("op 2 update_element(")
    assert MISSING in review["failing"]
    assert "1 later operation(s) not replayed" in review["failing"]
    assert [c["serial"] for c in c.get(f"{API}/changes").json()] == [1]


def test_a_package_directory_is_taken_too(reviewer_model, changes):
    workspace = Workspace(Config(model=reviewer_model))
    result = workspace.open_review(changes.parent)
    assert (result.resumed, result.total) == (2, 2)
    assert workspace.review.changes == changes
    workspace.close()


def test_no_change_file_is_an_error(reviewer_model, tmp_path):
    workspace = Workspace(Config(model=reviewer_model))
    with pytest.raises(EaeditError, match="no change file"):
        workspace.open_review(tmp_path / "nothing")


def test_live_server_has_no_package(client):
    review = client.get(f"{API}/review").json()
    assert review["package"] is None and review["failing"] is None


def test_serve_review_cli(monkeypatch, reviewer_model, changes):
    seen = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(app=app))
    monkeypatch.setenv("EAEDIT_UI_TOKEN", "tok")
    monkeypatch.setenv("EAEDIT_UI_REVIEW_TOKEN", "rev")
    r = CliRunner().invoke(cli, ["serve", "--review", str(changes), str(reviewer_model), "--port", "8765"])
    assert r.exit_code == 0, r.output
    assert "review-only session of" in r.output and "replayed 2 of 2" in r.output
    assert "http://127.0.0.1:8765/?token=tok" in r.output
    assert "token=rev" not in r.output  # one link: everyone is a reviewer
    app = seen["app"]
    c = _client(app, app.state.cookie, "tok")
    assert c.get("/api/me").json() == {"role": "reviewer"}
    assert c.post(f"{API}/session/commit").json() == READ_ONLY
    assert [x["op"] for x in c.get(f"{API}/changes").json()] == ["update_element", "update_element"]


def test_serve_review_cli_reports_a_failing_op(monkeypatch, reviewer_model, changes):
    data = yaml.safe_load(changes.read_text(encoding="utf-8"))
    data["ops"][1]["args"]["el"] = MISSING
    changes.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: None)
    r = CliRunner().invoke(cli, ["serve", "--review", str(changes), str(reviewer_model)])
    assert r.exit_code == 0, r.output
    assert "replayed 1 of 2" in r.output and "op 2 update_element(" in r.output


def test_a_diverged_copy_where_the_element_was_deleted_and_committed(reviewer_model, changes):
    """The colleague's copy moved on: FlexibleName deleted and committed there, so the package's second op fails."""
    mine = Workspace(Config(model=reviewer_model))
    mine.open_session()
    mine.run("delete_element", {"el": FLEX_NAME})
    mine.commit()
    mine.close()
    app = _app(reviewer_model, changes)
    c = _client(app, app.state.review_cookie, "r")
    review = c.get(f"{API}/review").json()
    assert review["pending"] == 1
    assert [g["name"] for g in review["groups"]] == ["Shop"]
    assert review["failing"].startswith("op 2 update_element(") and FLEX_NAME in review["failing"]
    assert "0 later operation(s) not replayed" in review["failing"]
    app.state.models.get("nafv4").close()


def test_view_settings_refused_by_the_workspace_itself(reviewer_model, changes):
    """Even on an app that does not know it is review-only (an author token), the workspace refuses the view PUT."""
    models = Models()
    models.add(Config(model=reviewer_model), name="nafv4", default=True)
    models.get("nafv4").open_review(changes)
    app = create_app(models, "t", review_token="r")
    c = _client(app, app.state.cookie, "t")
    assert c.get("/api/me").json() == {"role": "author"}
    diagram = c.get(f"{API}/review").json()["groups"][0]["changes"][0]["diagrams"][0]
    r = c.put(f"{API}/diagrams/{diagram}/view", json={"separate": [], "notes_on_shapes": True})
    assert r.status_code == 403 and r.json() == {"detail": REVIEW_ONLY}
    assert not reviewer_model.with_name("nafv4.eaedit-view.yaml").exists()
    models.get("nafv4").close()


def test_a_comment_names_a_change_of_the_package(holder):
    change = holder.get(f"{API}/changes").json()[0]
    ok = {"serial": change["serial"], "session_id": change["session_id"]}
    for target in ({"serial": 99, "session_id": change["session_id"]}, {"serial": change["serial"], "session_id": "x"}):
        r = holder.post(f"{API}/comments", json={"target": target, "name": "Ada", "text": "hm"})
        assert r.status_code == 422, target
        assert "package under review" in r.json()["detail"]
    assert holder.post(f"{API}/comments", json={"target": ok, "name": "Ada", "text": "hm"}).status_code == 200


def test_a_re_export_keeps_the_reviewers_comments(tmp_path, reviewer_model, changes):
    """``export_changes(overwrite=True)`` replaces the package, but not the comments a review left beside it."""
    app = _app(reviewer_model, changes)
    c = _client(app, app.state.review_cookie, "r")
    change = c.get(f"{API}/changes").json()[0]
    target = {"serial": change["serial"], "session_id": change["session_id"]}
    assert c.post(f"{API}/comments", json={"target": target, "name": "Ada", "text": "keep me"}).status_code == 200
    app.state.models.get("nafv4").close()
    side = changes.with_name("changes.comments.yaml")
    saved = side.read_bytes()

    source = tmp_path / "author" / "nafv4.qea"  # the author's model, where the package was made
    workspace = Workspace(Config(model=source))
    workspace.open_session()
    workspace.run("update_element", {"el": STORE, "name": "Shop"}, actor="ui")
    target_dir = package.export_changes(workspace, "rename-store", overwrite=True)
    workspace.discard()
    workspace.close()
    assert target_dir == changes.parent
    assert side.read_bytes() == saved
    assert len(yaml.safe_load(changes.read_text(encoding="utf-8"))["ops"]) == 1  # the package itself was replaced
