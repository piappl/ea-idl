"""Editing routes: the working session, operations run as actor ``ui``, undo of the browser's own edits, commit,
discard, the change list and the change-event stream.

Every write runs under the app lock in the request thread (``with_workspace``) and publishes its event before
releasing it, so events reach the browsers in the order the edits were made.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Request
from starlette.background import BackgroundTask
from sse_starlette import EventSourceResponse

from eaedit.errors import EaeditError
from eaedit.mcp.workspace import STALE, Workspace
from eaedit.ops import OPERATIONS
from eaedit.resolve import guid_of
from eaedit.scope import POLICIES
from eaedit.ui import changes
from eaedit.ui.schemas import ChangeEntry, CommitOutcome, Event, OpOutcome, OpRequest, SessionInfo, SessionOpen

router = APIRouter(prefix="/api/models/{model}")

#: The actor recorded for every operation the browser runs.
ACTOR = "ui"
#: Seconds between keep-alive comments on an idle event stream, so proxies do not drop it.
PING = 15

T = TypeVar("T")


class EventStream(EventSourceResponse):
    media_type = "text/event-stream"  # as a class attribute, so the OpenAPI schema names the right content type


def with_workspace(request: Request, model: str, fn: Callable[[Workspace], T], write: bool = True) -> T:
    """``fn`` called with ``model``'s workspace under the app lock, taken in this (the request's) thread.

    An unknown model is a 404; a write (``write``) on a read-only model is a 403 with the eaedit message."""
    state = request.app.state
    with state.lock:
        try:
            workspace = state.models.get(model)
        except EaeditError as exc:
            raise HTTPException(404, detail=str(exc)) from None
        if write:
            try:
                workspace.require_writable()
            except EaeditError as exc:
                raise HTTPException(403, detail=str(exc)) from None
        return fn(workspace)


def _info(workspace: Workspace) -> SessionInfo:
    session = workspace.session
    if session is None:
        return SessionInfo(open=False, focus=[], policy=None, pending=0, stale=False, undoable=False)
    focus = []
    for ref in session.scope.focus:
        record = session.original.resolve(ref) or session.working.resolve(ref)
        if record is not None and guid_of(record):
            focus.append(guid_of(record))
    return SessionInfo(
        open=True,
        focus=focus,
        policy=session.scope.policy,
        pending=len(session.log),
        stale=workspace.stale(),
        undoable=bool(session.log) and session.log[-1].actor == ACTOR,
    )


def _session(workspace: Workspace):
    if workspace.session is None:
        raise HTTPException(409, detail="no session")
    return workspace.session


def _emit(request: Request, model: str, type: str, touched: list[str] | None = None) -> None:
    request.app.state.events.emit(model, type, touched, ACTOR)


@router.get("/session", response_model=SessionInfo)
def get_session(request: Request, model: str) -> SessionInfo:
    return with_workspace(request, model, _info, write=False)


@router.post(
    "/session",
    response_model=SessionInfo,
    responses={409: {"description": "a session is already open, or a saved one exists and resume is false"}},
)
def open_session(request: Request, model: str, body: SessionOpen) -> SessionInfo:
    if body.policy is not None and body.policy not in POLICIES:
        raise HTTPException(400, detail=f"unknown policy {body.policy!r}; expected one of {', '.join(POLICIES)}")

    def run(workspace: Workspace) -> SessionInfo:
        conflict = workspace.session is not None or (not body.resume and workspace.working_file.is_file())
        try:
            workspace.open_session(body.focus, body.policy, body.resume)
        except EaeditError as exc:
            raise HTTPException(409 if conflict else 400, detail=str(exc)) from None
        request.app.state.watcher.forget(model)
        _emit(request, model, "session")
        return _info(workspace)

    return with_workspace(request, model, run)


@router.delete("/session", response_model=SessionInfo)
def discard_session(request: Request, model: str, expected_pending: int | None = None) -> SessionInfo:
    """Throw the session away. ``expected_pending``: the change count the caller showed its user; a different
    count (an op arrived meanwhile) is a 409 and nothing is discarded."""

    def run(workspace: Workspace) -> SessionInfo:
        if expected_pending is not None:
            actual = _info(workspace).pending
            if actual != expected_pending:
                raise HTTPException(
                    409, detail=f"the session has {actual} change(s), not {expected_pending}; reload first"
                )
        workspace.discard()
        request.app.state.watcher.forget(model)
        _emit(request, model, "discard")
        return _info(workspace)

    return with_workspace(request, model, run)


@router.post("/session/commit", response_model=CommitOutcome, responses={409: {"description": "no session, or stale"}})
def commit_session(request: Request, model: str) -> CommitOutcome:
    def run(workspace: Workspace) -> CommitOutcome:
        _session(workspace)
        try:
            written = workspace.commit()
        except EaeditError as exc:
            raise HTTPException(409 if str(exc) == STALE else 400, detail=str(exc)) from None
        request.app.state.watcher.forget(model)
        _emit(request, model, "commit")
        return CommitOutcome(changed=len(written))

    return with_workspace(request, model, run)


@router.post("/ops", response_model=OpOutcome, responses={409: {"description": "no session"}})
def run_op(request: Request, model: str, body: OpRequest) -> OpOutcome:
    def run(workspace: Workspace) -> OpOutcome:
        session = _session(workspace)
        fn = OPERATIONS.get(body.op)
        if fn is not None:  # an unknown name is refused by run, with eaedit's message
            try:
                inspect.signature(fn).bind(session, **body.args)
            except TypeError as exc:
                raise HTTPException(400, detail=f"{body.op}: {exc}") from None
        # before the op: what it deletes (and the element showing it) resolves only now
        named = changes.with_neighbours(session, changes.arg_guids(session, body.args))
        try:
            result = workspace.run(body.op, body.args, actor=ACTOR)
        except EaeditError as exc:  # anything else is a bug: a 500, with the op rolled back all the same
            raise HTTPException(400, detail=str(exc)) from None
        logged = session.log[-1]
        touched = changes.merge([*changes.with_neighbours(session, [result.guid, *logged.created]), *named])
        _emit(request, model, "op", touched)
        return OpOutcome(
            index=len(session.log) - 1,
            guid=result.guid,
            warnings=[str(w) for w in result.warnings],
            touched=touched,
        )

    return with_workspace(request, model, run)


@router.post("/ops/undo", response_model=OpOutcome, responses={409: {"description": "nothing to undo, or not yours"}})
def undo_op(request: Request, model: str) -> OpOutcome:
    def run(workspace: Workspace) -> OpOutcome:
        session = _session(workspace)
        if not session.log:
            raise HTTPException(409, detail="nothing to undo")
        last = session.log[-1]
        if last.actor != ACTOR:
            raise HTTPException(409, detail="the last change is not yours")
        touched = changes.with_neighbours(session, [*last.created, *changes.arg_guids(session, last.args)])
        guid = changes.subject_guid(session, last)  # resolved before the undo takes a created item away
        index = len(session.log) - 1
        workspace.undo()
        _emit(request, model, "undo", touched)
        return OpOutcome(index=index, guid=guid, warnings=[], touched=touched)

    return with_workspace(request, model, run)


@router.get("/changes", response_model=list[ChangeEntry])
def list_changes(request: Request, model: str) -> list[ChangeEntry]:
    def run(workspace: Workspace) -> list[ChangeEntry]:
        session = workspace.session
        if session is None:
            return []
        return [
            ChangeEntry(
                index=index,
                op=op.name,
                summary=changes.summary(session, op),
                actor=op.actor,
                at=op.at,
                touched=changes.merge([*op.created, *changes.arg_guids(session, op.args)]),
            )
            for index, op in enumerate(session.log)
        ]

    return with_workspace(request, model, run, write=False)


@router.get(
    "/events",
    response_class=EventStream,
    responses={200: {"model": Event, "description": "Server-sent events, each `event: change` with an Event as data"}},
)
async def events(request: Request, model: str) -> EventStream:
    if model not in request.app.state.models.names():
        raise HTTPException(404, detail=f"no open model {model!r}")
    # Subscribed before the response starts: once the browser sees the stream open (and reloads what it shows),
    # no later event can be missed. Closed by the stream's end, or after the response if it never started.
    subscription = request.app.state.events.subscribe(model)

    async def stream():
        async for event in subscription:
            yield {"event": "change", "id": str(event.seq), "data": event.model_dump_json()}

    return EventStream(stream(), ping=PING, background=BackgroundTask(subscription.close))
