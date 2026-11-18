"""The diagram toolbox the canvas offers, and per-diagram view settings.

The toolbox is built here from the catalogues, eaedit's connector kinds and the IDL layer, so the client holds no
modelling rule. View settings are a user preference of the diagram, not model content: they live in
``<model stem>.eaedit-view.yaml`` next to the model and are never written to it.
"""

from __future__ import annotations

import logging
import os
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException, Request

from eacore.catalogue import UNKNOWN_PROFILE, AmbiguousStereotype, CatalogueSet
from eacore.records import Record, Ref
from eaedit.defaults import EA_KINDS, UNSUPPORTED_CONNECTORS, defaults_for, kind_for, unusual_ends
from eaedit.diagrams.svg import diagram_type
from eaedit.diagrams.views import resolve_view
from eaedit.errors import EaeditError
from eaedit.ops.diagrams import diagram_objects, shown_element
from eaedit.ops.common import stereotype_names
from eaedit.resolve import guid_of
from eaedit.ui.app import with_session
from eaedit.ui.edit import ACTOR
from eaedit.ui.read import IDL_ICONS, IDL_KINDS, TYPE_ICONS, kind_stereotype
from eaedit.ui.schemas import DiagramViewSettings, Icon, Tool, Toolbox, ToolSection

LOG = logging.getLogger(__name__)
router = APIRouter(prefix="/api/models/{model}")

#: Where the settings of a model live, next to it.
SIDE_SUFFIX = ".eaedit-view.yaml"
#: Element types a plain (stereotype-less) class diagram offers.
_PLAIN = ("Class", "Interface", "Enumeration")
#: Element types offered on a diagram of a given EA type, or that already shows one of them.
_BY_DIAGRAM = {"Requirement": "Logical"}
#: Spellings of one kind in ``EA_KINDS``: only the first is offered (EA stores a Transition as StateFlow).
_ALIASES = {"Realization", "Transition"}


def _label(name: str) -> str:
    return name.rpartition("::")[2]


#: eaidl's default names for the implied stereotype and the package that implies it (``ConfigurationStereotypes``);
#: eaedit may not import eaidl outside ``mcp/idl.py`` and ``diagrams/render.py``.
_DEFAULT_NAMES = SimpleNamespace(main_class="DataElement", package="DataModel")


#: Parsed eaidl configs by path: ``(mtime_ns, names or None, problem or None)``, so a request re-reads the file only
#: when it changed (a failure is cached the same way, and logged once).
_IDL_CACHE: dict[Path, tuple[int, Any, str | None]] = {}


def _idl_names(path: Path) -> tuple[Any, str | None]:
    try:
        mtime = path.stat().st_mtime_ns
    except OSError as exc:
        problem = f"IDL config {path} could not be read: {exc.strerror or exc}; using default stereotype names"
        _IDL_CACHE.pop(path, None)
        LOG.warning(problem)
        return _DEFAULT_NAMES, problem
    cached = _IDL_CACHE.get(path)
    if cached is not None and cached[0] == mtime:
        return cached[1], cached[2]
    try:
        from eaedit.mcp import idl

        names, problem = idl.load(path).stereotypes, None
    except (ValueError, OSError) as exc:
        names = _DEFAULT_NAMES
        problem = f"IDL config {path} could not be read: {exc}; using default stereotype names"
        LOG.warning(problem)
    _IDL_CACHE[path] = (mtime, names, problem)
    return names, problem


def _idl_stereotypes(workspace) -> tuple[Any, list[str]]:
    """The IDL stereotype names of the first eaidl config, and what went wrong reading it (the defaults then)."""
    for path in workspace.config.idl_configs:
        names, problem = _idl_names(Path(path))
        return names, [problem] if problem else []
    return _DEFAULT_NAMES, []


def _in_data_model(session, package: Ref | None, name: str) -> bool:
    """The package, or one above it, carries stereotype ``name``."""
    rs = session.working
    seen = 0
    while isinstance(package, Ref) and seen < 64:
        record = rs.resolve(package)
        if record is None:
            return False
        try:
            if any(name in (short, _label(fq or "")) for short, fq in stereotype_names(session, record)):
                return True
        except EaeditError:
            pass  # a root package has no object row to carry a stereotype
        package = record.values.get("attr_parent_id")
        seen += 1
    return False


def _element_tool(
    tool_id: str, label: str, icon: Icon, diagram: str, package: str, type: str, stereotypes: list[str]
) -> Tool:
    kind, known = kind_for(type)
    return Tool(
        id=tool_id,
        label=label,
        icon=icon,
        kind="element",
        op="create_and_place",
        args={"diagram": diagram, "package": package, "type": type, "stereotypes": stereotypes, "label": label},
        verified=known and kind.verified,
    )


def _connector_tool(tool_id: str, label: str, type: str, stereotype: str | None = None) -> Tool:
    kind, known = kind_for(type)
    args: dict[str, Any] = {"type": type}
    if stereotype:
        args["stereotype"] = stereotype
    return Tool(
        id=tool_id,
        label=label,
        icon="other",
        kind="connector",
        op="connect",
        args=args,
        verified=known and kind.verified and defaults_for(kind.table, kind.type_value).verified,
        warns=_connector_warns(type),
    )


def _connector_warns(type: str) -> list[str]:
    """What ``connect`` warns about for a ``type`` connector that the tool's ``verified`` does not already say."""
    return [f"unusual-ends: {unusual_ends(type)}"] if kind_for(type)[0].class_ends_unusual else []


def _applies(catalogues: CatalogueSet, fq: str) -> list[str] | None:
    """The metaclasses the stereotype applies to, None when it is unknown or abstract."""
    try:
        resolved = catalogues.resolved(fq)
    except AmbiguousStereotype:
        return None
    if resolved is None or resolved.definition.abstract:
        return None
    return list(resolved.applies_to)


def _is_connector(type: str) -> bool:
    return kind_for(type)[0].table == "t_connector"


def _viewpoint(session, record: Record, diagram: str, package: str) -> tuple[ToolSection | None, set[str]]:
    """The toolbox of the diagram's MDG view, and the stereotypes it holds; None when the diagram has none."""
    catalogues = session.catalogues
    try:
        view = resolve_view(catalogues, diagram_type(record))
    except EaeditError:
        return None, set()
    if view.mdg_name is None:
        return None, set()
    for cat in catalogues.catalogues:
        for d in cat.diagrams:
            if f"{d.profile}::{d.name}" != view.mdg_name or not d.toolbox:
                continue
            box = next((t for c in catalogues.catalogues for t in c.toolboxes if t.name == d.toolbox), None)
            if box is None:
                continue
            tools: list[Tool] = []
            for item in box.items:
                applies = _applies(catalogues, item)
                if applies is None or applies[:1] == ["Package"]:
                    continue  # unknown here, abstract, or a package (a package has its own create command)
                type = applies[0] if applies else "Class"
                ref = kind_stereotype(session, item, item)
                if _is_connector(type):
                    tools.append(_connector_tool(f"connector:{item}", _label(item), type, ref))
                else:
                    icon = TYPE_ICONS.get(type, "other")
                    tools.append(_element_tool(f"element:{item}", _label(item), icon, diagram, package, type, [ref]))
            folded = bool(tools) and all(t.kind == "connector" for t in tools)  # as the connector sections
            return ToolSection(title=d.alias or d.name, items=tools, folded=folded), set(box.items)
    return None, set()


def _idl_section(
    session, workspace, package_ref: Ref | None, diagram: str, package: str
) -> tuple[ToolSection | None, list[str]]:
    if not workspace.config.idl_configs:
        return None, []
    config, warnings = _idl_stereotypes(workspace)
    implied = (
        [kind_stereotype(session, config.main_class, config.main_class)]
        if _in_data_model(session, package_ref, config.package)
        else []
    )
    tools = [
        _element_tool(
            f"idl:{keyword}",
            keyword.capitalize(),
            IDL_ICONS[st],
            diagram,
            package,
            "Class",
            [*implied, kind_stereotype(session, st)],
        )
        for keyword, st in IDL_KINDS
    ]
    return ToolSection(title="IDL", items=tools), warnings


def _connectors(session, skip: set[str]) -> list[ToolSection]:
    plain = [
        _connector_tool(f"connector:{name}", name, name)
        for name, kind in EA_KINDS.items()
        if kind.table == "t_connector" and name not in _ALIASES
    ]
    # folded at first: the → handle draws the common two
    sections = [ToolSection(title="Connectors", items=plain, folded=True)]
    stereotyped = []
    for fq in session.catalogues.fqnames():
        applies = _applies(session.catalogues, fq)
        if fq in skip or not applies or not _is_connector(applies[0]) or applies[0] in UNSUPPORTED_CONNECTORS:
            continue
        if fq.rpartition("::")[0] == UNKNOWN_PROFILE and any(
            other.rpartition("::")[2] == _label(fq) for other in session.catalogues.fqnames() if other != fq
        ):
            continue  # the same stereotype, applied before its profile was known
        stereotyped.append(_connector_tool(f"connector:{fq}", _label(fq), applies[0], kind_stereotype(session, fq, fq)))
    if stereotyped:
        sections.append(ToolSection(title="Stereotyped connectors", items=stereotyped, folded=True))
    return sections


def _by_diagram(session, record: Record) -> list[str]:
    """The ``_BY_DIAGRAM`` types diagram ``record`` offers: by its EA type, or because it already shows one."""
    shown = {
        element.values.get("attr_object_type")
        for element in (shown_element(session, obj) for obj in diagram_objects(session, Ref("t_diagram", record.key)))
        if element is not None
    }
    kind = record.values.get("attr_diagram_type")
    return [type for type, on in _BY_DIAGRAM.items() if kind == on or type in shown]


#: A sequence diagram's message tools: label and ``create_message``'s ``kind``.
_MESSAGE_TOOLS = (("Message", "sync"), ("Async message", "async"), ("Reply", "reply"))


def _message_tool(diagram: str, label: str, kind: str) -> Tool:
    """A connector tool, used as one (pick it, then the source and target lifelines), that runs ``create_message``:
    the canvas adds ``source`` and ``target`` to its args."""
    entry, known = kind_for("Message")
    return Tool(
        id=f"message:{kind}",
        label=label,
        icon="other",
        kind="connector",
        op="create_message",
        args={"diagram": diagram, "kind": kind},
        verified=known and entry.verified and defaults_for(entry.table, entry.type_value).verified,
    )


def _sequence_sections(diagram: str, package: str, note: Tool) -> list[ToolSection]:
    """What a sequence diagram offers: a lifeline, the three kinds of message, and a note (as EA's GUI made them)."""
    lifeline = _element_tool("lifeline", "Lifeline", "other", diagram, package, "Sequence", [])
    return [
        ToolSection(title="Lifelines", items=[lifeline]),
        # open: no handle draws a message, the section is the only way to make one
        ToolSection(title="Messages", items=[_message_tool(diagram, label, kind) for label, kind in _MESSAGE_TOOLS]),
        ToolSection(title="Basic", items=[note]),
    ]


def toolbox(session, workspace, guid: str) -> Toolbox:
    """What the canvas offers on diagram ``guid``."""
    record = session.working.resolve(session.find(guid, kinds=("diagram",)))
    package_ref = record.values.get("attr_package_id")
    owner = session.working.resolve(package_ref) if isinstance(package_ref, Ref) else None
    package = guid_of(owner) if owner is not None else ""
    note = Tool(id="note", label="Note", icon="note", kind="note", op="add_note", args={"diagram": guid}, verified=True)
    if record.values.get("attr_diagram_type") == "Sequence":
        return Toolbox(sections=_sequence_sections(guid, package, note), warnings=[])
    sections: list[ToolSection] = []
    viewpoint, held = _viewpoint(session, record, guid, package)
    if viewpoint is not None:
        sections.append(viewpoint)
    idl, warnings = _idl_section(
        session, workspace, package_ref if isinstance(package_ref, Ref) else None, guid, package
    )
    if idl is not None:
        sections.append(idl)
    basic = [_element_tool(f"plain:{name}", name, TYPE_ICONS[name], guid, package, name, []) for name in _PLAIN]
    basic += [
        _element_tool(f"plain:{name}", name, TYPE_ICONS.get(name, "other"), guid, package, name, [])
        for name in _by_diagram(session, record)
    ]
    basic.append(note)
    sections.append(ToolSection(title="Basic", items=basic))
    sections.extend(_connectors(session, held))
    return Toolbox(sections=sections, warnings=warnings)


@router.get("/diagrams/{guid}/toolbox", response_model=Toolbox)
def get_toolbox(request: Request, model: str, guid: str) -> Toolbox:
    def run(session) -> Toolbox:
        return toolbox(session, request.app.state.models.get(model), guid)

    return with_session(request, model, run)


# --- view settings ---


def side_file(model_path: Path) -> Path:
    return model_path.with_name(model_path.stem + SIDE_SUFFIX)


class Unreadable(Exception):
    """The side file cannot be read: a 400 for its routes, which never overwrite it blind."""


def _read(path: Path) -> dict:
    """The whole side file; a missing one is empty. An unreadable one raises ``Unreadable``."""
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise Unreadable(f"{path.name} cannot be read: {exc}") from None
    if data is None:
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("diagrams", {}), dict):
        raise Unreadable(f"{path.name} is not a view settings file (expected a diagrams mapping)")
    return data


def _read_or_400(path: Path) -> dict:
    try:
        return _read(path)
    except Unreadable as exc:
        raise HTTPException(400, detail=str(exc)) from None


def _umask() -> int:
    """The process umask, read once (setting it is the only way to read it, and it is process-wide: not a thing
    to do per request while other threads create files)."""
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


#: Permissions of a new side file: the usual 0o666 minus the umask the process started with.
_NEW_FILE_MODE = 0o666 & ~_umask()


def _mode(path: Path) -> int:
    """The file's own permissions, else those of a new file (``mkstemp`` makes files private)."""
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return _NEW_FILE_MODE


def write_yaml(path: Path, data: dict) -> None:
    """Write ``data`` to ``path`` as YAML atomically: a temporary file in the same folder, then a rename over the
    target (keeping its permissions)."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        os.chmod(temp, _mode(path))
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            yaml.safe_dump(data, out, sort_keys=False, allow_unicode=True)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _settings(entry: Any) -> DiagramViewSettings:
    entry = entry if isinstance(entry, dict) else {}
    separate = entry.get("separate")
    return DiagramViewSettings(
        separate=[str(k) for k in separate] if isinstance(separate, list) else [],
        notes_on_shapes=entry.get("notes_on_shapes") is True,
    )


def view_settings(request: Request, model: str, session, guid: str) -> DiagramViewSettings:
    """The diagram's settings from the side file (defaults when it has none); called under the app lock. An
    unreadable side file raises ``Unreadable``."""
    key = guid_of(session.working.resolve(session.find(guid, kinds=("diagram",))))  # a 404 for anything else
    path = side_file(request.app.state.models.get(model).config.model)
    return _settings(_read(path).get("diagrams", {}).get(key))


@router.get("/diagrams/{guid}/view", response_model=DiagramViewSettings)
def get_view(request: Request, model: str, guid: str) -> DiagramViewSettings:
    def run(session) -> DiagramViewSettings:
        try:
            return view_settings(request, model, session, guid)
        except Unreadable as exc:
            raise HTTPException(400, detail=str(exc)) from None

    return with_session(request, model, run)


@router.put("/diagrams/{guid}/view", response_model=DiagramViewSettings)
def put_view(request: Request, model: str, guid: str, body: DiagramViewSettings) -> DiagramViewSettings:
    """Replace the diagram's settings in the side file (other diagrams and unknown keys stay), then announce it."""

    def run(session) -> DiagramViewSettings:
        workspace = request.app.state.models.get(model)
        try:
            workspace.require_writable()  # a read-only or review-only model writes nothing, view settings neither
        except EaeditError as exc:
            raise HTTPException(403, detail=str(exc)) from None
        key = guid_of(session.working.resolve(session.find(guid, kinds=("diagram",))))
        path = side_file(workspace.config.model)
        data = _read_or_400(path)
        diagrams = data.setdefault("diagrams", {})
        entry = diagrams.get(key)
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry["separate"] = list(dict.fromkeys(body.separate))
        entry["notes_on_shapes"] = body.notes_on_shapes
        diagrams[key] = entry
        try:
            write_yaml(path, data)
        except OSError as exc:
            raise HTTPException(500, detail=f"{path.name} cannot be written: {exc}") from None
        request.app.state.events.emit(model, "view", [key], ACTOR)
        return _settings(entry)

    return with_session(request, model, run)
