"""Diagrams from EA's extension (EXT ``diagrams/diagram``) as ``t_diagram``, ``t_diagramobjects`` and
``t_diagramlinks`` records, with the ``SourceMap`` locations of the values an edit can patch (probe 5, D1–D5).

- ``t_diagram``, keyed by its GUID (``xmi:id``), ``rid`` Diagram_ID (``model/@localID``): ``attr_package_id``
  (``model/@package``), ``attr_parentid`` (``model/@parent``, the owning element; 0 when absent, as the .qea
  stores a package's diagram), ``attr_tpos`` (``model/@tpos``), from ``properties`` ``attr_name``,
  ``attr_diagram_type`` (``@type``) and ``attr_notes`` (``@documentation``), from ``project`` ``attr_author``,
  ``attr_version`` and the created and modified dates, ``attr_styleex`` (``style2/@value``),
  ``attr_swimlanes`` (``swimlanes/@value`` without its ``SwimlaneFont=…;``) and the ``style1`` columns (``STYLE1``).
  PDATA is not read: its ``ShowRec``, ``ShowRes`` and ``FormName`` are nowhere in the file. EA's export adds
  ``SwimlaneFont=…;`` to Swimlanes, which the .qea lacks, so it is cut (equal for every diagram EA saved in the
  fixtures: 8 of 8 core, 11 of 11 model, 8 of 8 probe, 8 of 13 probe5); a diagram made through EA's API has Swimlanes NULL in the .qea and the default in the file (a gap).
- ``t_diagramobjects``, an ``elements/element`` with a ``seqno``: ``attr_object_id`` (``@subject``), the rectangle
  from ``@geometry`` (Top and Bottom negated, D2), ``attr_sequence`` (``@seqno``) and ``attr_objectstyle``
  (``@style``). Keyed as ``EA_TABLEMAP`` keys it: by the DUID in ObjectStyle. Its ``rid`` (Instance_ID) is the
  reader's own, numbered in document order: the file does not hold it (D4).
- ``t_diagramlinks``, an ``elements/element`` without one: ``attr_connectorid`` (``@subject``), ``attr_geometry``
  and ``attr_path`` from ``@geometry``, ``attr_style`` and ``attr_hidden`` from ``@style`` (D3, ``forms``).
  A Path not in EA's form (a ``;`` in it) is left out with a warning, and refused.

A ``subject`` naming a record outside the export is read as a ``Ref`` that does not resolve, as stage 2 reads
every reference leaving the export: a diagram showing an element of another package, and the message links
of a package export's sequence diagram, whose message connectors are not in it (D5).
"""

from __future__ import annotations

import re
import warnings
from typing import Any
from xml.etree import ElementTree as ET

from eacore.records import Ref, key_str
from eacore.tablemap import EA_TABLEMAP
from eacore.translate import candidate_key
from eacore.xmi.document import UnsupportedXmiError
from eacore.xmi.forms import FORMS
from eacore.xmi.reader import _Reader, _date, _int

#: ``style1/@value`` in EA's key order: (key, t_diagram column or None, the value EA wrote for a diagram made
#: through its API, probe 5's canvas). Keys without a column are the .qea's PDATA (``HideRelationships`` is
#: ``HideRel``, ``PaperSize`` ``PSize``…) or its StyleEx (``ShowTests``…, which ``style2`` holds).
STYLE1: tuple[tuple[str, str | None, str], ...] = (
    ("ShowPrivate", "attr_attpri", "1"),
    ("ShowProtected", "attr_attpro", "1"),
    ("ShowPublic", "attr_attpub", "1"),
    ("HideRelationships", None, "0"),
    ("Locked", "attr_locked", "0"),
    ("Border", "attr_showborder", "1"),
    ("HighlightForeign", "attr_showforeign", "1"),
    ("PackageContents", "attr_showpackagecontents", "1"),
    ("SequenceNotes", None, "0"),
    ("ScalePrintImage", None, "0"),
    ("PPgs.cx", None, "0"),
    ("PPgs.cy", None, "0"),
    ("DocSize.cx", "attr_cx", "800"),
    ("DocSize.cy", "attr_cy", "1100"),
    ("ShowDetails", "attr_showdetails", "0"),
    ("Orientation", "attr_orientation", "P"),
    ("Zoom", "attr_scale", "100"),
    ("ShowTags", None, "0"),
    ("OpParams", None, "1"),
    ("VisibleAttributeDetail", None, "0"),
    ("ShowOpRetType", None, "1"),
    ("ShowIcons", None, "1"),
    ("CollabNums", None, "0"),
    ("HideProps", None, "0"),
    ("ShowReqs", None, "0"),
    ("ShowCons", None, "0"),
    ("PaperSize", None, "9"),
    ("HideParents", None, "0"),
    ("UseAlias", None, "0"),
    ("HideAtts", None, "0"),
    ("HideOps", None, "0"),
    ("HideStereo", None, "0"),
    ("HideElemStereo", None, "0"),
    ("ShowTests", None, "0"),
    ("ShowMaint", None, "0"),
    ("ConnectorNotation", None, "UML 2.1"),
    ("ExplicitNavigability", None, "0"),
    ("ShowShape", None, "1"),
    ("AllDockable", None, "0"),
    ("AdvancedElementProps", None, "1"),
    ("AdvancedFeatureProps", None, "1"),
    ("AdvancedConnectorProps", None, "1"),
    ("m_bElementClassifier", None, "1"),
    ("SPT", None, "1"),
    ("ShowNotes", None, "0"),
    ("SuppressBrackets", None, "0"),
    ("SuppConnectorLabels", None, "0"),
    ("PrintPageHeadFoot", None, "0"),
    ("ShowAsList", None, "0"),
)
#: ``style1`` columns held as text in the .qea; the others are integers
_TEXT_STYLE1 = frozenset({"attr_orientation"})
#: located t_diagram columns: (element, attribute, form)
_DIAGRAM_FIELDS = {
    "attr_name": ("properties", "name", "text"),
    "attr_notes": ("properties", "documentation", "note"),
    "attr_author": ("project", "author", "text"),
    "attr_version": ("project", "version", "text"),
}
#: located columns of an object and a link: (attribute, form)
_OBJECT_FIELDS = {
    "attr_rectleft": ("geometry", "rect_left"),
    "attr_recttop": ("geometry", "rect_top_negated"),
    "attr_rectright": ("geometry", "rect_right"),
    "attr_rectbottom": ("geometry", "rect_bottom_negated"),
    "attr_objectstyle": ("style", "text"),
}
_LINK_FIELDS = {
    "attr_geometry": ("geometry", "link_geometry"),
    "attr_path": ("geometry", "link_path"),
    "attr_style": ("style", "link_style"),
    "attr_hidden": ("style", "link_hidden"),
}


def parse_style1(text: str | None) -> dict[str, Any]:
    """The t_diagram columns ``style1/@value`` holds, in .qea form; a key that is absent is left out.
    ``ValueError`` for an integer column whose value is not one."""
    items = dict(item.split("=", 1) for item in (text or "").split(";") if "=" in item)
    out: dict[str, Any] = {}
    for key, column, _ in STYLE1:
        if column is not None and key in items:
            out[column] = items[key] if column in _TEXT_STYLE1 else int(items[key])
    return out


def diagram_style1(values: dict[str, Any]) -> str:
    """``style1/@value`` for t_diagram column ``values``: EA's keys in EA's order, a column's key from ``values``
    (EA's value for a new diagram where ``values`` lacks it) and the other keys as EA writes them for a new
    diagram. ``parse_style1`` reads the columns back."""
    parts = []
    for key, column, default in STYLE1:
        value = values.get(column) if column is not None else None
        parts.append(f"{key}={default if value is None else value};")
    return "".join(parts)


_SWIMLANE_FONT = re.compile(r"SwimlaneFont=[^;]*;")


def _swimlanes(value: str | None) -> str | None:
    """``swimlanes/@value`` as the .qea Swimlanes column holds it: EA's export appends ``SwimlaneFont=…;``."""
    return _SWIMLANE_FONT.sub("", value) if value is not None else None


def read_diagrams(reader: _Reader, extension: ET.Element) -> None:
    """Add the records of every EXT ``diagrams/diagram`` and the locations of their editable values."""
    numbers = {"t_diagramobjects": 0, "t_diagramlinks": 0}
    for diagram in reader.children(reader.child(extension, "diagrams"), "diagram"):
        _read_diagram(reader, diagram, numbers)


def _read_diagram(reader: _Reader, diagram: ET.Element, numbers: dict[str, int]) -> None:
    ref = reader.ref("t_diagram", reader.get(diagram, "xmi:id"))
    if ref is None:
        raise UnsupportedXmiError(f"{reader.doc.path}: a diagram without an xmi:id")
    key = ref.key
    model, properties, project = (reader.child(diagram, name) for name in ("model", "properties", "project"))
    if model is None:
        raise UnsupportedXmiError(f"{reader.doc.path}: diagram {key} has no model element")

    def parsed(column: str, raw: str | None, parse) -> Any:
        return reader.lenient("t_diagram", key, column, raw, parse)

    parent = reader.get(model, "parent")
    values: dict[str, Any] = {
        "attr_ea_guid": key,
        "attr_package_id": reader.ref("t_package", reader.get(model, "package")),
        # .qea stores 0 for a diagram no element owns
        "attr_parentid": reader.ref("t_object", parent) if parent else 0,
        "attr_tpos": parsed("attr_tpos", reader.get(model, "tpos"), _int),
        "attr_name": reader.attr(diagram, "properties", "name"),
        "attr_diagram_type": reader.attr(diagram, "properties", "type"),
        "attr_notes": reader.note(properties, "documentation")[0],
        "attr_author": reader.attr(diagram, "project", "author"),
        "attr_version": reader.attr(diagram, "project", "version"),
        "attr_createddate": parsed("attr_createddate", reader.attr(diagram, "project", "created"), _date),
        "attr_modifieddate": parsed("attr_modifieddate", reader.attr(diagram, "project", "modified"), _date),
        # an empty <style2/> is the .qea's NULL StyleEx (D1)
        "attr_styleex": reader.attr(diagram, "style2", "value"),
        "attr_swimlanes": _swimlanes(reader.attr(diagram, "swimlanes", "value")),
    }
    try:
        values.update(parse_style1(reader.attr(diagram, "style1", "value")))
    except ValueError as error:
        warnings.warn(f"{reader.doc.path}: t_diagram {key}: unexpected style1 value ({error}), not read", stacklevel=3)
    rid = reader.strict(reader.get(model, "localID") or None, int, "diagram model/@localID")
    reader.add("t_diagram", key, {c: v for c, v in values.items() if v is not None}, rid=rid)
    for column, (child, name, form) in _DIAGRAM_FIELDS.items():
        reader.locate_in(("t_diagram", key, column), diagram, child, name, form)
    for element in reader.children(reader.child(diagram, "elements"), "element"):
        if reader.get(element, "seqno") is not None:
            _read_object(reader, ref, element, numbers)
        else:
            _read_link(reader, ref, element, numbers)


def _subject(reader: _Reader, element: ET.Element, table: str, diagram: Ref) -> Ref:
    subject = reader.ref(table, reader.get(element, "subject"))
    if subject is None:
        raise UnsupportedXmiError(f"{reader.doc.path}: an element of diagram {diagram.key} has no subject")
    return subject


def _add(reader: _Reader, table: str, values: dict[str, Any], numbers: dict[str, int]) -> Any:
    """Add a record of ``table`` keyed as ``EA_TABLEMAP`` keys it, with the next reader-made row id."""
    key = candidate_key(EA_TABLEMAP.spec(table), values)
    if reader.rs.get(table, key) is not None:
        raise UnsupportedXmiError(f"{reader.doc.path}: {table} {key_str(key)} occurs twice")
    numbers[table] += 1
    reader.add(table, key, {c: v for c, v in values.items() if v is not None}, rid=numbers[table])
    return key


def _locate(reader: _Reader, table: str, key: Any, element: ET.Element, fields: dict[str, tuple[str, str]]) -> None:
    for column, (name, form) in fields.items():
        field = (table, key, column)
        if field not in reader.source.refused:
            reader.locate(field, [reader.at(element, name, form)])


def _read_object(reader: _Reader, diagram: Ref, element: ET.Element, numbers: dict[str, int]) -> None:
    table = "t_diagramobjects"
    geometry = reader.get(element, "geometry")
    values: dict[str, Any] = {
        "attr_diagram_id": diagram,
        "attr_object_id": _subject(reader, element, "t_object", diagram),
        "attr_objectstyle": reader.get(element, "style"),
    }
    what = f"diagram {diagram.key} object {reader.get(element, 'subject')}"
    for column, (_, form) in _OBJECT_FIELDS.items():
        if column != "attr_objectstyle":
            values[column] = reader.strict(geometry, FORMS[form].read, f"{what} geometry")
    values["attr_sequence"] = reader.strict(reader.get(element, "seqno"), int, f"{what} seqno")
    key = _add(reader, table, values, numbers)
    _locate(reader, table, key, element, _OBJECT_FIELDS)


def _read_link(reader: _Reader, diagram: Ref, element: ET.Element, numbers: dict[str, int]) -> None:
    table = "t_diagramlinks"
    geometry, style = reader.get(element, "geometry"), reader.get(element, "style")
    values: dict[str, Any] = {
        "attr_diagramid": diagram,
        "attr_connectorid": _subject(reader, element, "t_connector", diagram),
        "attr_geometry": FORMS["link_geometry"].read(geometry),
        "attr_style": FORMS["link_style"].read(style),
    }
    what = f"diagram {diagram.key} link {reader.get(element, 'subject')}"
    values["attr_hidden"] = reader.strict(style, FORMS["link_hidden"].read, f"{what} style")
    path_error = None
    try:
        values["attr_path"] = FORMS["link_path"].read(geometry)
    except ValueError as error:
        path_error = str(error)
    key = _add(reader, table, values, numbers)
    if path_error is not None:
        warnings.warn(f"{reader.doc.path}: {table} {key_str(key)}: {path_error}, not read", stacklevel=3)
        reader.refuse((table, key, "attr_path"), path_error)
    _locate(reader, table, key, element, _LINK_FIELDS)
