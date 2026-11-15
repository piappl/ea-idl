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
from eaidl.native_diagram_extractor import NativeDiagramExtractor, _parse_kv, parse_link_geometry
from eaidl.native_diagram_svg import ea_text_width, node_fill, render_svg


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


def label_slots(geometry: str | None) -> dict[str, bool]:
    """The label slots (``LMT``, ``LMB``, ...) a diagram link's ``Geometry`` defines, each mapped to whether it is
    hidden."""
    return {name: slot.hidden for name, slot in parse_link_geometry(geometry, None).labels.items()}


#: The diagram-object style flag that, at ``0``, makes the renderer drop attributes of each visibility.
_VISIBILITY_FLAGS = ("AttPub", "AttPri", "AttPro", "AttPkg")


def hides_attributes(pdata: str | None) -> bool:
    """Whether a diagram's ``PDATA`` hides class attribute compartments (``HideAtts=1``), as the renderer reads it."""
    return _parse_kv(pdata).get("HideAtts") == "1"


def filters_attributes(objectstyle: str | None) -> bool:
    """Whether a diagram object's style changes which attributes the renderer shows: it drops a visibility
    (``AttPub=0``, ``AttPri=0``, ...) or adds inherited ones (``AttInh=1``)."""
    style = _parse_kv(objectstyle)
    return style.get("AttInh") == "1" or any(style.get(flag) == "0" for flag in _VISIBILITY_FLAGS)


def visibility_symbol(scope: str | None) -> str:
    """The sign the renderer writes before an attribute of this scope: ``-``, ``#``, ``~``, else ``+``."""
    return {"Private": "-", "Protected": "#", "Package": "~"}.get(scope or "", "+")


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
