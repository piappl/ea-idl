"""Editing routes: the working session, operations run as actor ``ui``, undo of the browser's own edits, revert of
any change, commit, discard, the change list and the change-event stream.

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

from eacore.embedded import is_guid
from eacore.records import Ref
from eaedit.errors import DependsOnError, EaeditError, ScopeError
from eaedit.mcp.workspace import STALE, Workspace
from eaedit.ops import OPERATIONS, query
from eaedit.resolve import guid_of
from eaedit.scope import POLICIES
from eaedit.touched import ITEM_TABLES
from eaedit.ui import changes
from eaedit.ui.app import Refused
from eaedit.ui.index import index_for
from eaedit.ui.schemas import (
    ChangeEntry,
    CommitOutcome,
    Event,
    OpOutcome,
    OpPreview,
    OpRequest,
    Refusal,
    ResumePreview,
    RevertRequest,
    SessionInfo,
    SessionOpen,
)

router = APIRouter(prefix="/api/models/{model}")

#: The actor recorded for every operation the browser runs.
ACTOR = "ui"
#: Seconds between keep-alive comments on an idle event stream, so proxies do not drop it.
PING = 15
#: eaedit's STALE and saved-session refusals name library calls (they are written for agents); the browser names
#: its own buttons instead.
UI_STALE = "the model changed on disk: replay your changes onto the new file, or discard them"
SAVED_EXISTS = "changes from an earlier session are saved: resume or discard them in the top bar"
#: Added to a refusal for an edit outside the focus of a focused session.
WIDEN_HINT = " — widen the focus in the top bar"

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


def _saved(workspace: Workspace) -> int:
    """Operations in the working file of a session that is not open (after a restart, say); an unreadable file
    counts as one, so the browser offers to resume (which reports the problem) or discard it."""
    if workspace.session is not None or not workspace.working_file.is_file():
        return 0
    try:
        return len(workspace.saved_ops())
    except EaeditError:
        return 1


def _info(workspace: Workspace, notice: str | None = None, rejected: str | None = None) -> SessionInfo:
    session = workspace.session
    if session is None:
        return SessionInfo(
            open=False, focus=[], policy=None, pending=0, stale=False, undoable=False, saved=_saved(workspace)
        )
    return SessionInfo(
        open=True,
        focus=Workspace.focus_guids(session),
        policy=session.scope.policy,
        pending=len(session.log),
        stale=workspace.stale(),
        undoable=bool(session.log) and session.log[-1].actor == ACTOR,
        saved=0,
        session_id=session.session_id,
        follow_ons=session.follow_ons,
        notice=notice,
        rejected=rejected,
    )


def _check_count(workspace: Workspace, expected: int | None) -> None:
    """A 409 when ``expected`` (the change count the caller showed its user) is not the session's count, or the
    saved one's when no session is open: an operation arrived meanwhile."""
    if expected is None:
        return
    info = _info(workspace)
    actual = info.pending if info.open else info.saved
    if actual != expected:
        raise HTTPException(409, detail=f"the session has {actual} change(s), not {expected}; reload first")


def _session(workspace: Workspace):
    if workspace.session is None:
        raise HTTPException(409, detail="no session")
    return workspace.session


def _emit(request: Request, model: str, type: str, touched: list[str] | None = None, items: int | None = None) -> None:
    request.app.state.events.emit(model, type, touched, ACTOR, items=items)


@router.get("/session", response_model=SessionInfo)
def get_session(request: Request, model: str) -> SessionInfo:
    return with_workspace(request, model, _info, write=False)


@router.post(
    "/session",
    response_model=SessionInfo,
    responses={
        409: {
            "description": "a session is already open, or a saved one exists and resume is false; "
            "with refocus: no session, or the session is stale (replay it first)"
        }
    },
)
def open_session(request: Request, model: str, body: SessionOpen) -> SessionInfo:
    """Open the session; ``resume`` replays a saved one, and on an open stale session rebases it onto the file as
    it is now (``GET session/resume-preview`` says first what it would keep). ``refocus`` gives the open session a
    new focus and policy, keeping its changes."""
    if body.policy is not None and body.policy not in POLICIES:
        raise HTTPException(400, detail=f"unknown policy {body.policy!r}; expected one of {', '.join(POLICIES)}")

    def run(workspace: Workspace) -> SessionInfo:
        if body.refocus:
            _session(workspace)
            try:
                result = workspace.refocus(body.focus or [], body.policy)
            except EaeditError as exc:
                if str(exc) == STALE:
                    raise HTTPException(409, detail=UI_STALE) from None
                raise HTTPException(400, detail=str(exc)) from None
        else:
            saved = not body.resume and _saved(workspace) > 0
            conflict = workspace.session is not None or saved
            try:
                result = workspace.open_session(body.focus, body.policy, body.resume)
            except EaeditError as exc:
                detail = SAVED_EXISTS if saved and workspace.session is None else str(exc)
                raise HTTPException(409 if conflict else 400, detail=detail) from None
        request.app.state.watcher.forget(model)
        _emit(request, model, "session")
        if result.resumed == result.total:
            return _info(workspace)
        return _info(workspace, result.message, str(result.rejected) if result.rejected else None)

    return with_workspace(request, model, run)


@router.get("/session/resume-preview", response_model=ResumePreview)
def resume_preview(request: Request, model: str) -> ResumePreview:
    """What resuming the saved session, or replaying the open stale one onto the file as it is now, would keep: the
    working file replayed into a throwaway session. Nothing changes."""

    def run(workspace: Workspace) -> ResumePreview:
        try:
            preview = workspace.resume_preview()
        except EaeditError as exc:
            raise HTTPException(400, detail=str(exc)) from None
        rejected = str(preview.rejected) if preview.rejected else None
        return ResumePreview(kept=preview.kept, total=preview.total, failing=preview.failing, rejected=rejected)

    return with_workspace(request, model, run)


@router.delete("/session", response_model=SessionInfo)
def discard_session(request: Request, model: str, expected_pending: int | None = None) -> SessionInfo:
    """Throw the session away, or the saved one when none is open. ``expected_pending``: the change count the
    caller showed its user; a different count (an op arrived meanwhile) is a 409 and nothing is discarded."""

    def run(workspace: Workspace) -> SessionInfo:
        _check_count(workspace, expected_pending)
        workspace.discard()
        request.app.state.watcher.forget(model)
        _emit(request, model, "discard")
        return _info(workspace)

    return with_workspace(request, model, run)


@router.post(
    "/session/commit",
    response_model=CommitOutcome,
    responses={409: {"description": "no session, stale, or not the expected change count"}},
)
def commit_session(request: Request, model: str, expected_pending: int | None = None) -> CommitOutcome:
    """Write the session to the model. ``expected_pending``: the change count the user confirmed; a different count
    is a 409 and nothing is written."""

    def run(workspace: Workspace) -> CommitOutcome:
        _session(workspace)
        _check_count(workspace, expected_pending)
        try:
            written = workspace.commit()
        except EaeditError as exc:
            if str(exc) == STALE:
                raise HTTPException(409, detail=UI_STALE) from None
            raise HTTPException(400, detail=str(exc)) from None
        request.app.state.watcher.forget(model)
        _emit(request, model, "commit")
        return CommitOutcome(changed=len(written))

    return with_workspace(request, model, run)


#: Operations whose ``type`` argument types an attribute.
_TYPING_OPS = ("add_attribute", "update_attribute")


def _typed(session, op: str, args: dict) -> dict:
    """``args`` with an attribute's plain type name (not a GUID, not a ``::`` path) replaced by the GUID of the
    element eaedit's link rule finds for it (``query.named_type_element``: the owner's package first, else the one
    element of that name), so the attribute gets its classifier; any other ``type`` goes as given."""
    name = args.get("type")
    if op not in _TYPING_OPS or not isinstance(name, str):
        return args
    name = name.strip()
    if not name or is_guid(name) or "::" in name:
        return args
    try:
        if op == "add_attribute":
            owner = session.working.resolve(session.find(args.get("el", ""), kinds=("element",)))
        else:
            attribute = session.working.resolve(session.find(args.get("attr", ""), kinds=("attribute",)))
            owner_ref = attribute.values.get("attr_object_id")
            owner = session.working.resolve(owner_ref) if isinstance(owner_ref, Ref) else None
    except (EaeditError, TypeError):
        return args  # the operation reports what it cannot find
    element = query.named_type_element(session, owner, name, index_for(session))
    if element is None or element.values.get("attr_object_type") == "Package":
        return args
    return {**args, "type": guid_of(element)}


def _checked(session, body: OpRequest) -> dict:
    """The operation's arguments, checked against its signature (a 400 when they do not fit) and typed."""
    fn = OPERATIONS.get(body.op)
    if fn is not None:  # an unknown name is refused by run, with eaedit's message
        try:
            inspect.signature(fn).bind(session, **body.args)
        except TypeError as exc:
            raise HTTPException(400, detail=f"{body.op}: {exc}") from None
    return _typed(session, body.op, body.args)


#: Why the browser may not ``place`` an existing element on a sequence diagram: it would be a lifeline for it, and
#: EA's ground truth covers only a class, dropped as an instance (``create_instance_lifeline``) or as itself
#: (``place_lifeline``), which the drop offers. A new lifeline comes from the Lifeline tool (``create_and_place`` of
#: type ``Sequence``). eaedit's own ``place`` is unchanged (the SVG import and agents use it).
SEQUENCE_PLACE = (
    "only a class can be dropped on a sequence diagram (as an instance or as itself); use the Lifeline tool for a"
    " new lifeline"
)
#: What the browser's ``create_and_place`` may make on a sequence diagram: a note, or a lifeline.
_SEQUENCE_CREATE = frozenset({"Note", "Sequence", "Lifeline"})


def _placements(op: str | None, args: dict):
    """The ``place`` and ``create_and_place`` steps of an operation (a ``batch``'s, at any depth), with their args."""
    if op == "batch":
        for step in args.get("ops") or []:
            if isinstance(step, dict) and isinstance(step.get("args"), dict):
                yield from _placements(step.get("op"), step["args"])
    elif op in ("place", "create_and_place"):
        yield op, args


def _kind(session, name, kinds: tuple[str, ...]):
    """The record ``name`` finds, or None: an op that names nothing refuses it itself, with eaedit's message."""
    if not isinstance(name, str):
        return None
    try:
        return session.working.resolve(session.find(name, kinds=kinds))
    except EaeditError:
        return None


def _refuse_sequence_place(session, op: str, args: dict) -> None:
    """A 400 when the browser would put anything but a note or a new lifeline on a sequence diagram (see
    ``SEQUENCE_PLACE``)."""
    for name, step in _placements(op, args):
        diagram = _kind(session, step.get("diagram"), ("diagram",))
        if diagram is None or diagram.values.get("attr_diagram_type") != "Sequence":
            continue
        if name == "place":
            element = _kind(session, step.get("element"), ("element",))
            allowed = element is not None and element.values.get("attr_object_type") == "Note"
        else:
            allowed = step.get("type") in _SEQUENCE_CREATE
        if not allowed:
            raise Refused(SEQUENCE_PLACE)


def _refused(session, exc: EaeditError) -> Refused:
    """The 400 for a refused op: eaedit's message; for a scope refusal also the hint and the packages to widen to."""
    if isinstance(exc, ScopeError) and session.scope.focus:
        return Refused(str(exc) + WIDEN_HINT, exc.outside)
    return Refused(str(exc))


def _guids(result) -> list[str]:
    """What the operation returned: its GUID, or a ``batch``'s, one per operation (None ones left out)."""
    returned = result.results if result.results is not None else [result.guid]
    return [guid for guid in returned if isinstance(guid, str)]


def _count(session, guids: list[str | None]) -> int | None:
    """How many items ``guids`` name (``Event.items``; a tag's or placement's GUID is none): None for none."""
    return changes.count_items(session, guids) or None


REFUSED = {400: {"model": Refusal, "description": "eaedit refused the op"}}


@router.post("/ops", response_model=OpOutcome, responses={409: {"description": "no session"}, **REFUSED})
def run_op(request: Request, model: str, body: OpRequest) -> OpOutcome:
    def run(workspace: Workspace) -> OpOutcome:
        session = _session(workspace)
        args = _checked(session, body)
        _refuse_sequence_place(session, body.op, args)
        # before the op: what it deletes (and the element showing it) resolves only now
        own = changes.arg_guids(session, args)
        named = changes.with_neighbours(session, own)
        logged_before = len(session.log)
        try:
            result = workspace.run(body.op, args, actor=ACTOR)
        except EaeditError as exc:  # anything else is a bug: a 500, with the op rolled back all the same
            raise _refused(session, exc) from None
        # the op may have joined the last change, or cancelled it (a shape placed and taken off): nothing new logged
        created = session.log[-1].created if len(session.log) > logged_before else []
        touched = changes.merge([*changes.with_neighbours(session, [*_guids(result), *created]), *named])
        # the items it touched itself; 0 when it took the last change back (neither is left)
        items = 0 if len(session.log) < logged_before else _count(session, [*_guids(result), *created, *own])
        _emit(request, model, "op", touched, items)
        return OpOutcome(
            index=len(session.log) - 1,
            guid=result.guid,
            guids=_guids(result),
            warnings=[str(w) for w in result.warnings],
            touched=touched,
        )

    return with_workspace(request, model, run)


@router.post("/ops/preview", response_model=OpPreview, responses={409: {"description": "no session"}, **REFUSED})
def preview_op(request: Request, model: str, body: OpRequest) -> OpPreview:
    """What the operation would do (its warnings: a linked association it would delete, say), from running it and
    undoing it at once. Nothing is logged, saved or announced; a refusal is a 400 as for ``POST ops``."""

    def run(workspace: Workspace) -> OpPreview:
        session = _session(workspace)
        args = _checked(session, body)
        _refuse_sequence_place(session, body.op, args)
        named = changes.with_neighbours(session, changes.arg_guids(session, args))

        def observe(s, result) -> tuple[list[str], list[str]]:
            touched = changes.with_neighbours(s, [*_guids(result), *s.log[-1].created])
            # what it deleted, from its own journal: no walk over the model
            gone = [guid_of(record) for record in s.last_deleted() if record.table in ITEM_TABLES]
            return touched, changes.merge(gone)

        try:
            result, (touched, deletes) = workspace.preview(body.op, args, actor=ACTOR, observe=observe)
        except EaeditError as exc:
            raise _refused(session, exc) from None
        return OpPreview(
            warnings=[str(w) for w in result.warnings], touched=changes.merge([*touched, *named]), deletes=deletes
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
        own = [*last.created, *changes.arg_guids(session, last.args)]
        touched = changes.with_neighbours(session, own)
        items = _count(session, own)  # while a created item still stands
        guid = changes.subject_guid(session, last)  # resolved before the undo takes a created item away
        index = len(session.log) - 1
        workspace.undo()
        _emit(request, model, "undo", touched, items)
        return OpOutcome(index=index, guid=guid, warnings=[], touched=touched)

    return with_workspace(request, model, run)


@router.post(
    "/ops/{index}/revert",
    response_model=SessionInfo,
    responses={
        404: {"description": "no change at that index"},
        409: {"description": "no session, or the change at that index is not the one named"},
        **REFUSED,
    },
)
def revert_op(request: Request, model: str, index: int, body: RevertRequest) -> SessionInfo:
    """Take back change ``index`` (as ``GET changes`` numbers them), whoever made it, as if it had never run. The
    body names the change as listed (its ``serial``): a change list gone stale is a 409, not the revert of another
    change. A later change that depends on it refuses the revert (a 400 naming that change, its index in
    ``depends_on``) and nothing changes."""

    def run(workspace: Workspace) -> SessionInfo:
        session = _session(workspace)
        if body.session_id != session.session_id:
            raise HTTPException(409, detail="the session is another one now; reload first")
        if not 0 <= index < len(session.log):
            raise HTTPException(404, detail=f"no change {index} (the session has {len(session.log)})")
        op = session.log[index]
        if op.serial != body.serial:
            raise HTTPException(409, detail=f"change {index} is now another one ({op.name} #{op.serial}); reload first")
        # before (a created item still stands) and after (a deleted one stands again) the revert
        own = [*op.created, *changes.arg_guids(session, op.args)]
        before = changes.with_neighbours(session, own)
        items = _count(session, own)
        try:
            workspace.revert(index)
        except DependsOnError as exc:
            raise Refused(str(exc), depends_on=exc.depends_on) from None
        except EaeditError as exc:
            raise _refused(session, exc) from None
        after = changes.with_neighbours(session, changes.arg_guids(session, op.args))
        _emit(request, model, "revert", changes.merge([*before, *after]), items)
        return _info(workspace)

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
                serial=op.serial,
                session_id=session.session_id,
                op=op.name,
                summary=changes.summary(session, op),
                actor=op.actor,
                at=op.at,
                touched=changes.op_touched(session, op),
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
    subscription = request.app.state.events.subscribe(model, request.state.role)

    async def stream():
        async for event in subscription:
            yield {"event": "change", "id": str(event.seq), "data": event.model_dump_json()}

    return EventStream(stream(), ping=PING, background=BackgroundTask(subscription.close))
