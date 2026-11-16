"""The IDL layer's routes: the IDL of one element or attribute and the IDL diff of the session's changes, from the
workspace's eaidl configs. Each result is kept per session version.

Generating takes a second or two, so it runs outside the app lock: under the lock a route takes what generation needs
(a copy of the model file and the staged changes, see ``idl.Prepared``), generates unlocked, then keeps the result only
if the session is still at that version. Requests for the same result while it is being generated wait for it instead
of generating it again."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Request

from eacore.records import Ref
from eaedit import resolve
from eaedit.mcp import idl
from eaedit.mcp.workspace import Workspace
from eaedit.ui.edit import with_workspace
from eaedit.ui.index import index_for
from eaedit.ui.schemas import IdlDiffOut, IdlItem, IdlReview

router = APIRouter(prefix="/api/models/{model}")

_TEXT = "idl-text"
_DIFF = "idl-diff"

T = TypeVar("T")

#: Generations running now, by (kind, session id, version, config path): the later asker waits on the first's future.
_RUNNING: dict[tuple, Future] = {}
_RUNNING_LOCK = threading.Lock()


class _Job:
    """One generation for a session version: started (and its input prepared) under the app lock by ``claim``, run
    unlocked by ``result``."""

    def __init__(self, key: tuple, future: Future, prepared: idl.Prepared | None) -> None:
        self.key, self.future, self.prepared = key, future, prepared

    @classmethod
    def claim(cls, key: tuple, session) -> _Job:
        """The running job for ``key``, else a new one whose input is taken from ``session`` now (call under the app
        lock: the copy and the changes are of one version)."""
        with _RUNNING_LOCK:
            running = _RUNNING.get(key)
            if running is not None:
                return cls(key, running, None)
            future: Future = Future()
            _RUNNING[key] = future
        try:
            prepared = idl.Prepared(session)
        except BaseException as exc:
            future.set_exception(exc)
            with _RUNNING_LOCK:
                _RUNNING.pop(key, None)
            raise
        return cls(key, future, prepared)

    def result(self, work: Callable[[idl.Prepared], T]) -> T:
        """``work`` run on the prepared input (by the job that claimed it), else the result of the job running it."""
        if self.prepared is None:
            return self.future.result()
        try:
            self.future.set_result(work(self.prepared))
        except BaseException as exc:
            self.future.set_exception(exc)
        finally:
            self.prepared.close()
            with _RUNNING_LOCK:
                _RUNNING.pop(self.key, None)
        return self.future.result()


def _text(prepared: idl.Prepared, path: Path) -> tuple[str, str | None]:
    """(IDL, error) of the prepared working state for the config at ``path``."""
    try:
        return idl.prepared_text(prepared, idl.load(path)), None
    except Exception as exc:  # eaidl raises whatever it likes on a model it cannot generate from
        return "", f"{type(exc).__name__}: {idl.error_text(exc)}"


def _keep(request: Request, model: str, session, version: int, store: Callable[[dict], None]) -> None:
    """Keep a result in ``session``'s per-version cache, unless the session moved on while it was generated."""

    def run(_workspace: Workspace) -> None:
        if session.version == version:
            store(index_for(session).derived)

    with_workspace(request, model, run, write=False)


def _item(session, guid: str) -> tuple[str, list[str], str | None]:
    """(element name, its module chain, attribute name) of the element or attribute ``guid``; an empty name for an
    item the IDL has no part for (a package, diagram or connector). A 404 for a GUID nothing has."""
    rs = session.working
    refs = rs.by_guid(guid)
    if not refs:
        raise HTTPException(404, detail=f"no item {guid}")
    ref = next((r for r in refs if r.table == "t_attribute"), None) or next(
        (r for r in refs if r.table == "t_object" and resolve.twin_package(rs.resolve(r)) is None), None
    )
    if ref is None:
        return "", [], None
    attribute = None
    if ref.table == "t_attribute":
        record = rs.resolve(ref)
        attribute = record.values.get("attr_name")
        owner = record.values.get("attr_object_id")
        if not isinstance(owner, Ref) or rs.resolve(owner) is None:
            return "", [], None
        ref = owner
    *modules, name = resolve.qualified_name(rs, ref).split("::")
    return name, modules, attribute


@router.get("/items/{guid}/idl", response_model=IdlItem, responses={404: {"description": "no such item"}})
def item_idl(request: Request, model: str, guid: str) -> IdlItem:
    """The IDL of element (or attribute) ``guid`` as the session has it (the model file with no session open),
    from the first eaidl config only (``config`` names it). ``text`` is empty for an item with no IDL of its own."""

    def answer(path: Path, text: str, error: str | None, name: str, modules: list[str], attribute) -> IdlItem:
        if error or not name:
            return IdlItem(available=True, error=error, config=path.name)
        return IdlItem(available=True, text=idl.element_idl(text, name, modules, attribute) or "", config=path.name)

    def start(workspace: Workspace):
        paths = workspace.config.idl_configs
        if not paths:
            return IdlItem(available=False)
        session = workspace.session or workspace.snapshot()
        found = _item(session, guid)
        cached = index_for(session).derived.get(_TEXT, {}).get(paths[0])
        if cached is not None:
            return answer(paths[0], *cached, *found)
        job = _Job.claim((_TEXT, id(session), session.version, paths[0]), session)
        return session, session.version, paths[0], found, job

    started = with_workspace(request, model, start, write=False)
    if isinstance(started, IdlItem):
        return started
    session, version, path, found, job = started
    text, error = job.result(lambda prepared: _text(prepared, path))
    _keep(
        request, model, session, version, lambda derived: derived.setdefault(_TEXT, {}).__setitem__(path, (text, error))
    )
    return answer(path, text, error, *found)


@router.get("/review/idl", response_model=IdlReview)
def review_idl(request: Request, model: str) -> IdlReview:
    """The IDL diff of the session's changes per eaidl config (empty with no session open)."""

    def start(workspace: Workspace):
        paths = workspace.config.idl_configs
        if not paths:
            return IdlReview(available=False)
        session = workspace.session
        if session is None:
            return IdlReview(available=True, diffs=[])
        derived = index_for(session).derived
        diffs, texts = derived.get(_DIFF, {}), derived.get(_TEXT, {})
        work = []
        for path in paths:
            if path in diffs:
                work.append((path, diffs[path], None, None))
            else:
                job = _Job.claim((_DIFF, id(session), session.version, path), session)
                work.append((path, None, texts.get(path), job))
        return session, session.version, work

    started = with_workspace(request, model, start, write=False)
    if isinstance(started, IdlReview):
        return started
    session, version, work = started
    out: list[IdlDiffOut] = []
    texts: dict[Path, tuple[str, str | None]] = {}
    for path, done, after_cached, job in work:
        if done is not None:
            out.append(done)
            continue

        def diff(prepared: idl.Prepared, path=path, after_cached=after_cached):
            after = after_cached or _text(prepared, path)  # shared with the element route
            result = idl.prepared_diff(prepared, path, None if after[1] else after[0])
            return IdlDiffOut(config=path.name, unified=result.diff, error=result.error), after

        try:
            result, after = job.result(diff)
        except Exception as exc:  # prepared_diff does not raise; a guard against a 500 all the same
            result, after = IdlDiffOut(config=path.name, error=idl.error_text(exc)), None
        out.append(result)
        if after is not None:
            texts[path] = after

    def store(derived: dict) -> None:
        derived.setdefault(_TEXT, {}).update(texts)
        cache = derived.setdefault(_DIFF, {})
        for (path, *_), result in zip(work, out, strict=True):
            cache[path] = result

    _keep(request, model, session, version, store)
    return IdlReview(available=True, diffs=out)
