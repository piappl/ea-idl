"""Render a session's diagrams as they will look after commit, from a temporary copy of the model file.

An XMI export is rendered from a temporary ``.qea`` built from its records."""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
import tempfile
import warnings
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.resources import as_file, files
from pathlib import Path

from eacore.backends import XmiBackend
from eacore.backends.sql import SqlBackend
from eacore.catalogue import CatalogueSet
from eacore.xmi.materialise import materialise
from eaidl.config import NativeDiagramStyleConfig
from eaidl.native_diagram_extractor import (
    NativeDiagramExtractor,
    _parse_kv,
    link_navigability,
    parse_link_geometry,
    parse_object_style,
)
from eaidl.native_diagram_svg import (  # the renderer's own node types: eaedit reaches eaidl only through here
    NativeDiagramAttribute,
    NativeDiagramNode,
    connector_dash,
    connector_end_markers,
    connector_stereotype_label,  # noqa: F401 - for ui/read.py, which may not import eaidl
    ea_compartment_texts,
    ea_drawn_node,
    ea_text_width,
    fragment_label,  # noqa: F401 - for ui/read.py, which may not import eaidl
    lifeline_fill,
    lifeline_label,  # noqa: F401 - for ui/read.py
    message_label,
    node_fill,
    render_svg,
    SEQUENCE_LIFELINE_KINDS,  # noqa: F401 - for ui/read.py
)
from eaidl.native_diagram_svg import _plain_note_lines


@dataclass
class RenderedDiagram:
    guid: str
    name: str
    svg: str
    png: bytes | None


@dataclass
class Ids:
    """GUIDs behind the integer IDs the renderer writes (``data-object-id``, ``data-connector-id``) in the copy."""

    objects: dict[int, str] = field(default_factory=dict)
    connectors: dict[int, str] = field(default_factory=dict)


def colorref_css(value: int | str | None) -> str | None:
    """An EA COLORREF (``0x00BBGGRR``) as CSS ``#rrggbb``; None for unset (-1) or unreadable values."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return f"#{value & 0xFF:02x}{(value >> 8) & 0xFF:02x}{(value >> 16) & 0xFF:02x}"


def stereotype_colors(catalogues: CatalogueSet) -> dict[str, str]:
    """Fill colour by bare stereotype name, from the catalogues' MDG ``bgcolor``; earlier catalogues win."""
    colors: dict[str, str] = {}
    for catalogue in catalogues.catalogues:
        for definition in catalogue.stereotypes:
            css = colorref_css(definition.style.get("bgcolor"))
            if css is not None:
                colors.setdefault(definition.name, css)
    return colors


def render_style(session) -> NativeDiagramStyleConfig:
    """The style ``render_working`` renders with: EA detail nodes, stereotype fills from the session's catalogues."""
    return NativeDiagramStyleConfig(ea_detail_nodes=True, stereotype_bg_colors=stereotype_colors(session.catalogues))


def object_fill(kind: str, stereotype: str | None, bcol: int, style: NativeDiagramStyleConfig) -> str:
    """The fill the renderer gives a diagram object: a note takes its own ``BCol`` or the note colour; other shapes
    their ``BCol``, else their (primary) stereotype's fill, else the default."""
    if kind == "Note":
        return colorref_css(bcol) or style.note_bg_color
    return node_fill(stereotype, bcol, style)


def lifeline_head_fill(bcol: int, style: NativeDiagramStyleConfig) -> str | None:
    """The fill the renderer gives a lifeline's head: its ``BCol``, else the header colour."""
    return lifeline_fill(bcol, style)


def message_texts(
    name: str | None, pdata2: str | None, styleex: str | None, ea_detail_nodes: bool
) -> tuple[str, str | None]:
    """What the renderer writes at a sequence message, read from its row as the renderer reads it: the text above
    the arrow (``name(args)``; with ``ea_detail_nodes``, the render style's, always the brackets) and the return
    value below it (None for none or ``void``)."""
    params = NativeDiagramExtractor._parse_styleex_params(styleex)
    return message_label(name, params, ea_detail_nodes), NativeDiagramExtractor._parse_pdata2_retval(pdata2)


def note_lines(raw: str | None) -> list[str]:
    """EA note text (HTML-ish) as the plain lines the renderer draws in a note."""
    return _plain_note_lines(raw) if raw else []


def label_slots(geometry: str | None) -> dict[str, bool]:
    """The label slots (``LMT``, ``LMB``, ...) a diagram link's ``Geometry`` defines, each mapped to whether it is
    hidden."""
    return {name: slot.hidden for name, slot in parse_link_geometry(geometry, None).labels.items()}


def hides_attributes(pdata: str | None) -> bool:
    """Whether a diagram's ``PDATA`` hides class attribute compartments (``HideAtts=1``), as the renderer reads it."""
    return _parse_kv(pdata).get("HideAtts") == "1"


def shows_inherited(objectstyle: str | None) -> bool:
    """Whether a diagram object's style adds the attributes its class inherits (``AttInh=1``)."""
    return parse_object_style(objectstyle).show_inherited_attrs


@dataclass
class CompartmentAttribute:
    """An attribute as a class compartment shows it; ``owner`` and ``depth`` name the ancestor it is inherited
    from and how far up that is (None and 0 for the class's own)."""

    guid: str | None
    name: str
    type: str
    lower: str | None
    upper: str | None
    scope: str | None
    stereotype: str | None
    owner: str | None = None
    depth: int = 0


@dataclass
class CompartmentText:
    """One text below a class header, top to bottom, as the renderer writes it: ``kind`` ``stereotype`` (a
    «stereotype» group heading), ``owner`` (``::Owner`` heading of inherited attributes), ``attribute`` (with
    its visibility sign and GUID) or ``note`` (a line of the notes compartment)."""

    kind: str
    text: str
    symbol: str = ""
    attribute: str | None = None


@dataclass
class NodeCompartments:
    texts: list[CompartmentText]
    #: Height the renderer draws the box with: EA grows an undersized class to show all its attributes.
    height: int


def node_compartments(
    *,
    kind: str,
    name: str,
    display_context: str | None,
    parent_name: str | None,
    objectstyle: str | None,
    rect: tuple[int, int, int, int],
    note: str | None,
    attributes: list[CompartmentAttribute],
    hide_attributes: bool,
    style: NativeDiagramStyleConfig,
) -> NodeCompartments:
    """The compartment texts the EA detail renderer writes for a placed element, with the box height it draws.

    ``rect`` is the placement's ``(left, top, right, bottom)`` as ``t_diagramobjects`` stores it;
    ``display_context`` the ``context`` of a header written ``context::name``; ``parent_name`` the general
    class named above the header (a generalization target not on the diagram); ``hide_attributes`` the
    diagram's ``HideAtts``. Only classes (and parts) carry attributes, as the renderer reads them.
    """
    left, top, right, bottom = rect
    carries = kind in ("Class", "Part")
    node = NativeDiagramNode(
        object_id=0,
        name=name,
        object_type=kind,
        parent_name=parent_name,
        display_context=display_context,
        note_text=note or None,
        rect_left=left,
        rect_top=top,
        rect_right=right,
        rect_bottom=bottom,
        style=parse_object_style(objectstyle),
        attributes=[
            NativeDiagramAttribute(
                name=a.name,
                type=a.type,
                lower_bound=a.lower,
                upper_bound=a.upper,
                visibility=a.scope or None,
                stereotype=a.stereotype or None,
                inherited_from=a.owner,
                inheritance_depth=a.depth,
                ea_guid=a.guid,
            )
            for a in (attributes if carries else [])
        ],
    )
    node = ea_drawn_node(node, hide_attributes)
    texts, _ = ea_compartment_texts(node, style)
    return NodeCompartments(
        texts=[
            CompartmentText(
                t.kind, t.text, t.symbol, t.attribute.ea_guid if t.kind == "attribute" and t.attribute else None
            )
            for t in texts
        ],
        height=node.rect_top - node.rect_bottom,
    )


#: The connector end the canvas draws for each of the renderer's markers. The information-flow (and object-flow)
#: and state-flow heads are open arrows like ``arrow-open``: the same chevron, only in another colour (and a state
#: flow's a size smaller), which the canvas does not tell apart; the control-flow head is a filled triangle.
_END_KINDS = {
    "arrow-generalization": "triangle",
    "arrow-control": "filled-arrow",
    "diamond-open-start": "diamond",
    "diamond-open-end": "diamond",
    "diamond-filled-start": "filled-diamond",
    "diamond-filled-end": "filled-diamond",
}


def end_kind(marker: str | None) -> str:
    """The canvas end kind (``none``, ``arrow``, ``filled-arrow``, ``triangle``, ``diamond``, ``filled-diamond``)
    for one of the renderer's marker ids; every other marker is an open arrow."""
    if marker is None:
        return "none"
    return _END_KINDS.get(marker, "arrow")


def connector_ends(
    connector_type: str,
    direction: str | None,
    source_style: str | None,
    dest_style: str | None,
    source_aggregate: int | str | None,
    dest_aggregate: int | str | None,
) -> tuple[str, str]:
    """The (source, target) end kinds the renderer draws for a connector, from its type, ``Direction``, its
    ends' ``SourceStyle``/``DestStyle`` (``Navigable=...``) and aggregation (``SourceIsAggregate``,
    ``DestIsAggregate``: 0 none, 1 shared, 2 composite)."""
    start, end = connector_end_markers(
        connector_type or "Association",
        direction or None,
        link_navigability(source_style),
        link_navigability(dest_style),
        _aggregate(source_aggregate),
        _aggregate(dest_aggregate),
        True,
    )
    return end_kind(start), end_kind(end)


def line_dash(connector_type: str) -> str | None:
    """The SVG dash array the renderer (``render_style``: EA detail nodes) draws a connector of this type with, as
    ``"5,3"``; None for a solid line."""
    return connector_dash(connector_type or "Association", True)


def _aggregate(value: int | str | None) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _png(svg: str) -> bytes | None:
    """A PNG when a rasterizer happens to be installed; eaedit adds no dependency for it."""
    try:
        import cairosvg  # type: ignore[import-not-found]
    except ImportError:
        return None
    return cairosvg.svg2png(bytestring=svg.encode("utf-8"))


def _ids(path: Path) -> tuple[dict[str, int], Ids]:
    # closing(): sqlite3's own context manager only ends the transaction, it leaves the file open.
    with contextlib.closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as conn:
        diagrams = {guid: id for id, guid in conn.execute("SELECT Diagram_ID, ea_guid FROM t_diagram")}
        ids = Ids(
            dict(conn.execute("SELECT Object_ID, ea_guid FROM t_object")),
            dict(conn.execute("SELECT Connector_ID, ea_guid FROM t_connector")),
        )
    return diagrams, ids


def _copy_model(session, tmp: Path) -> Path:
    """A copy of the session's ``.qea`` in ``tmp`` with the staged changes applied."""
    copy = tmp / session.path.name
    shutil.copyfile(session.path, copy)
    # A model EA has open may be in WAL mode: its latest pages are in the -wal file, not yet in the model.
    for suffix in ("-wal", "-shm"):
        side = session.path.with_name(session.path.name + suffix)
        if side.exists():
            shutil.copyfile(side, copy.with_name(copy.name + suffix))
    changes = session.changes()
    if not changes.is_empty():
        backend = SqlBackend.for_file(copy)
        try:
            backend.load()
            backend.apply(changes)
        finally:
            backend.close()
    return copy


def _materialise_working(session, tmp: Path) -> Path:
    """The session's working records (staged changes included) written to a temporary ``.qea`` in ``tmp``.

    An XMI export is not a SQLite file, so it is rendered from a ``.qea`` built from the records, as the
    read commands do. What the export leaves out is dropped as there (the warning is not repeated here).
    """
    copy = tmp / f"{session.path.stem}.qea"
    with as_file(files("eacore") / "data" / "empty.qea") as template, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        materialise(session.working, template, copy)
    return copy


def render_working(session, diagrams: Iterable[str] | None = None, png: bool = False) -> dict[str, RenderedDiagram]:
    """``diagrams`` (GUIDs or qualified names; all of the working copy's when None) rendered with staged changes.

    The staged changes go to a temporary copy of the model file (an XMI export is materialised into a temporary
    ``.qea`` from the working records); the model itself is not touched. Each SVG carries
    the eaedit SVG markup, so a preview can be edited and imported back.
    """
    from eaedit.diagrams.svg import annotate  # svg.py imports this module

    if diagrams is None:
        guids = [r.key for r in session.working.records("t_diagram")]
    else:
        guids = [session.find(d, kinds=("diagram",)).key for d in diagrams]
    style = render_style(session)
    result: dict[str, RenderedDiagram] = {}
    with tempfile.TemporaryDirectory(prefix="eaedit-render-") as tmp:
        if isinstance(session.backend, XmiBackend):
            copy = _materialise_working(session, Path(tmp))
        else:
            copy = _copy_model(session, Path(tmp))
        numbers, ids = _ids(copy)
        extractor = None
        try:
            extractor = NativeDiagramExtractor.from_url(f"sqlite:///{copy.as_posix()}")
            for guid in guids:
                diagram = extractor.extract_by_id(numbers[guid])
                record = session.working.get("t_diagram", guid)
                svg = annotate(session, record, render_svg(diagram, style), ids)
                result[guid] = RenderedDiagram(guid, diagram.name, svg, _png(svg) if png else None)
        finally:
            if extractor is not None:
                extractor.close()
    return result


def text_width(text: str, font_size: float = 10) -> float:
    """Width of ``text`` as the renderer measures it, so layout boxes fit the labels drawn in them."""
    return ea_text_width(text, font_size)
