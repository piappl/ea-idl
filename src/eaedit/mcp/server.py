"""The MCP server: tools over the workspace, explore, diagram, report and package modules. Every reply is text.

Annotations are evaluated (no ``from __future__ import annotations``): the SDK reads them to build tool schemas.
Tools run one at a time (a lock, which a host can share with its own routes), each in a worker thread, so the event
loop keeps answering while one works; IDL is generated without the lock, from a copy taken under it (``unlocked``).
A host can also watch what each call changed (``on_change``) and veto ending a session (``may_end_session``); every
operation records the actor ``mcp:<client>``.
"""

import contextvars
import difflib
import functools
import inspect
import json
import logging
import os
import re
import sys
import threading
from dataclasses import dataclass
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import anyio
import click
from pydantic import ValidationError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, TextContent

from eacore.backends.sql import ConcurrentModificationError, NotAnEaRepositoryError, RepositoryLockedError
from eacore.backends import is_xmi
from eacore.backends.xmi import XmiPatchError
from eacore.catalogue import AmbiguousStereotype
from eacore.integrity import check as integrity_check
from eaedit import resolve
from eaedit.defaults import FIELDS
from eaedit.diagrams import svg as svg_io
from eaedit.errors import AmbiguousNameError, CommitRefusedError, EaeditError, NotFoundError
from eaedit.mcp import diagram_text, explore, package
from eaedit.mcp import idl as idl_gen
from eaedit.mcp import workspace as workspace_module
from eaedit.mcp.report import change_report, change_summary
from eaedit.mcp.words import agent_words
from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config, Workspace
from eaedit.ops import OPERATIONS, load_all
from eaedit.scope import POLICIES
from eaedit.session import LoggedOp, Session
from eaedit.touched import count_items, merge, op_touched

log = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Edits one Enterprise Architect model. Explore first (overview, search, describe, usages, stereotype); things "
    "are named by qualified name (Model::Package::Element, Element.attribute) or GUID. Then open_session with a "
    "focus (the packages you mean to change), call edit once per change (operations lists them), check the result "
    "with preview, and finish with commit (writes the model) or export_changes (writes a change package for review "
    "and leaves the model alone). undo takes back the last edit, discard the whole session."
    " A model can be an EA XMI export: preview names the changes it cannot write, and commit refuses them."
    " Several models can be open at once (open_model, models); tools take model= to pick one, else the default."
)

#: Appended to the description of every tool that takes ``model``.
MODEL_DOC = "`model` names an open model (models lists them); without it, the default model."

#: Field names an operation with ``**fields`` accepts, by the table it edits.
_FIELD_TABLES = {
    "create_element": ("t_object",),
    "update_element": ("t_object",),
    "update_package": ("t_package", "t_object"),
    "update_attribute": ("t_attribute",),
    "connect": ("t_connector",),
    "update_connector": ("t_connector",),
    "update_diagram": ("t_diagram",),
}

_EXPECTED = (
    EaeditError,
    AmbiguousStereotype,
    RepositoryLockedError,
    ConcurrentModificationError,
    NotAnEaRepositoryError,
    XmiPatchError,
    OSError,
)

STALE = f"note: commit will refuse, {workspace_module.STALE}"
#: Lines per page of a paged reply.
PAGE_SIZE = 40
#: Lines per page of generated IDL.
IDL_PAGE_SIZE = 200


class _Reply(Exception):
    """A finished error text (already starting with ``error:``)."""


#: The actor every operation an MCP tool runs records: ``mcp:<client>``, or just this when the client gave no name.
ACTOR = "mcp"
#: The calling client's ``clientInfo.name`` for the duration of a tool call (None: not known).
_CLIENT: contextvars.ContextVar[str | None] = contextvars.ContextVar("eaedit_mcp_client", default=None)


def actor() -> str:
    """The actor of the tool call in progress: ``mcp:<client>``, or ``mcp`` when the client is not known."""
    client = _CLIENT.get()
    return f"{ACTOR}:{client}" if client else ACTOR


def _client_name(context: Any) -> str | None:
    """The client's ``clientInfo.name`` from its initialize request (or request envelope), if it gave one."""
    try:
        params = context.request_context.session.client_params
    except Exception:  # no request behind the call (a direct call_tool), or a session without client params
        return None
    name = getattr(getattr(params, "client_info", None), "name", None)
    return name.strip() or None if isinstance(name, str) else None


ChangeType = Literal["op", "undo", "revert", "session", "commit", "discard"]


@dataclass
class ChangeNote:
    """What one tool call changed in one model's session, for ``build_server(on_change=...)``. ``type``: ``commit``
    or ``discard`` (the session is gone), ``session`` (another session, or none left by any other tool), ``undo``,
    ``revert`` or ``op`` (the same session moved on); ``touched``: GUIDs from the change-log entries that came or
    went; ``actor``: who ran the call (``mcp:<client>``); ``items``: how many items those entries touched (0: the call
    took its last change back, so neither is left; None: not counted, or no item named)."""

    type: ChangeType
    touched: list[str]
    actor: str
    items: int | None = None


#: One model's session as a tool call found it: the session, its version and its log (by serial).
_State = tuple[Session | None, int, dict[int, LoggedOp]]


def _state(session: Session | None) -> _State:
    if session is None:
        return None, 0, {}
    return session, session.version, {op.serial: op for op in session.log}


def change_note(tool: str, before: _State, after: _State, who: str) -> ChangeNote | None:
    """What a call of ``tool`` changed between two states of one model (None: nothing)."""
    (b_session, b_version, b_log), (a_session, a_version, a_log) = before, after
    if a_session is b_session and a_version == b_version:
        return None
    if a_session is None:
        kind: ChangeType = tool if tool in ("commit", "discard") else "session"  # type: ignore[assignment]
        return ChangeNote(kind, [], who)
    if a_session is not b_session:
        return ChangeNote("session", merge(g for op in a_log.values() for g in op_touched(a_session, op)), who)
    kind = tool if tool in ("undo", "revert") else "op"  # type: ignore[assignment]
    came = [op for serial, op in a_log.items() if b_log.get(serial) is not op]
    went = [op for serial, op in b_log.items() if a_log.get(serial) is not op]
    if not came and not went:
        return None  # a refused operation rolled back: the version moved, the log did not
    touched = merge(g for op in [*came, *went] for g in op_touched(a_session, op))
    # an edit that only took an entry away cancelled the last change (renamed, then renamed back): nothing is left
    items = 0 if kind == "op" and not came else count_items(a_session, touched) or None
    return ChangeNote(kind, touched, who, items)


def _line(exc: BaseException) -> str:
    text = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return text + "".join(f" ({note})" for note in getattr(exc, "__notes__", []))


def error_text(exc: BaseException) -> str:
    """What the agent reads for a failed tool call: one ``error:`` line (more for refused commits), no trace."""
    if isinstance(exc, _Reply):
        return str(exc)
    if isinstance(exc, CommitRefusedError):
        issues = [f"  {i.severity} {i.rule}: {i.message}" for i in exc.issues]
        return "\n".join([f"error: {_line(exc)}; fix these, then commit again:", *issues])
    if isinstance(exc, NotFoundError):
        return f"error: {_line(exc)}; search finds names and GUIDs"
    if isinstance(exc, NotAnEaRepositoryError):
        return f"error: {_line(exc)}: not an Enterprise Architect repository"
    if isinstance(exc, _EXPECTED):
        return f"error: {_line(exc)}"
    return f"error: {type(exc).__name__}: {_line(exc)}"


def _text(text: str, is_error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)


class _Server(MCPServer):
    """MCPServer whose own refusals (unknown tool, arguments that fail the schema) read like the tools' errors."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.tool_functions: dict[str, Callable[..., str]] = {}

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        fn = self.tool_functions.get(name)
        if fn is None:
            near = difflib.get_close_matches(name, self.tool_functions, n=3, cutoff=0.5)
            return _text(f"error: unknown tool {name!r}" + (f"; did you mean {', '.join(near)}?" if near else ""), True)
        token = _CLIENT.set(_client_name(context))
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if not isinstance(exc.__cause__, ValidationError):
                raise
            return _text(_argument_error(fn, exc.__cause__), is_error=True)
        finally:
            _CLIENT.reset(token)


def _argument_error(fn: Callable[..., str], exc: ValidationError) -> str:
    """``error: <tool>: <param> is required|must be <type>; parameters: <tool>(<params>)``."""
    params = inspect.signature(fn).parameters
    problems: dict[str, str] = {}
    for err in exc.errors():
        param = str(err["loc"][0]) if err["loc"] else ""
        if param in problems:
            continue
        if err["type"] == "missing":
            problems[param] = f"{param} is required"
        elif param in params:
            problems[param] = f"{param} must be {inspect.formatannotation(params[param].annotation)}"
        else:
            problems[param] = f"{param}: {err['msg']}"
    shown = ", ".join(
        p.name if p.default is inspect.Parameter.empty else f"{p.name}={p.default!r}" for p in params.values()
    )
    return f"error: {fn.__name__}: {'; '.join(problems.values())}; parameters: {fn.__name__}({shown})"


@dataclass
class _Unlocked:
    """A tool's reply that ends off the lock (``unlocked``)."""

    work: Callable[[], Any]
    finish: Callable[[Any], str]


def unlocked(work: Callable[[], Any], finish: Callable[[Any], str]) -> _Unlocked:
    """What a tool returns to finish its reply off the lock: once the body returns (and ``on_change`` has heard what
    it changed), the lock is released for ``work()`` (long work, e.g. generating IDL from an ``idl.Prepared``
    copy: it must not touch a session or a workspace), then retaken for ``finish(result)``, which makes the reply
    text. Neither may change a session: ``on_change`` is not told again. A failure in either is the tool's error."""
    return _Unlocked(work, finish)


def _register(
    server: _Server,
    lock: threading.Lock,
    words: Callable[[str, str | None], str],
    states: Callable[[], dict[str, _State]],
    on_change: Callable[[str, ChangeNote], None] | None,
) -> Callable:
    """Register ``fn`` (returning text) as a tool whose failures come back as ``error:`` text in agent words.
    Replies are model data and stay as the tool wrote them; tools put their warnings in agent words themselves.

    The tool runs ``fn`` in a worker thread (never on the event loop) holding ``lock``; then, still holding it,
    ``on_change`` hears once about every model whose session the call changed (``states``: each model's before and
    after), whether the call succeeded or failed. A body that returns ``unlocked(work, finish)`` has ``work`` run
    without the lock and ``finish`` under it again."""

    def register(fn: Callable[..., str]) -> Callable[..., str]:
        def failed(exc: Exception, kwargs: dict) -> CallToolResult:
            # A _Reply is finished text (it may list model names); eaedit and eacore messages get agent words.
            text = error_text(exc)
            return _text(text if isinstance(exc, _Reply) else words(text, kwargs.get("model")), is_error=True)

        def call(*args, **kwargs) -> CallToolResult:
            pending: _Unlocked | None = None
            with lock:
                before = states() if on_change is not None else {}
                try:
                    reply = fn(*args, **kwargs)
                    if isinstance(reply, _Unlocked):
                        pending, result = reply, None
                    else:
                        result = _text(reply)
                except Exception as exc:
                    result = failed(exc, kwargs)
                if on_change is not None:
                    _notify(fn.__name__, before, states(), on_change)
                if pending is None:
                    assert result is not None
                    return result
            try:
                outcome = pending.work()
            except Exception as exc:
                with lock:
                    return failed(exc, kwargs)
            with lock:
                try:
                    return _text(pending.finish(outcome))
                except Exception as exc:
                    return failed(exc, kwargs)

        @functools.wraps(fn)
        async def tool(*args, **kwargs) -> CallToolResult:
            # the copied context carries the caller's client name (actor) into the worker thread
            context = contextvars.copy_context()
            return await anyio.to_thread.run_sync(context.run, functools.partial(call, *args, **kwargs))

        # The SDK would validate a ``str`` return as structured output; a CallToolResult is passed through.
        tool.__signature__ = inspect.signature(fn).replace(return_annotation=CallToolResult)
        tool.__annotations__ = {**fn.__annotations__, "return": CallToolResult}
        description = inspect.cleandoc(fn.__doc__ or "")
        if "model" in inspect.signature(fn).parameters:
            description += "\n" + MODEL_DOC
        server.add_tool(tool, name=fn.__name__, description=description)
        server.tool_functions[fn.__name__] = fn
        return fn

    return register


def _notify(
    tool: str, before: dict[str, _State], after: dict[str, _State], on_change: Callable[[str, ChangeNote], None]
) -> None:
    """Tell ``on_change`` about each model whose session moved; a failing hook is logged, the reply still stands."""
    empty: _State = (None, 0, {})
    who = actor()
    for name in [*before, *(n for n in after if n not in before)]:
        if name not in after:  # the call closed the model: its browsers learn it is gone
            note = ChangeNote("session", [], who)
        else:
            note = change_note(tool, before.get(name, empty), after.get(name, empty), who)
        if note is None:
            continue
        try:
            on_change(name, note)
        except Exception:
            log.exception("on_change failed for %s after %s", name, tool)


# --- helpers --------------------------------------------------------------------------------------------------


def _signature(name: str, annotated: bool = False) -> str:
    """``name(param, param=default, **fields)`` without the session parameter."""
    parts = []
    for p in list(inspect.signature(OPERATIONS[name]).parameters.values())[1:]:
        # The ops modules postpone annotations, so each is its source text.
        text = f"**{p.name}" if p.kind is inspect.Parameter.VAR_KEYWORD else p.name
        if annotated and p.annotation is not inspect.Parameter.empty:
            text += f": {p.annotation}"
        if p.default is not inspect.Parameter.empty:
            text += f" = {p.default!r}" if annotated else f"={p.default!r}"
        parts.append(text)
    return name + "(" + ", ".join(parts) + ")"


def _fields(name: str) -> str | None:
    tables = _FIELD_TABLES.get(name)
    if not tables:
        return None
    return "fields: " + ", ".join(sorted({f for t in tables for f in FIELDS.get(t, {})}))


def _unknown_op(name: str) -> _Reply:
    near = difflib.get_close_matches(name, OPERATIONS, n=3, cutoff=0.5)
    hint = f"did you mean {', '.join(near)}?" if near else "operations lists them"
    return _Reply(f"error: unknown operation {name!r}; {hint}")


def _issue_line(rs, issue, words: Callable[[str], str]) -> str:
    where = ""
    if issue.ref is not None:
        try:
            where = f" [{resolve.qualified_name(rs, issue.ref)}]"
        except Exception:  # some rows (diagram objects, links) have no qualified name
            where = ""
    return f"{issue.severity} {issue.rule}: {words(issue.message)}{where}"


def _listed(value: list[str] | str | None) -> list[str]:
    """A tool argument that takes one string or a list of them, as a list."""
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _idl_diffs_unlocked(session, configs: list, finish: Callable[[list[str]], str]) -> _Unlocked:
    """The reply ``finish(texts)`` with one ``IDL diff (<name>):`` text per ``(name, config)``, generated off the
    lock from what ``idl.PreparedDiffs`` takes of the session now (call under the lock)."""
    diffs = idl_gen.PreparedDiffs(session, [config for _, config in configs])

    def work() -> list[str]:
        return [f"IDL diff ({name}):\n{diff.text()}" for (name, _), diff in zip(configs, diffs.generate(), strict=True)]

    return unlocked(work, finish)


_NO_IDL_CONFIG = "error: no eaidl config: pass config=PATH or start the server with --idl-config"


def _idl_configs(workspace: Workspace, config: str | None, overrides: dict[str, Any] | str | None) -> list:
    """(file name, eaidl Configuration) per config: ``config`` (relative to the model's folder) or the server's own,
    each with ``overrides`` set over it."""
    if isinstance(overrides, str):
        try:
            overrides = json.loads(overrides) if overrides.strip() else None
        except json.JSONDecodeError as exc:
            raise _Reply(f"error: overrides is not a JSON object ({exc})") from None
    if overrides is not None and not isinstance(overrides, dict):
        raise _Reply("error: overrides must be a JSON object of eaidl options")
    if config:
        path = Path(config)
        paths = [path if path.is_absolute() else Path(workspace.config.model).parent / path]
    else:
        paths = list(workspace.config.idl_configs)
    if not paths:
        raise _Reply(_NO_IDL_CONFIG)
    loaded = []
    for path in paths:
        if not path.is_file():
            raise _Reply(f"error: no eaidl config file {path}")
        try:
            loaded.append((path.name, idl_gen.load(path, overrides)))
        except ValueError as exc:
            raise _Reply(f"error: {path.name}: {exc}") from None
    return loaded


_MORE = re.compile(r"^… (\d+) more \(page=(\d+)\)$")


def _diagram_part(session, guid: str) -> str:
    """A changed diagram's first page; its own ``… N more`` line names the diagram tool, as the preview is paged."""
    lines = diagram_text.diagram_text(session, guid).split("\n")
    more = _MORE.match(lines[-1])
    if more:
        lines[-1] = f"… {more.group(1)} more (diagram(id={guid}, page={more.group(2)}))"
    return "\n".join(lines)


def _paged(text: str, page: int, stale: bool) -> str:
    """One page of a report (lines are model data: never clipped), the stale note after it."""
    paged = explore.page_lines(text.split("\n"), page, PAGE_SIZE, clip=False)
    return paged + "\n\n" + STALE if stale else paged


def focus_lines(preview) -> list[str]:
    """What the preview touches outside the focus: allowed by the policy, or accepted only by advisory/off."""
    allowed = [name for name in preview.outside_focus if name not in preview.refused_outside]
    lines = []
    if allowed:
        lines.append(f"outside the focus, allowed under {preview.judged_by}: " + ", ".join(allowed))
    if preview.refused_outside:
        lines.append(
            f"outside the focus, would be refused under {preview.judged_by}: " + ", ".join(preview.refused_outside)
        )
    return lines


def _preview_parts(workspace: Workspace, diagrams: bool = False) -> list[str]:
    session = workspace.require_session()
    parts = [change_report(session, title="Preview").rstrip("\n")]
    parts += focus_lines(session.preview(render=False))
    if diagrams:
        changed = session.changed_diagrams()
        parts += [_diagram_part(session, guid) for guid in changed] or ["no diagrams changed"]
    return parts


def _preview_text(workspace: Workspace, diagrams: bool = False, page: int = 1) -> str:
    return _paged("\n\n".join(_preview_parts(workspace, diagrams)), page, workspace.stale())


# --- the server -----------------------------------------------------------------------------------------------


def build_server(
    models: Models | Workspace,
    *,
    lock: "threading.Lock | None" = None,
    on_change: Callable[[str, ChangeNote], None] | None = None,
    may_end_session: Callable[[str], str | None] | None = None,
) -> MCPServer:
    """The MCP server over ``models``. A host sharing them passes its own ``lock`` (tools and its routes then run
    one at a time), ``on_change(model, note)`` to hear what each tool call changed, and ``may_end_session(model)``,
    asked before a tool commits, discards, replaces or drops an open session: a reason refuses the call with
    ``error: <reason>`` and nothing changes; None allows it. The defaults: a private lock, no hook, always allowed.

    ``on_change`` and ``may_end_session`` run in a worker thread, holding ``lock``: they must not take ``lock``
    themselves, and must hand anything for the event loop over thread-safely (``loop.call_soon_threadsafe``)."""
    load_all()
    server = _Server("eaedit", instructions=INSTRUCTIONS)
    registry = Models.of(models) if isinstance(models, Workspace) else models

    def ws(model: str | None) -> Workspace:
        return registry.get(model)

    def view(model: str | None):
        """The open session's working copy (staged changes visible), else the model file as it is."""
        workspace = ws(model)
        return workspace.session or workspace.snapshot()

    def words(text: str, model: str | None = None) -> str:
        if "t_" not in text and "attr_" not in text:
            return text
        try:
            session = view(model)
        except Exception:  # no such model, or it cannot be read: the message stays as it is
            return text
        return agent_words(text, session.working, session.original)

    def states() -> dict[str, _State]:
        return {name: _state(registry.get(name).session) for name in registry.names()}

    def end_session(model: str | None) -> None:
        """Ask ``may_end_session`` before a tool ends or replaces ``model``'s session; a reason refuses the call."""
        if may_end_session is None:
            return
        ws(model)  # an unknown model is its own error
        reason = may_end_session(model if model is not None else registry.default or "")
        if reason:
            raise _Reply(f"error: {reason}")

    tool = _register(server, lock or threading.Lock(), words, states, on_change)
    #: The newest finished commit's report per model, with its number (``Committed.number``), so commit(page=K)
    #: can page it after the session is gone.
    committed: dict[Path, tuple[int, str]] = {}
    #: The number of each model's newest commit, finished or still generating its report off the lock.
    newest: dict[Path, int] = {}

    # --- models ---

    def saved_count(workspace: Workspace) -> int:
        """Operations in a writable model's working file (0 when there is none)."""
        if workspace.config.read_only or not workspace.working_file.is_file():
            return 0
        return len(workspace.saved_ops())

    @tool
    def open_model(
        path: str,
        name: str | None = None,
        catalogues: list[str] | str | None = None,
        idl_configs: list[str] | str | None = None,
        focus: list[str] | str | None = None,
        policy: str = "connected",
        out: str | None = None,
        read_only: bool = False,
        default: bool = False,
        allow_unverified: bool = False,
    ) -> str:
        """Open another model (.qea, or an EA XMI 2.1 export) beside the ones already open, with its own rules: `catalogues` (MDG XML, YAML or
        .qea stereotype catalogues), `idl_configs` (eaidl configs), default session `focus` and `policy`. `name`
        (default: the file name without extension) is what `model=` takes in other tools. A relative `path` is under
        the default model's folder; relative catalogue and config paths are under the opened model's folder. `out` is
        its output directory (default: eaedit-out-<file name> next to it). `read_only=true` refuses every edit, for a
        model you only consult. `allow_unverified=true` lets an XMI from an exporter eacore has not verified be written. `default=true` makes calls without `model` go to it. Nothing is shared between
        models but the author and timezone. Example: open_model(path="../source/A.qea", name="source", read_only=true)"""
        opened = registry.open(
            path,
            name,
            _listed(catalogues),
            _listed(idl_configs),
            _listed(focus),
            policy,
            out,
            read_only,
            default,
            allow_unverified,
        )
        workspace = registry.get(opened)
        config = workspace.config
        text = f"opened {opened}: {config.model}"
        text += "; read-only" if config.read_only else ""
        text += "; default" if registry.default == opened else ""
        text += f"; catalogues: {', '.join(p.name for p in config.catalogues) or 'none'}"
        if is_xmi(config.model):
            text = "\n".join([text, *idl_gen.format_lines(workspace.session or workspace.snapshot())])
        try:
            count = saved_count(workspace)
        except EaeditError as exc:  # the model is open; its working file needs the agent's attention
            hint = _line(exc).replace("discard()", f'discard(model="{opened}")')
            return f"{text}\nwarning {hint}"
        if count:
            text += (
                f"\na saved session with {count} operations exists: "
                f'open_session(model="{opened}", resume=true) or discard(model="{opened}")'
            )
        return text

    @tool
    def close_model(name: str) -> str:
        """Close an open model. Staged edits are not lost: its working file stays, and opening the model again
        then open_session(resume=true) brings them back. Example: close_model(name="source")"""
        workspace = registry.get(name)
        end_session(name)  # also with no session: an author browser would lose its model
        was_default = registry.default == name
        count = registry.close(name)
        text = f"closed {name}"
        if count:
            text += f"; {count} staged operations kept in {workspace.working_file}: open_model again, then open_session(resume=true)"
        return text + ("; no default model now" if was_default else "")

    @tool
    def models() -> str:
        """The open models, one per line: name (and whether it is the default or read-only), file, catalogues,
        eaidl configs and its session (open with N operations, a saved one, or none). Example: models()"""
        if not registry.names():
            return "no model is open; call open_model"
        lines = []
        for name in registry.names():
            workspace = registry.get(name)
            config = workspace.config
            session = workspace.session
            if session is not None:
                state = f"open, {len(session.log)} operations" + (", stale" if workspace.stale() else "")
            else:
                try:
                    count = saved_count(workspace)
                except EaeditError:
                    count = 0
                state = f"saved, {count} operations" if count else "none"
            head = (
                name + (" (default)" if registry.default == name else "") + (" read-only" if config.read_only else "")
            )
            lines.append(
                f"{head}: {config.model}; catalogues: {', '.join(p.name for p in config.catalogues) or 'none'}; "
                f"idl: {', '.join(p.name for p in config.idl_configs) or 'none'}; session: {state}"
            )
        return "\n".join(lines)

    # --- explore ---

    @tool
    def overview(package: str | None = None, depth: int = 2, page: int = 1, model: str | None = None) -> str:
        """The package tree, `depth` levels deep, with element counts per package and kind. `package` (qualified
        name or GUID) starts the tree there instead of at the model root. Like every explore tool it reads the
        open session's working copy (so staged edits show) or, with no session, the model file as it is now.
        Long replies end with a `… N more (page=K)` line: call again with that page. Example:
        overview(package="Model::Logical", depth=3)"""
        return explore.overview(view(model), package, depth, page)

    @tool
    def search(
        text: str = "",
        kind: str | None = None,
        stereotype: str | None = None,
        package: str | None = None,
        field: str = "name",
        page: int = 1,
        model: str | None = None,
    ) -> str:
        """Find packages, elements, attributes, connectors and diagrams: `text` is a case-insensitive substring, or
        a regular expression written as `/regex/` ("" matches everything). `field` says where to look: "name"
        (default), "notes", "tags" (tag names and values) or "any". `kind` is one of package, element, attribute,
        connector, diagram; `stereotype` keeps only things with that stereotype; `package` keeps only things inside
        that package's subtree. One line per match: kind, qualified name, stereotypes, type, GUID, and for a match
        outside the name what matched (`notes: "…"` or `tag name = value`). Paged (`page`).
        Example: search(text="timestamp", field="notes", kind="element", package="Model::Logical")"""
        return explore.search(view(model), text, kind, stereotype, package, field, page)

    @tool
    def describe(id: str, page: int = 1, model: str | None = None) -> str:
        """One thing in compact detail, by qualified name or GUID (`id`): an element's stereotypes, tags,
        attributes with types, connectors and the diagrams showing it; a package's direct contents; a connector's
        ends; a diagram's objects (as the diagram tool). A name shared by several things lists them with their
        GUIDs: describe the one you mean by GUID. Paged (`page`). Example: describe(id="Model::Logical::Header")"""
        return explore.describe(view(model), id, page)

    @tool
    def usages(id: str, page: int = 1, model: str | None = None) -> str:
        """Where an element (qualified name or GUID) is used: attributes typed by it, connectors to and from it,
        diagrams showing it. Good for finding base classes and existing types before creating new ones. Paged
        (`page`). Example: usages(id="Model::Logical::Header")"""
        return explore.usages(view(model), id, page)

    @tool
    def stereotype(name: str, model: str | None = None) -> str:
        """A stereotype's definition from the loaded catalogues (or the model): what it applies to, its tags with
        types, values and defaults, what it generalizes, connector end rules. `name` may be qualified with its
        profile (`Profile::Name`) when two profiles define it. Example: stereotype(name="Block")"""
        return explore.stereotype_info(view(model), name)

    # --- session ---

    @tool
    def open_session(
        focus: list[str] | str | None = None, policy: str | None = None, resume: bool = False, model: str | None = None
    ) -> str:
        """Start editing. `focus` is the package (or list of packages) the changes belong in, by qualified name or
        GUID; the server's default focus when omitted. `policy` says how changes outside the focus are treated:
        "package" (refused outside the focus), "connected" (also allows connectors and diagram changes reaching
        out of it), "advisory" (allowed, with a warning) or "off". Every edit is saved to a working file at once;
        after a restart, `resume=true` replays it, and when the model changed on disk under an open session,
        `resume=true` replays its edits onto the new model; a resumed session keeps its saved focus and policy unless
        new ones are given. Example: open_session(focus=["Model::Logical"])"""
        workspace = ws(model)
        if workspace.session is not None and resume and workspace.stale():
            end_session(model)  # the rebase replaces the open session
        result = workspace.open_session([focus] if isinstance(focus, str) else focus, policy, resume)
        session = workspace.require_session()
        names = [resolve.qualified_name(session.working, ref) for ref in session.scope.focus]
        return f"{result.message}; focus: {', '.join(names) or '(none)'}; policy: {session.scope.policy}"

    @tool
    def session_status(model: str | None = None) -> str:
        """Whether a session is open, and if so its focus, policy, the operations so far and the warnings they
        raised; also whether the model file changed underneath it. Example: session_status()"""
        workspace = ws(model)
        session = workspace.session
        if session is None:
            formats = idl_gen.format_lines(workspace.snapshot()) if is_xmi(workspace.config.model) else []
            status = "no session open"
            saved = workspace.working_file
            if saved.is_file():
                try:
                    count = len(workspace.saved_ops())
                except EaeditError as exc:
                    count, status = 0, f"no session open; {words(_line(exc), model)}"
                if count:
                    status = f"no session open; a saved one with {count} operations exists: open_session(resume=true) or discard()"
            return "\n".join([status, *formats])
        names = [resolve.qualified_name(session.working, ref) for ref in session.scope.focus]
        lines = [f"session open; focus: {', '.join(names) or '(none)'}; policy: {session.scope.policy}"]
        ops = [op.name for op in session.log]
        lines.append(f"{len(ops)} operations" + (": " + ", ".join(ops) if ops else ""))
        lines += [f"warning {words(str(w), model)}" for w in session.warnings]
        lines += idl_gen.format_lines(session)
        if workspace.stale():
            lines.append(STALE)
        return "\n".join(lines)

    @tool
    def operations(name: str | None = None) -> str:
        """Without `name`, every edit operation on one line with its parameters; with `name`, that operation's
        full signature, the fields it takes (for `**fields`) and its description. Pass the parameters to edit as
        a JSON object. Example: operations(name="add_attribute")"""
        if name is None:
            return "\n".join(_signature(op) for op in sorted(OPERATIONS))
        if name not in OPERATIONS:
            raise _unknown_op(name)
        lines = [_signature(name, annotated=True)]
        fields = _fields(name)
        if fields:
            lines.append(fields)
        doc = inspect.getdoc(OPERATIONS[name])
        if doc:
            lines.append(doc)
        return "\n".join(lines)

    @tool
    def edit(op: str, args: dict[str, Any] | str, model: str | None = None) -> str:
        """Run one edit operation (`op`, see operations) on the open session with `args` as a JSON object of its
        parameters. Things are named by qualified name or GUID. Replies `ok <GUID>` of what it created or changed,
        then any warnings; a failed edit changes nothing and replies `error: ...`. Example:
        edit(op="add_attribute", args={"el": "Model::Logical::Header", "name": "size", "type": "long"})"""
        workspace = ws(model)
        if op not in OPERATIONS:
            raise _unknown_op(op)
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError as exc:
                raise _Reply(f"error: args is not a JSON object ({exc})") from None
        if not isinstance(args, dict):
            raise _Reply("error: args must be a JSON object of the operation's parameters")
        session = workspace.require_session()
        try:
            result = workspace.run(op, args, actor=actor())
        except AmbiguousNameError as exc:
            listing = explore.describe(session, exc.name).splitlines()
            candidates = listing[1:] if listing and listing[0].startswith("ambiguous:") else []
            raise _Reply("\n".join([f"error: {exc.name!r} is ambiguous; name one by GUID:", *candidates])) from None
        except (TypeError, ValueError, KeyError) as exc:
            if isinstance(exc, EaeditError):
                raise
            raise _Reply(f"error: {op}: {words(_line(exc), model)}; parameters: {_signature(op)}") from None
        # a batch returns one result per operation (None for one that returns nothing)
        returned = result.results if result.results is not None else [result.guid]
        shown = " ".join(str(g) for g in returned if g)
        lines = [f"ok {shown}" if shown else "ok"]
        lines += [f"warning {words(str(w), model)}" for w in result.warnings]
        if workspace.stale():
            lines.append(STALE)
        return "\n".join(lines)

    @tool
    def undo(model: str | None = None) -> str:
        """Take back the last edit of the open session. Example: undo()"""
        workspace = ws(model)
        session = workspace.session
        last = session.log[-1].actor if session is not None and session.log else None
        if last and not last.startswith(f"{ACTOR}:") and last != ACTOR:
            raise _Reply(
                f"error: the last change is {last}'s, not an agent's: ask the person to undo it, or revert it in the UI"
            )
        text = f"undid {workspace.undo()}"
        return text + "\n" + STALE if workspace.stale() else text

    @tool
    def discard(model: str | None = None) -> str:
        """Drop the open session and all its edits (also a saved session left by a restart); the model file is not
        touched. Example: discard()"""
        workspace = ws(model)
        had = workspace.session is not None or workspace.working_file.is_file()
        if had:
            end_session(model)
        workspace.discard()
        return "session discarded" if had else "no session to discard"

    @tool
    def preview(diagrams: bool = False, idl: bool = False, page: int = 1, model: str | None = None) -> str | _Unlocked:
        """What the open session would change, per package (added, changed, removed), with warnings and new
        integrity issues. `diagrams=true` adds the text form of each changed diagram (its first page; the
        `… N more` line names the diagram call for the rest); `idl=true` adds the IDL diff (when the server has an
        eaidl config). Paged (`page`). Example: preview(diagrams=true)"""
        workspace = ws(model)
        if not idl:
            return _preview_text(workspace, diagrams, page)
        parts = _preview_parts(workspace, diagrams)
        configs = workspace.config.idl_configs
        if not configs:
            parts.append("IDL diff: no eaidl config (start the server with --idl-config)")
            return _paged("\n\n".join(parts), page, workspace.stale())
        return _idl_diffs_unlocked(
            workspace.require_session(),
            [(path.name, path) for path in configs],
            lambda texts: _paged("\n\n".join(parts + texts), page, workspace.stale()),
        )

    @tool
    def commit(page: int = 1, model: str | None = None) -> str | _Unlocked:
        """Write the open session's edits to the model file and close the session. Refused (with the reasons) when
        it would add integrity errors, leave the focus, or when the file changed since the session opened. Replies
        with the change report, which is also saved in the output directory. The report is paged: `page` above 1
        shows that page of the last commit's report and commits nothing. Example: commit()"""
        workspace = ws(model)
        key = workspace.config.model
        if page > 1:
            number, report = committed.get(key, (0, None))
            if newest.get(key, 0) > number:
                raise _Reply("error: the last commit's report is still being generated; call again in a moment")
            if report is None:
                raise _Reply("error: no commit report yet; commit() first")
            return _paged(report, page, False)
        workspace.require_session()  # no session: that error, not the guard's
        end_session(model)
        started = package.commit_started(workspace)  # committed here; the report's IDL diffs off the lock
        newest[key] = max(newest.get(key, 0), started.number)

        def work() -> tuple[dict[str, str] | None, str | None]:
            # the model is committed: a failure here is the report's alone, said in it, never a failed commit
            try:
                return started.idl_diffs(), None
            except Exception as exc:
                return None, f"(The model was committed; the report's IDL diffs could not be generated: {exc})"

        def finish(outcome: tuple[dict[str, str] | None, str | None]) -> str:
            report = started.finish(*outcome).rstrip("\n")
            if started.number > committed.get(key, (0, ""))[0]:  # an older commit finishing late is not kept
                committed[key] = (started.number, report)
            return _paged(report, 1, False)

        return unlocked(work, finish)

    @tool
    def export_changes(name: str, overwrite: bool = False, model: str | None = None) -> str:
        """Write the open session's edits as a change package (change file, report, changed diagrams, IDL diff,
        check results) to the directory `name` under the output directory, without touching the model; the session
        stays open. `overwrite=true` replaces an existing package of that name. Replies with the directory and one
        line per changed package (preview shows the details). Example: export_changes(name="add-header-size")"""
        workspace = ws(model)
        exporting = package.export_started(workspace, name, overwrite)  # staged here; the IDL diffs off the lock
        summary = change_summary(workspace.require_session())

        def work() -> dict[str, str]:
            try:
                return exporting.idl_diffs()
            except BaseException:
                exporting.close()
                raise

        def finish(diffs: dict[str, str]) -> str:
            return "\n".join([f"wrote {exporting.finish(diffs)}", *summary])

        return unlocked(work, finish)

    @tool
    def apply_changes(path: str, model: str | None = None) -> str:
        """Replay a change package (its directory, or a change file) onto the model in a new session and preview
        it; then commit or discard. A relative `path` is under the output directory, as export_changes names it.
        All or nothing: if one operation fails, no session is left open. Example: apply_changes(path="add-header-size")"""
        workspace = ws(model)
        workspace.require_writable()
        source = Path(path)
        if not source.is_absolute():
            source = workspace.config.out_dir / source
        result = package.apply_changes(workspace, source, actor=actor())
        return f"{result.message}\n\n{_preview_text(workspace)}"

    # --- diagrams ---

    @tool
    def diagram(id: str, page: int = 1, model: str | None = None) -> str:
        """A diagram (qualified name or GUID) as compact text, staged edits included: one line per object (name,
        GUID, kind, rectangle left,top,right,bottom, stacking), per shown connector and per note. Change it with
        edit operations (place, set_bounds, layout, ...). Paged (`page`). Example: diagram(id="Model::Logical::Overview")"""
        return diagram_text.diagram_text(view(model), id, page)

    @tool
    def diagram_svg(id: str, model: str | None = None) -> str:
        """A diagram (qualified name or GUID) as eaedit SVG: the full drawing, several thousand tokens even for a
        medium diagram. Edit it and hand it back with import_svg, or prefer the diagram tool to read.
        Example: diagram_svg(id="Model::Logical::Overview")"""
        return svg_io.export_svg(view(model), id)

    @tool
    def import_svg(svg: str, owner: str | None = None, model: str | None = None) -> str:
        """Stage the differences between an eaedit SVG (`svg`, as diagram_svg returns it, edited) and its
        diagram in the open session. An SVG without a diagram GUID creates a new diagram in `owner` (a package or
        element). A file that breaks the rules is refused before anything is staged. Example:
        import_svg(svg="<svg ...>...</svg>")"""
        workspace = ws(model)
        session = workspace.require_session()
        start = len(session.log)
        results = svg_io.import_svg(session, svg, owner, actor=actor())
        workspace.save()
        lines = [f"ok: {len(session.log) - start} operations"]
        lines += [f"ok {r.guid}" for r in results if r.guid]
        lines += [f"warning {words(str(w), model)}" for r in results for w in r.warnings]
        if workspace.stale():
            lines.append(STALE)
        return "\n".join(lines)

    # --- checks ---

    @tool
    def check(page: int = 1, model: str | None = None) -> str:
        """Integrity check: in a session, the issues its edits would add; without one, the model's errors. Paged
        (`page`). Example: check()"""
        workspace = ws(model)
        session = workspace.session
        if session is not None:
            issues = session.preview(render=False).new_issues
            empty = "no new integrity issues"
        else:
            session = workspace.snapshot()
            issues = [i for i in integrity_check(session.working) if i.severity == "error"]
            empty = "no integrity errors in the model"
        if not issues:
            return empty
        return explore.page_lines(
            [_issue_line(session.working, i, lambda text: words(text, model)) for i in issues], page, PAGE_SIZE
        )

    @tool
    def idl_diff(
        config: str | None = None, overrides: dict[str, Any] | str | None = None, model: str | None = None
    ) -> str | _Unlocked:
        """The IDL the open session's edits would change, as a unified diff per eaidl config; it also names changed
        packages outside the IDL roots, so an empty diff is not mistaken for no effect. `config` is an eaidl config
        file (relative to the model's folder); without it, the configs the server was started with. `overrides` is a
        JSON object of eaidl options set over the config for this call only.
        Example: idl_diff(config="idl.yaml", overrides={"root_packages": ["Messages"]})"""
        workspace = ws(model)
        session = workspace.require_session()
        return _idl_diffs_unlocked(session, _idl_configs(workspace, config, overrides), "\n\n".join)

    @tool
    def idl(
        config: str | None = None,
        overrides: dict[str, Any] | str | None = None,
        page: int = 1,
        model: str | None = None,
    ) -> str | _Unlocked:
        """The IDL eaidl generates, from the open session's working copy (staged edits included) or, with no session,
        from the model. `config` and `overrides` as for idl_diff. Paged (`page`).
        Example: idl(config="idl.yaml", overrides={"template": "idl.jinja2"})"""
        workspace = ws(model)
        in_session = workspace.session is not None
        session = workspace.session or workspace.snapshot()
        formats = idl_gen.format_lines(session)  # the generated IDL says nothing of a lossy export
        configs = _idl_configs(workspace, config, overrides)

        def failed(name: str, exc: Exception) -> _Reply:
            text = f"error: {name}: eaidl failed: {type(exc).__name__}: {idl_gen.error_text(exc)}"
            return _Reply("\n".join([text, *formats]))

        try:
            prepared = idl_gen.Prepared(session)  # generated off the lock, from this copy
        except Exception as exc:  # e.g. an XMI export that cannot be materialised: the first config's failure
            raise failed(configs[0][0], exc) from None

        def work() -> list[str]:
            parts = ["\n".join(formats)] if formats else []
            try:
                for name, loaded in configs:
                    try:
                        text = idl_gen.prepared_text(prepared, loaded)
                    except Exception as exc:  # eaidl raises whatever it likes on a model it cannot generate from
                        raise failed(name, exc) from None
                    parts.append(f"IDL ({name}):\n{text.rstrip(chr(10))}")
            finally:
                prepared.close()
            return parts

        def finish(parts: list[str]) -> str:
            paged = explore.page_lines("\n\n".join(parts).split("\n"), page, IDL_PAGE_SIZE, clip=False)
            return paged + "\n\n" + STALE if in_session and workspace.stale() else paged

        return unlocked(work, finish)

    return server


# --- command line ---------------------------------------------------------------------------------------------

ENV = "EAEDIT_MCP_"
#: Option -> (environment variable suffix, separator for a list, or None for a single value).
_ENV = {
    "model": ("MODEL", None),
    "catalogues": ("CATALOGUES", os.pathsep),
    "idl_configs": ("IDL_CONFIGS", os.pathsep),
    "author": ("AUTHOR", None),
    "timezone": ("TIMEZONE", None),
    "focus": ("FOCUS", ";"),
    "policy": ("POLICY", None),
    "out_dir": ("OUT", None),
    "read_only": ("READ_ONLY", None),
    "allow_unverified": ("ALLOW_UNVERIFIED", None),
}
#: Spellings of a yes/no environment variable.
_TRUE = ("1", "true", "yes")
_FALSE = ("0", "false", "no", "")
#: The options that describe the startup model, by their command-line spelling; refused without MODEL.
_MODEL_OPTIONS = {
    "catalogues": "--catalogue",
    "idl_configs": "--idl-config",
    "focus": "--focus",
    "policy": "--policy",
    "out_dir": "--out",
    "read_only": "--read-only",
    "allow_unverified": "--allow-unverified",
}


@dataclass
class Startup:
    """What the command line asks for: the startup model, if any, and what every model opened later shares."""

    config: Config | None
    author: str | None = None
    timezone: str | None = None


def _env(name: str) -> str:
    return f"(env {ENV}{_ENV[name][0]})"


@click.command(
    "eaedit-mcp",
    help=f"Serve MODEL (an EA .qea file or EA XMI 2.1 export, or {ENV}MODEL) to an agent as an MCP server over stdio. MODEL is optional: "
    "the agent can open models later with open_model. List options repeat on the command line; in the environment "
    f"paths are separated by {os.pathsep!r} and packages by ';'.",
)
@click.argument("model", required=False)
@click.option(
    "-c", "--catalogue", "catalogues", multiple=True, help=f"MDG XML, YAML or .qea catalogue {_env('catalogues')}."
)
@click.option(
    "--idl-config", "idl_configs", multiple=True, help=f"eaidl config, enables IDL diffs {_env('idl_configs')}."
)
@click.option("--author", help=f"Author of new items {_env('author')}.")
@click.option("--timezone", help=f"IANA timezone for timestamps {_env('timezone')}.")
@click.option("--focus", multiple=True, help=f"Default session focus package {_env('focus')}.")
@click.option("--policy", help=f"Default focus policy: {', '.join(POLICIES)} {_env('policy')}.")
@click.option("--out", "out_dir", help=f"Output directory [default: <model dir>/eaedit-out] {_env('out_dir')}.")
@click.option("--read-only", "read_only", is_flag=True, help=f"Refuse every edit of MODEL {_env('read_only')}.")
@click.option(
    "--allow-unverified",
    "allow_unverified",
    is_flag=True,
    help=f"Write an XMI from an exporter eacore has not verified {_env('allow_unverified')}.",
)
def _command(**values: Any) -> dict:
    return values


def parse_config(argv: Sequence[str], env: Mapping[str, str]) -> Startup:
    """The configuration from the command line, falling back to ``EAEDIT_MCP_*`` in ``env`` for options not given."""
    ctx = _command.make_context("eaedit-mcp", list(argv))
    values = dict(ctx.params)
    #: How each given option was spelled, for an error about it.
    given_as = {name: flag for name, flag in _MODEL_OPTIONS.items() if values.get(name) not in (None, (), False)}
    for name, (suffix, separator) in _ENV.items():
        given = values.get(name)
        if given not in (None, (), False) or ENV + suffix not in env:
            continue
        raw = env[ENV + suffix]
        if name in ("read_only", "allow_unverified"):
            flag = raw.strip().lower()
            if flag not in _TRUE + _FALSE:
                choices = ", ".join(v for v in _TRUE + _FALSE if v)
                raise click.BadParameter(f"{ENV}{suffix}={raw!r} is not one of {choices}", ctx)
            values[name] = flag in _TRUE
        else:
            values[name] = [part for part in raw.split(separator) if part] if separator else raw
        if name in _MODEL_OPTIONS and values[name] not in ("", [], False):
            given_as[name] = ENV + suffix
    if not values["model"]:
        if given_as:
            spelled = ", ".join(given_as[name] for name in _MODEL_OPTIONS if name in given_as)
            raise click.UsageError(f"{spelled} need MODEL (or {ENV}MODEL); without one, pass them to open_model", ctx)
        return Startup(None, values["author"], values["timezone"])
    model = Path(values["model"])
    if not model.is_file():
        raise click.BadParameter(f"{model} is not a file", ctx, param_hint="MODEL")
    policy = values["policy"] or "connected"
    if policy not in POLICIES:
        raise click.BadParameter(f"{policy!r} is not one of {', '.join(POLICIES)}", ctx, param_hint="--policy")
    config = Config(
        model,
        catalogues=[Path(p) for p in values["catalogues"]],
        idl_configs=[Path(p) for p in values["idl_configs"]],
        author=values["author"],
        timezone=values["timezone"],
        focus=list(values["focus"]),
        policy=policy,
        out_dir=Path(values["out_dir"]) if values["out_dir"] else None,
        read_only=bool(values["read_only"]),
        allow_unverified=bool(values["allow_unverified"]),
    )
    return Startup(config, values["author"], values["timezone"])


def main(argv: Sequence[str] | None = None) -> None:
    """``eaedit-mcp``: parse the options and serve the models over stdio until the client disconnects."""
    try:
        startup = parse_config(sys.argv[1:] if argv is None else argv, os.environ)
    except click.exceptions.Exit as exc:  # --help
        sys.exit(exc.exit_code)
    except click.ClickException as exc:
        exc.show()
        sys.exit(exc.exit_code)
    models = Models(startup.author, startup.timezone)
    if startup.config is not None:
        models.add(startup.config)
    build_server(models).run("stdio")
