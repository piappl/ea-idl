"""The UI's FastAPI app: a token gate, the model registry and the static front end.

The token is given once as ``/?token=...``; the app answers with a cookie (``cookie_name``: one per token, so two
servers on one host do not overwrite each other's), which every ``/api`` call must carry; a write (any method but
GET, HEAD and OPTIONS) must also carry the header ``X-Eaedit: 1``. There are two tokens, one per role: the author's
and the read-only reviewer's (the review link). A cookie counts only when its value is its role's token. A reviewer's
write is refused (403) unless its route's endpoint is marked ``reviewer_writable``; a browser holds one role at a
time, the link it opened last. A review-only server (``review_only``: a change package under review) makes every
token a reviewer's. Requests are served one at a time per app (``app.state.lock``): a workspace's session is not
thread-safe. ``app.state.events`` carries change events to every open browser; a task started with the app looks
at each model file every ``app.state.stale_interval`` seconds and tells the browsers when it changed on disk.

Unless ``mcp`` is off or the server is review-only, the MCP server is served at ``/mcp`` over streamable HTTP on the
same registry, lock and events (``eaedit.ui.mcp_http``). There only ``Authorization: Bearer <author token>`` counts:
not the cookie (a browser sends it cross-site) nor ``?token=``; the reviewer's token is refused (403). No
``X-Eaedit`` header is needed there: the bearer header is one a cross-site page cannot send either.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import secrets
import threading
from collections.abc import AsyncIterator, Callable, Iterable
from pathlib import Path
from typing import Literal, TypeVar

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.routing import Match
from starlette.types import ASGIApp, Receive, Scope, Send

from eaedit.errors import EaeditError, NotFoundError
from eaedit.mcp.models import Models
from eaedit.ops.common import stereotype_names
from eaedit.ui.events import STALE_INTERVAL, EventBus, StaleWatcher

STATIC = Path(__file__).parent / "static"
#: The header (value ``1``) every write to ``/api`` must carry, besides the token: a CSRF guard.
WRITE_HEADER = "X-Eaedit"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
T = TypeVar("T")

#: The 403 detail of a write refused to the reviewer.
READ_ONLY = "read-only review link"

AUTHOR = "author"
REVIEWER = "reviewer"
Role = Literal["author", "reviewer"]


class Me(BaseModel):
    role: Role


class ModelInfo(BaseModel):
    name: str
    path: str
    default: bool
    layers: list[str]


def cookie_name(token: str) -> str:
    """The token cookie's name: cookies are per host, not per port, so it is told apart by a hash of the token."""
    return "eaedit_" + hashlib.sha256(token.encode()).hexdigest()[:8]


def _valid(given: str | None, token: str) -> bool:
    return given is not None and secrets.compare_digest(given.encode(), token.encode())


def reviewer_writable(endpoint: Callable[..., T]) -> Callable[..., T]:
    """Mark a write route's endpoint as open to the reviewer (put it under the route decorator)."""
    endpoint.reviewer_writable = True  # type: ignore[attr-defined]
    return endpoint


def _author_writes(request: Request) -> None:
    """Every route's guard: a reviewer's write is refused unless the route is ``reviewer_writable``. As an app
    dependency it runs before the body is validated, so a reviewer learns nothing about what a write route wants (a
    body sent as JSON that does not parse is still a 422: FastAPI decodes it first). It guards API routes only: a
    mounted sub-app or a websocket route would escape it (``tests/ui/test_ui_roles.py`` checks there is none)."""
    if request.method in SAFE_METHODS or request.state.role == AUTHOR:
        return
    route = request.scope.get("route")
    if getattr(getattr(route, "endpoint", None), "reviewer_writable", False):
        return
    raise HTTPException(403, detail=READ_ONLY)


class Refused(HTTPException):
    """A 400 for an op eaedit refused; ``outside`` (package GUIDs a wider focus would need) and, for a revert,
    ``depends_on`` (the index of the change that needs the reverted one) and, for a text with errors, ``errors``
    go with the message."""

    def __init__(
        self,
        detail: str,
        outside: list[str] | None = None,
        depends_on: int | None = None,
        errors: list[dict] | None = None,
    ) -> None:
        super().__init__(400, detail=detail)
        self.errors = errors
        self.outside = outside or []
        self.depends_on = depends_on


def with_session(request: Request, model: str, fn: Callable[..., T]) -> T:
    """``fn`` called with a read-only session over ``model`` (the ``{model}`` path segment), under the app lock.

    The lock is taken and released in the thread that runs ``fn``: a yield dependency would hold it across
    threadpool threads, and with the pool exhausted by waiting requests the holder could never finish.
    An unknown model is a 404 carrying the eaedit message.
    """
    state = request.app.state
    with state.lock:
        try:
            workspace = state.models.get(model)
        except EaeditError as exc:
            raise HTTPException(404, detail=str(exc)) from None
        return fn(workspace.session or workspace.snapshot())


def _layers(workspace) -> list[str]:
    session = workspace.session or workspace.snapshot()
    layers: list[str] = []
    for obj in session.working.records("t_object"):
        if any((fq or "").startswith("NAFv4") for _, fq in stereotype_names(session, obj)):
            layers.append("NAFv4")
            break
    if workspace.config.idl_configs:
        layers.append("IDL")
    return layers


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    watcher = asyncio.create_task(app.state.watcher.run())
    try:
        async with contextlib.AsyncExitStack() as stack:
            if app.state.mcp is not None:
                await stack.enter_async_context(app.state.mcp.lifespan())
            yield
    finally:
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher


def _bearer(request: Request) -> str | None:
    """The token of an ``Authorization: Bearer <token>`` header, if the request has one."""
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    return given.strip() or None if scheme.lower() == "bearer" else None


def create_app(
    models: Models,
    token: str,
    review_token: str | None = None,
    review_only: bool = False,
    mcp: bool = True,
    hosts: Iterable[str | None] = (),
) -> FastAPI:
    """The app for ``models``; ``token`` is the author's, ``review_token`` the reviewer's (random when not given).
    ``review_only``: both tokens are the reviewer's (a review-only session of a change package has no author).
    ``mcp``: serve the MCP server at ``/mcp`` (never in a review-only app); ``hosts``: the names the server is
    reached by besides localhost and 127.0.0.1, which the MCP endpoint's Host check allows."""
    review_token = review_token or secrets.token_urlsafe(16)
    if review_token == token:
        raise ValueError("the review token must differ from the author token")
    if cookie_name(review_token) == cookie_name(token):
        raise ValueError("the review and author tokens give the same cookie name: pick another review token")
    app = FastAPI(
        title="eaedit",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_lifespan,
        dependencies=[Depends(_author_writes)],
    )
    app.state.models = models
    app.state.lock = threading.Lock()
    app.state.events = EventBus()
    app.state.watcher = StaleWatcher(app)
    app.state.stale_interval = STALE_INTERVAL
    app.state.review_token = review_token
    app.state.review_only = review_only
    app.state.mcp = None
    app.state.mcp_mount = None
    cookie = app.state.cookie = cookie_name(token)
    review_cookie = app.state.review_cookie = cookie_name(review_token)
    # each role's cookie and token; a cookie is that role's only when its value is that role's token
    roles: dict[str, tuple[str, str]] = {AUTHOR: (cookie, token), REVIEWER: (review_cookie, review_token)}

    @app.middleware("http")
    async def gate(request: Request, call_next):
        # /mcp never gets here: McpGate (outermost) answers it
        given = request.query_params.get("token")
        via_query = next((role for role, (_, t) in roles.items() if _valid(given, t)), None)
        role = via_query or next(
            (role for role, (name, t) in roles.items() if _valid(request.cookies.get(name), t)), None
        )
        api = request.url.path.startswith("/api")
        if api and role is None:
            return JSONResponse({"detail": "missing or wrong token"}, status_code=401)
        if api and request.method not in SAFE_METHODS and request.headers.get(WRITE_HEADER) != "1":
            # A page on another site cannot send a custom header without a CORS preflight, which is never granted.
            return JSONResponse({"detail": f"missing {WRITE_HEADER} header"}, status_code=403)
        request.state.role = REVIEWER if review_only and role is not None else role
        response = await call_next(request)
        if via_query:
            # the link opened last decides the browser's role: its cookie set, the other role's dropped
            name, t = roles[via_query]
            response.set_cookie(name, t, httponly=True, samesite="strict")
            for other, (name, _) in roles.items():
                if other != via_query:
                    response.delete_cookie(name, httponly=True, samesite="strict")
        return response

    @app.get("/api/me", response_model=Me)
    def me(request: Request) -> Me:
        return Me(role=request.state.role)

    @app.get("/api/models", response_model=list[ModelInfo])
    def list_models(request: Request) -> list[ModelInfo]:
        state = request.app.state
        with state.lock:
            return [
                ModelInfo(
                    name=name,
                    path=str(state.models.get(name).config.model),
                    default=name == state.models.default,
                    layers=_layers(state.models.get(name)),
                )
                for name in state.models.names()
            ]

    @app.exception_handler(Refused)
    async def refused(request: Request, exc: Refused) -> JSONResponse:
        body = {"detail": exc.detail, "outside": exc.outside}
        if exc.depends_on is not None:
            body["depends_on"] = exc.depends_on
        if exc.errors is not None:
            body["errors"] = exc.errors
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(EaeditError)
    async def eaedit_error(request: Request, exc: EaeditError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404 if isinstance(exc, NotFoundError) else 400)

    from eaedit.ui.api import router  # api imports with_session from this module
    from eaedit.ui.catalogue import router as catalogue_router
    from eaedit.ui.comments import router as comments_router
    from eaedit.ui.edit import router as edit_router
    from eaedit.ui.idlview import router as idl_router
    from eaedit.ui.review import router as review_router
    from eaedit.ui.textview import router as text_router
    from eaedit.ui.view import router as view_router

    app.include_router(router)  # before the static mount, which would shadow it
    app.include_router(edit_router)
    app.include_router(catalogue_router)
    app.include_router(view_router)
    app.include_router(text_router)
    app.include_router(review_router)
    app.include_router(idl_router)
    app.include_router(comments_router)
    if mcp and not review_only:
        from eaedit.ui.mcp_http import mount_mcp

        mount_mcp(app, models, hosts)
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    app.add_middleware(McpGate, token=token, review_token=review_token)  # added last: the outermost
    return app


class McpGate:
    """The gate of ``/mcp``, a plain ASGI middleware (a ``BaseHTTPMiddleware`` would sit between the MCP app's
    streams and the server): only ``Authorization: Bearer <author token>`` passes (401 without it or with a wrong
    one, 403 with the reviewer's), on to the MCP mount (``app.state.mcp_mount``) directly, so no other middleware
    sees it; 404 where MCP is not served; a websocket is closed unanswered. Every other path goes on to the app."""

    def __init__(self, app: ASGIApp, token: str, review_token: str) -> None:
        self.app, self.token, self.review_token = app, token, review_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or not is_mcp_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        mount = scope["app"].state.mcp_mount
        if mount is None:
            await JSONResponse({"detail": "MCP is not served here"}, status_code=404)(scope, receive, send)
            return
        # only the bearer header: no cookie (sent cross-site), no query token, no reviewer
        given = _bearer(Request(scope))
        if _valid(given, self.review_token):
            await JSONResponse({"detail": READ_ONLY}, status_code=403)(scope, receive, send)
            return
        if not _valid(given, self.token):
            response = JSONResponse(
                {"detail": "missing or wrong bearer token"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
            await response(scope, receive, send)
            return
        match, child = mount.matches(scope)
        if match is not Match.FULL:  # never: the mount takes /mcp and everything under it
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        scope.update(child)
        await mount.handle(scope, receive, send)


def is_mcp_path(path: str) -> bool:
    """Whether ``path`` is the MCP endpoint's (``/mcp`` or under it)."""
    return path == "/mcp" or path.startswith("/mcp/")
