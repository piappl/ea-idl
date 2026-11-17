"""Test oracle: the whole-table-scan implementation of ``eaedit.ui.read`` as of commit 0bede71, before the index.

Kept unchanged on purpose (only this docstring differs, and ``details`` still calls ``query.get`` without an
index) so the tests can assert the indexed reads give exactly what scanning gave. Do not "improve" it.
"""

from __future__ import annotations

from eacore.records import Key, Record, Ref
from eaedit.errors import InvalidOperationError, NotFoundError
from eaedit.ops import query
from eaedit.ops.common import package_twin, stereotype_names
from eaedit.resolve import guid_of, is_package_twin, qualified_name
from eaedit.diagrams.geometry import from_ea
from eaedit.diagrams.render import (
    colorref_css,
    hides_attributes,
    connector_ends,
    line_dash,
    node_compartments,
    shows_inherited,
    label_slots,
    object_fill,
    render_style,
)
from eacore.embedded import duid, parse_kv
from eaedit.ops.diagrams import diagram_objects, shown_element
from eaedit.ui.read import _compartment_attribute, _compartments  # pure: texts and records to schema values
from eaedit.ui.schemas import (
    AttributeRow,
    ConnectorRef,
    Details,
    DiagramLine,
    DiagramObject,
    DiagramView,
    End,
    TreeNode,
)

#: Summary keys that Details carries as their own members rather than under ``fields``.
_OWN = {"kind", "guid", "name", "qualified_name", "type", "stereotypes", "tags", "notes"}
_KINDS = ("package", "element", "attribute", "connector", "diagram")

#: Object kinds the browser canvas draws the way EA does. A diagram holding any other kind (Part, State,
#: Activity, Lifeline, ...) is not ``editable``: the client shows the server SVG for it instead. Plan 2 widens this.
CANVAS_KINDS = frozenset({"Class", "Interface", "Enumeration", "DataType", "PrimitiveType", "Note"})


_IDL = {"idlStruct": "struct", "idlEnum": "enum", "idlTypedef": "typedef", "idlUnion": "union", "idlMap": "map"}
_BY_TYPE = {
    "Class": "class",
    "Interface": "interface",
    "Enumeration": "enumeration",
    "Note": "note",
    "Part": "part",
    "Activity": "activity",
}


def _icon(session, element: Record) -> str:
    for name, _ in stereotype_names(session, element):
        if name in _IDL:
            return _IDL[name]
    return _BY_TYPE.get(element.values.get("attr_object_type") or "", "other")


def _ref(record: Record) -> Ref:
    return Ref(record.table, record.key)


def _by_name(records: list[Record]) -> list[Record]:
    return sorted(records, key=lambda r: (r.values.get("attr_name") or "", str(r.key)))


def _int(record: Record, column: str) -> int:
    """A numeric column as an int; 0 when unset or not a number."""
    try:
        return int(record.values.get(column))
    except (TypeError, ValueError):
        return 0


def _attr_pos(record: Record) -> int:
    return _int(record, "attr_pos")


def _text(value) -> str | None:
    return None if value is None else str(value)


def _is_ref(value, table: str, key: Key) -> bool:
    return isinstance(value, Ref) and value.table == table and value.key == key


def _nested(session, element: Record) -> list[Record]:
    return [
        o
        for o in session.working.records("t_object")
        if _is_ref(o.values.get("attr_parentid"), "t_object", element.key) and not is_package_twin(o)
    ]


def _attributes(session, element: Record) -> list[Record]:
    rows = [
        a
        for a in session.working.records("t_attribute")
        if _is_ref(a.values.get("attr_object_id"), "t_object", element.key)
    ]
    return sorted(rows, key=lambda a: (_attr_pos(a), str(a.key)))


def _subpackages(session, package: Record | None) -> list[Record]:
    key = package.key if package is not None else None
    found = []
    for p in session.working.records("t_package"):
        parent = p.values.get("attr_parent_id")
        if (parent.key if isinstance(parent, Ref) else None) == key:
            found.append(p)
    return _by_name(found)


def _diagrams(session, package: Record) -> list[Record]:
    return _by_name(
        [
            d
            for d in session.working.records("t_diagram")
            if _is_ref(d.values.get("attr_package_id"), "t_package", package.key)
        ]
    )


def _elements(session, package: Record) -> list[Record]:
    return _by_name(
        [
            o
            for o in session.working.records("t_object")
            if _is_ref(o.values.get("attr_package_id"), "t_package", package.key)
            and not is_package_twin(o)
            and not isinstance(o.values.get("attr_parentid"), Ref)
        ]
    )


def _twin(session, package: Record) -> Record | None:
    """A package's t_object twin; a root package such as the model itself has none."""
    try:
        return package_twin(session, package)
    except NotFoundError:
        return None


def _root_details(session, record: Record) -> Details:
    """Details of a package without a twin: only the package row's own columns exist."""
    values = record.values
    return Details(
        guid=guid_of(record),
        kind="package",
        name=values.get("attr_name"),
        qualified_name=qualified_name(session.working, _ref(record)),
        type="Package",
        stereotypes=[],
        notes=values.get("attr_notes"),
        fields={"version": values.get("attr_version")},
        tags={},
        package=_package_of(session, record),
        icon="package",
    )


def _is_literal(session, attribute: Record) -> bool:
    """An attribute of an Enumeration is a literal: it has no type to link."""
    owner = session.working.resolve(attribute.values.get("attr_object_id"))
    return owner is not None and owner.values.get("attr_object_type") == "Enumeration"


def _node(session, record: Record) -> TreeNode:
    values = record.values
    if record.table == "t_package":
        twin = _twin(session, record)
        return TreeNode(
            guid=guid_of(record),
            kind="package",
            name=values.get("attr_name"),
            type="Package",
            stereotype=twin.values.get("attr_stereotype") if twin else None,
            has_notes=bool(values.get("attr_notes")),
            has_children=bool(
                _subpackages(session, record) or _diagrams(session, record) or _elements(session, record)
            ),
            icon="package",
        )
    if record.table == "t_diagram":
        return TreeNode(
            guid=guid_of(record),
            kind="diagram",
            name=values.get("attr_name"),
            type=values.get("attr_diagram_type"),
            stereotype=values.get("attr_stereotype"),
            has_notes=bool(values.get("attr_notes")),
            has_children=False,
            icon="diagram",
        )
    if record.table == "t_attribute":
        return TreeNode(
            guid=guid_of(record),
            kind="attribute",
            name=values.get("attr_name"),
            type=values.get("attr_type"),
            stereotype=values.get("attr_stereotype"),
            has_notes=bool(values.get("attr_notes")),
            has_children=False,
            link=None if _is_literal(session, record) else query.attribute_link(session, record),
        )
    return TreeNode(
        guid=guid_of(record),
        kind="element",
        name=values.get("attr_name"),
        type=values.get("attr_object_type"),
        stereotype=values.get("attr_stereotype"),
        has_notes=bool(values.get("attr_note")),
        has_children=bool(_nested(session, record) or _attributes(session, record)),
        icon=_icon(session, record),
    )


def children(session, parent: str | None) -> list[TreeNode]:
    """Root packages for None; else a package's packages, diagrams, elements, or an element's nested ones, attributes."""
    if parent is None:
        return [_node(session, p) for p in _subpackages(session, None)]
    record = session.working.resolve(session.find(parent, kinds=("package", "element")))
    if record.table == "t_package":
        rows = _subpackages(session, record) + _diagrams(session, record) + _elements(session, record)
    else:
        rows = _by_name(_nested(session, record)) + _attributes(session, record)
    return [_node(session, r) for r in rows]


def _attribute_row(session, attribute: Record) -> AttributeRow:
    values = attribute.values
    classifier = values.get("attr_classifier")
    target = session.working.resolve(classifier) if isinstance(classifier, Ref) else None
    return AttributeRow(
        guid=guid_of(attribute),
        name=values.get("attr_name"),
        type=values.get("attr_type"),
        lower=_text(values.get("attr_lowerbound")),
        upper=_text(values.get("attr_upperbound")),
        notes=values.get("attr_notes"),
        default=_text(values.get("attr_default")),
        link=query.attribute_link(session, attribute),
        classifier=guid_of(target) if target is not None else None,
        position=_attr_pos(attribute),
    )


def _members(session, element: Record) -> tuple[list[AttributeRow], list[str]]:
    """An element's attribute rows, or for an Enumeration its literals alone."""
    rows = _attributes(session, element)
    if element.values.get("attr_object_type") == "Enumeration":
        return [], [a.values.get("attr_name") or "" for a in rows]
    return [_attribute_row(session, a) for a in rows], []


def _end_guid(session, ref) -> str:
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    return (guid_of(record) if record is not None else None) or ""


def _end_name(session, ref) -> str | None:
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    return record.values.get("attr_name") if record is not None else None


def _connector_ref(session, conn: Record) -> ConnectorRef:
    v = conn.values
    return ConnectorRef(
        guid=guid_of(conn),
        type=v.get("attr_connector_type"),
        name=v.get("attr_name"),
        source=_end_guid(session, v.get("attr_start_object_id")),
        target=_end_guid(session, v.get("attr_end_object_id")),
        source_name=_end_name(session, v.get("attr_start_object_id")),
        target_name=_end_name(session, v.get("attr_end_object_id")),
        source_role=v.get("attr_sourcerole"),
        target_role=v.get("attr_destrole"),
        source_card=v.get("attr_sourcecard"),
        target_card=v.get("attr_destcard"),
    )


def _package_of(session, record: Record) -> str | None:
    rs = session.working
    if record.table == "t_package":
        parent = record.values.get("attr_parent_id")
        return qualified_name(rs, parent) if isinstance(parent, Ref) and rs.resolve(parent) else None
    if record.table == "t_attribute":
        owner = rs.resolve(record.values.get("attr_object_id"))
        if owner is None:
            return None
        record = owner
    package = rs.owner_package(_ref(record))
    return qualified_name(rs, _ref(package)) if package is not None else None


def _diagram_details(session, record: Record) -> Details:
    values = record.values
    return Details(
        guid=guid_of(record),
        kind="diagram",
        name=values.get("attr_name"),
        qualified_name=qualified_name(session.working, _ref(record)),
        type=values.get("attr_diagram_type"),
        stereotypes=[s for s in [values.get("attr_stereotype")] if s],
        notes=values.get("attr_notes"),
        fields={
            "page_width": values.get("attr_cx"),
            "page_height": values.get("attr_cy"),
            "orientation": values.get("attr_orientation"),
            "objects": len(diagram_objects(session, _ref(record))),
        },
        tags={},
        package=_package_of(session, record),
        icon="diagram",
    )


def details(session, guid: str) -> Details:
    """Everything the details pane shows for one package, element, attribute, connector or diagram."""
    record = session.working.resolve(session.find(guid, kinds=_KINDS))
    if record.table == "t_diagram":
        return _diagram_details(session, record)
    if record.table not in ("t_package", "t_object", "t_attribute", "t_connector"):
        raise InvalidOperationError(f"no details for {record.table}")
    if record.table == "t_package" and _twin(session, record) is None:
        return _root_details(session, record)
    info = query.get(session, guid)
    result = Details(
        guid=info["guid"],
        kind=info["kind"],
        name=info["name"],
        qualified_name=info["qualified_name"],
        type=info["type"],
        stereotypes=info["stereotypes"],
        notes=info.get("notes"),
        fields={k: v for k, v in info.items() if k not in _OWN},
        tags=info["tags"],
        package=_package_of(session, record),
    )
    if record.table == "t_package":
        result.icon = "package"
    if record.table == "t_object":
        result.icon = _icon(session, record)
        result.attributes, result.literals = _members(session, record)
        ref = _ref(record)
        result.connectors = [
            _connector_ref(session, c)
            for c in session.working.records("t_connector")
            if ref in (c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id"))
        ]
    if record.table == "t_attribute" and not _is_literal(session, record):
        result.link = query.attribute_link(session, record)
    return result


def _off_counts(session, placed: set[Ref]) -> dict[Ref, int]:
    """Per placed element, the connectors that would be drawn if the other end were placed too (not Sequence) and
    whose other end is a real element (not a package twin, not dangling) that is not on the diagram."""
    rs = session.working
    counts: dict[Ref, int] = {}
    for c in rs.records("t_connector"):
        if c.values.get("attr_connector_type") == "Sequence":
            continue
        ends = (c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id"))
        for here, other in (ends, ends[::-1]):
            if here not in placed or other in placed or not isinstance(other, Ref) or other.table != "t_object":
                continue
            target = rs.resolve(other)
            if target is not None and not is_package_twin(target):
                counts[here] = counts.get(here, 0) + 1
    return counts


def _name_of(session, ref) -> str | None:
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    return record.values.get("attr_name") if record is not None else None


def _display_name(session, element: Record, diagram: Record) -> str | None:
    """The header name the server renderer writes: ``context::name`` where the context is a nesting class, or the
    package of an element from another package when the diagram shows foreign elements (unless it shows full
    package paths, which go in a footer instead)."""
    values = element.values
    name = values.get("attr_name")
    kind = values.get("attr_object_type")
    context = None
    if kind == "Class":
        parent = values.get("attr_parentid")
        owner = session.working.resolve(parent) if isinstance(parent, Ref) and parent.table == "t_object" else None
        if owner is not None and owner.values.get("attr_object_type") == "Class":
            context = owner.values.get("attr_name") or None
    dv = diagram.values
    try:
        show_foreign = bool(int(dv.get("attr_showforeign") or 0))
    except (TypeError, ValueError):
        show_foreign = False
    foreign = show_foreign and values.get("attr_package_id") != dv.get("attr_package_id") and kind in ("Class", "Part")
    if context is None and foreign:
        context = _name_of(session, values.get("attr_package_id"))
    fqn = foreign and parse_kv(dv.get("attr_styleex")).get("ShowFQN") == "1"
    return f"{context}::{name}" if context and not fqn else name


def _generalizations(session, element: Record) -> list[tuple[Ref, Record]]:
    here = _ref(element)
    out = []
    for c in session.working.records("t_connector"):
        v = c.values
        end = v.get("attr_end_object_id")
        if v.get("attr_connector_type") != "Generalization" or v.get("attr_start_object_id") != here:
            continue
        target = session.working.resolve(end) if isinstance(end, Ref) and end.table == "t_object" else None
        if target is not None:
            out.append((end, target))
    return out


def _shown_attributes(session, element: Record, inherited: bool) -> list:
    out = [_compartment_attribute(a) for a in _attributes(session, element)]
    seen = {_ref(element)}
    here, depth = element, 0
    while inherited:
        parents = _generalizations(session, here)
        if not parents or parents[0][0] in seen:
            break
        ref, here = parents[0]
        seen.add(ref)
        depth += 1
        out.extend(_compartment_attribute(a, here.values.get("attr_name"), depth) for a in _attributes(session, here))
    return out


def _diagram_object(session, row: Record, off: dict[Ref, int], diagram: Record, style, placed) -> DiagramObject:
    element = shown_element(session, row)
    left, top, right, bottom = from_ea(row.values)
    try:  # EA's own fill for this placement (BCol, a COLORREF; -1 = none)
        background = int(parse_kv(row.values.get("attr_objectstyle")).get("BCol", -1))
    except ValueError:
        background = -1
    base = dict(
        rect=(left, top, right, bottom),
        z=_int(row, "attr_sequence"),
        duid=duid(row.values.get("attr_objectstyle")),
    )
    if element is None:
        return DiagramObject(
            element=None,
            kind="Unknown",
            name=None,
            stereotypes=[],
            notes=None,
            off_diagram=0,
            fill=colorref_css(background),
            drawn_height=bottom - top,
            **base,
        )
    values = element.values
    kind = values.get("attr_object_type") or "Unknown"
    fill = object_fill(kind, values.get("attr_stereotype"), background, style)
    name = values.get("attr_name")
    display = _display_name(session, element, diagram)
    parent_name = next(
        (p.values.get("attr_name") for r, p in _generalizations(session, element) if r not in placed), None
    )
    objectstyle = row.values.get("attr_objectstyle")
    drawn = node_compartments(
        kind=kind,
        name=name or "",
        display_context=display[: -len(name) - 2] if display and name and display != name else None,
        parent_name=parent_name,
        objectstyle=objectstyle,
        rect=(left, -top, right, -bottom),
        note=values.get("attr_note"),
        attributes=_shown_attributes(session, element, shows_inherited(objectstyle)),
        hide_attributes=hides_attributes(diagram.values.get("attr_pdata")),
        style=style,
    )
    note = kind == "Note"
    return DiagramObject(
        compartments=[] if note else _compartments(drawn.texts),
        parent_name=None if note else parent_name,
        drawn_height=bottom - top if note else drawn.height,
        element=guid_of(element),
        kind=kind,
        name=values.get("attr_name"),
        stereotypes=[fq or name for name, fq in stereotype_names(session, element)],
        notes=values.get("attr_note"),
        off_diagram=off.get(_ref(element), 0),
        fill=fill,
        display_name=_display_name(session, element, diagram),
        icon=_icon(session, element),
        **base,
    )


#: Connector types the server renderer writes a «stereotype» for whatever the label slots say (unless hidden).
_STEREOTYPE_LABELLED = ("Abstraction", "Generalization", "Dependency", "Usage")


def _mid_labels(kind: str, name: str | None, stereotype: str | None, geometry: str | None) -> tuple:
    """The texts the server renderer draws at a connector's middle: (name above, «stereotype» below).

    Associations show each only when the diagram link has that label slot (LMT, LMB) and it is not hidden;
    the types in ``_STEREOTYPE_LABELLED`` show their stereotype unless its LMB slot is hidden."""
    slots = label_slots(geometry)

    def shown(slot: str) -> bool:
        return slot in slots and not slots[slot]

    stereo = f"«{stereotype}»" if stereotype else None
    if kind == "Association":
        top = name if name and name.strip() and shown("LMT") else None
        return top, stereo if stereo and shown("LMB") else None
    if kind in _STEREOTYPE_LABELLED and stereo and not slots.get("LMB", False):
        return None, stereo
    return None, None


def _packages(session, record: Record, rows: list[Record]) -> list[str]:
    """GUIDs of the diagram's package and of each shown element's owning package, first seen first."""
    rs = session.working
    found: list[str] = []
    for owned in [record, *(e for e in (shown_element(session, r) for r in rows) if e is not None)]:
        package = rs.owner_package(_ref(owned))
        guid = guid_of(rs.resolve(package)) if package is not None else None
        if guid and guid not in found:
            found.append(guid)
    return found


def diagram(session, guid: str) -> DiagramView:
    """A diagram's objects with geometry, the lines between them and each object's off-diagram connector count."""
    record = session.working.resolve(session.find(guid, kinds=("diagram",)))
    this = Ref("t_diagram", record.key)
    rows = sorted(diagram_objects(session, this), key=lambda r: (_int(r, "attr_sequence"), str(r.key)))
    placed = {_ref(e) for e in (shown_element(session, r) for r in rows) if e is not None}
    off = _off_counts(session, placed)
    # the same style render_working gives the server renderer
    style = render_style(session)
    objects = [_diagram_object(session, r, off, record, style, placed) for r in rows]
    links = {
        link.values.get("attr_connectorid"): link
        for link in session.working.records("t_diagramlinks")
        if link.values.get("attr_diagramid") == this
    }
    hidden = {conn for conn, link in links.items() if link.values.get("attr_hidden")}
    lines = []
    for c in session.working.records("t_connector"):
        v = c.values
        if v.get("attr_connector_type") == "Sequence" or _ref(c) in hidden:
            continue
        if v.get("attr_start_object_id") not in placed or v.get("attr_end_object_id") not in placed:
            continue
        ref = _connector_ref(session, c)
        stereotype = v.get("attr_stereotype") or None
        link = links.get(_ref(c))
        mid_top, mid_bottom = _mid_labels(
            ref.type or "", ref.name, stereotype, link.values.get("attr_geometry") if link else None
        )
        source_end, target_end = connector_ends(
            ref.type or "",
            v.get("attr_direction"),
            v.get("attr_sourcestyle"),
            v.get("attr_deststyle"),
            v.get("attr_sourceisaggregate"),
            v.get("attr_destisaggregate"),
        )
        lines.append(
            DiagramLine(
                connector=ref.guid,
                type=ref.type or "",
                source=ref.source,
                target=ref.target,
                source_role=ref.source_role,
                target_role=ref.target_role,
                source_card=ref.source_card,
                target_card=ref.target_card,
                name=ref.name,
                direction=v.get("attr_direction"),
                stereotype=stereotype,
                mid_top=mid_top,
                mid_bottom=mid_bottom,
                source_end=End(kind=source_end),
                target_end=End(kind=target_end),
                dash=line_dash(ref.type or ""),
            )
        )
    kind = record.values.get("attr_diagram_type") or ""
    return DiagramView(
        guid=guid_of(record),
        name=record.values.get("attr_name"),
        type=kind,
        stereotype=record.values.get("attr_stereotype"),
        package=_package_of(session, record) or "",
        packages=_packages(session, record, rows),
        notes=record.values.get("attr_notes"),
        objects=objects,
        lines=lines,
        # dangling objects (element None) have their own empty box on the canvas
        editable=kind != "Sequence" and all(o.element is None or o.kind in CANVAS_KINDS for o in objects),
    )
