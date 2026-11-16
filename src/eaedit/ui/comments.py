"""Comments on a change (``{serial, session_id}``) or an item (``{guid}``), by the author and the reviewer alike.

They never go into the model: a live session keeps them next to the model (``<model stem>.eaedit-comments.yaml``), a
review-only session next to the change package it reviews (``<change file stem>.comments.yaml``, which
``apply_changes`` never reads). Each post rewrites the file atomically under the app lock and tells every browser
(event ``comment``). An unreadable file is a 400 and is never overwritten; a file holds at most ``MAX_COMMENTS``.

A comment on a change of a review-only session must name one of the package's changes (the log never changes there).
In a live session the target is only checked for its shape: a change may be undone (its serial goes) and an element
deleted after it was commented on, and the comment stays all the same.

Comments are allowed next to a read-only model and in a review-only session: they are the one write such a model
takes, because they never go into the model. A side file that cannot be written is a 409 naming the file.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import yaml
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from eaedit.mcp.workspace import Workspace
from eaedit.ui.app import reviewer_writable
from eaedit.ui.edit import ACTOR, with_workspace
from eaedit.ui.schemas import ChangeTarget, Comment, CommentIn, ItemTarget
from eaedit.ui.view import write_yaml

router = APIRouter(prefix="/api/models/{model}")

#: Beside a live session's model: ``<model stem>`` + this.
LIVE_SUFFIX = ".eaedit-comments.yaml"
#: Beside a reviewed change package's change file: ``<change file stem>`` + this.
PACKAGE_SUFFIX = ".comments.yaml"
#: The most comments one file takes: a bound on what a (trusted, but self-declared) commenter can pile up.
MAX_COMMENTS = 2000


def comments_file(workspace: Workspace) -> Path:
    """Where ``workspace``'s comments are kept: next to the change package under review, else next to the model."""
    if workspace.review is not None:
        changes = workspace.review.changes
        return changes.with_name(changes.stem + PACKAGE_SUFFIX)
    model = workspace.config.model
    return model.with_name(model.stem + LIVE_SUFFIX)


def _read(path: Path) -> list[Comment]:
    """The comments in ``path`` (none when it is missing); a 400 when it cannot be read as a comments file."""
    if not path.is_file():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if data is None:
            return []
        if not isinstance(data, dict) or not isinstance(data.get("comments", []), list):
            raise ValueError("expected a comments list")
        return [Comment.model_validate(entry) for entry in data.get("comments", [])]
    except (OSError, yaml.YAMLError, ValueError, ValidationError) as exc:
        reason = " ".join(str(exc).split())
        raise HTTPException(400, detail=f"{path.name} cannot be read: {reason}") from None


@router.get("/comments", response_model=list[Comment])
def list_comments(request: Request, model: str) -> list[Comment]:
    """Every comment of the model (or of the change package under review), oldest first."""
    return with_workspace(request, model, lambda workspace: _read(comments_file(workspace)), write=False)


@router.post(
    "/comments",
    response_model=Comment,
    responses={
        400: {"description": "the comments file is unreadable"},
        409: {"description": "the comments file is full"},
    },
)
@reviewer_writable
def post_comment(request: Request, model: str, body: CommentIn) -> Comment:
    """Add a comment; the author is the name the browser gives (no logins)."""

    def run(workspace: Workspace) -> Comment:
        path = comments_file(workspace)
        target = body.target
        session = workspace.session
        if workspace.review is not None and isinstance(target, ChangeTarget):
            known = session is not None and session.session_id == target.session_id
            if not (known and any(op.serial == target.serial for op in session.log)):
                raise HTTPException(
                    422, detail=f"no change {target.serial} of {target.session_id} in the package under review"
                )
        comments = _read(path)
        if len(comments) >= MAX_COMMENTS:
            raise HTTPException(409, detail=f"{path.name} holds {MAX_COMMENTS} comments, the most it takes")
        comment = Comment(
            id=uuid.uuid4().hex, target=body.target, author=body.name, at=datetime.now(UTC), text=body.text
        )
        comments.append(comment)
        try:
            write_yaml(path, {"comments": [c.model_dump(mode="json") for c in comments]})
        except OSError as exc:
            raise HTTPException(409, detail=f"{path.name} could not be written: {exc.strerror or exc}") from None
        touched = [body.target.guid] if isinstance(body.target, ItemTarget) else []
        request.app.state.events.emit(model, "comment", touched, ACTOR)
        return comment

    # a comment is no edit of the model: a read-only or review-only model takes it too
    return with_workspace(request, model, run, write=False)
