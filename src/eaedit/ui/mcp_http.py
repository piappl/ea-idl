"""The MCP server over streamable HTTP at ``/mcp`` on the UI's app: one process for the browser and the agent.

The server shares the app's model registry, its lock (tools and routes run one at a time) and its event bus: every
tool call that changes a session is announced to the browsers like a UI edit, with the actor ``mcp:<client>``, and
while an author's browser watches a model, ending its session (commit, discard, replace) is left to that person.
Access is the gate's (``eaedit.ui.app.McpGate``): the author token as ``Authorization: Bearer``, nothing else.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator, Iterable

from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Match, Mount, get_route_path
from starlette.types import Receive, Scope, Send

from eaedit.mcp.models import Models
from eaedit.mcp.server import ChangeNote, build_server
from eaedit.ui import changes

#: Where the MCP endpoint is served.
PATH = "/mcp"
#: The reason an MCP commit, discard or session swap is refused while an author's browser watches the model.
AWAITING_REVIEW = "awaiting review in the UI"
#: Hosts the endpoint is always reachable by, besides the ones the server is told about.
LOCAL_HOSTS = ("localhost", "127.0.0.1")


def _host(host: str) -> str:
    """``host`` as a Host header names it: an IPv6 literal in brackets."""
    host = host.strip()
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def security(hosts: Iterable[str | None]) -> TransportSecuritySettings:
    """DNS-rebinding protection allowing ``hosts`` (the address listened on, the one in the printed URL) and the
    local names, on any port, as Host headers and as http Origins."""
    names: list[str] = []
    for host in [*hosts, *LOCAL_HOSTS]:
        if host and _host(host) not in names:
            names.append(_host(host))
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[form for name in names for form in (name, f"{name}:*")],
        allowed_origins=[form for name in names for form in (f"http://{name}", f"http://{name}:*")],
    )


class McpApp:
    """The ASGI app at ``/mcp``: the SDK's streamable-HTTP handler, with a session manager made afresh each time the
    host app starts (``lifespan``; the SDK's manager runs only once)."""

    def __init__(self, server, settings: TransportSecuritySettings) -> None:
        self.server = server
        self.settings = settings
        self.manager: StreamableHTTPSessionManager | None = None

    @contextlib.asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        # each call makes the server a new session manager (its Starlette app is not used: this app is mounted)
        self.server.streamable_http_app(transport_security=self.settings)
        manager: StreamableHTTPSessionManager = self.server.session_manager
        async with manager.run():
            self.manager = manager
            try:
                yield
            finally:
                self.manager = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            # the gate refuses a websocket already: none may reach the manager either way
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        if self.manager is None:
            await JSONResponse({"detail": "the MCP endpoint is not running"}, status_code=503)(scope, receive, send)
            return
        await self.manager.handle_request(scope, receive, send)


class _Mount(Mount):
    """A mount that also takes its own path without a trailing slash: MCP clients post to ``/mcp`` itself and do
    not follow the redirect to ``/mcp/``."""

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if scope["type"] == "http" and get_route_path(scope) == self.path:
            root_path = scope.get("root_path", "")
            return Match.FULL, {
                "path_params": dict(scope.get("path_params", {})),
                "app_root_path": scope.get("app_root_path", root_path),
                "root_path": root_path,
                "endpoint": self.app,
            }
        return super().matches(scope)


def _exists(session, guid: str) -> bool:
    """Whether ``guid`` names a row of the session's working copy."""
    return any(session.working.resolve(ref) is not None for ref in session.working.by_guid(guid))


def mount_mcp(app: FastAPI, models: Models, hosts: Iterable[str | None] = ()) -> None:
    """Serve the MCP server over ``models`` at ``/mcp`` on ``app`` (made by ``create_app``, whose lock, events and
    lifespan it uses); ``hosts``: the names the server is reached by, for the Host check."""
    state = app.state

    def on_change(model: str, note: ChangeNote) -> None:
        # Runs under the app lock, in the tool's worker thread; ``emit`` hands the event to each loop thread-safely.
        touched = note.touched
        if model in models.names():
            workspace = models.get(model)
            session = workspace.session
            if session is not None:
                if all(_exists(session, guid) for guid in touched):
                    # the items whose views list the touched ones, as the UI's own events name them
                    touched = changes.with_neighbours(session, touched)
                else:
                    # an item the call deleted (or undid the creation of): its neighbours are no longer known
                    # here, so the browsers reload every item
                    touched = []
            if note.type in ("session", "commit", "discard"):
                state.watcher.forget(model)  # the agent's own commit is not news from the disk
        # A model closed by the call is announced all the same: its browsers learn its session ended.
        state.events.emit(model, note.type, touched, note.actor, items=note.items)

    def may_end_session(model: str) -> str | None:
        return AWAITING_REVIEW if state.events.author_subscribers(model) > 0 else None

    logging.getLogger("mcp").setLevel(logging.WARNING)  # the SDK logs each request at INFO
    server = build_server(models, lock=state.lock, on_change=on_change, may_end_session=may_end_session)
    mcp = state.mcp = McpApp(server, security(hosts))
    # the gate (``McpGate``) hands /mcp requests to this mount itself; in the routes too, as the app's one MCP entry
    mount = state.mcp_mount = _Mount(PATH, app=mcp, name="mcp")
    app.router.routes.insert(0, mount)
