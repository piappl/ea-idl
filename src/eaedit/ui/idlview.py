"""The IDL layer's routes: the IDL of one element or attribute and the IDL diff of the session's changes, from the
workspace's eaidl configs. Generation copies the model, so each result is kept per session version."""

from __future__ import annotations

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


def _text_of(session, path) -> tuple[str, str | None]:
    """(IDL, error) of the whole model for the config at ``path``, as of the session's version."""
    cache = index_for(session).derived.setdefault(_TEXT, {})
    if path not in cache:
        try:
            cache[path] = (idl.idl_text(session, idl.load(path)), None)
        except Exception as exc:  # eaidl raises whatever it likes on a model it cannot generate from
            cache[path] = ("", f"{type(exc).__name__}: {idl.error_text(exc)}")
    return cache[path]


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

    def run(workspace: Workspace) -> IdlItem:
        paths = workspace.config.idl_configs
        if not paths:
            return IdlItem(available=False)
        session = workspace.session or workspace.snapshot()
        name, modules, attribute = _item(session, guid)
        text, error = _text_of(session, paths[0])
        if error or not name:
            return IdlItem(available=True, error=error, config=paths[0].name)
        return IdlItem(available=True, text=idl.element_idl(text, name, modules, attribute) or "", config=paths[0].name)

    return with_workspace(request, model, run, write=False)


@router.get("/review/idl", response_model=IdlReview)
def review_idl(request: Request, model: str) -> IdlReview:
    """The IDL diff of the session's changes per eaidl config (empty with no session open)."""

    def run(workspace: Workspace) -> IdlReview:
        paths = workspace.config.idl_configs
        if not paths:
            return IdlReview(available=False)
        session = workspace.session
        if session is None:
            return IdlReview(available=True, diffs=[])
        cache = index_for(session).derived.setdefault(_DIFF, {})
        diffs = []
        for path in paths:
            if path not in cache:
                try:
                    after, failed = _text_of(session, path)  # shared with the element route
                    result = idl.idl_diff(session, path, None if failed else after)
                    cache[path] = IdlDiffOut(config=path.name, unified=result.diff, error=result.error)
                except Exception as exc:  # idl_diff does not raise; a guard against a 500 all the same
                    cache[path] = IdlDiffOut(config=path.name, error=idl.error_text(exc))
            diffs.append(cache[path])
        return IdlReview(available=True, diffs=diffs)

    return with_workspace(request, model, run, write=False)
