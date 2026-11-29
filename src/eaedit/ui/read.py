"""Read model of the browser UI: tree children and details, as plain pydantic values."""

from __future__ import annotations

from eacore.records import Key, Record, Ref
from eaedit.errors import InvalidOperationError
from eaedit.ops import query
from eaedit.ops.common import stereotype_names
from eaedit.resolve import guid_of, is_package_twin, qualified_name
from eaedit.diagrams.geometry import from_ea
from eaedit.diagrams.render import (
    SEQUENCE_LIFELINE_KINDS,
    CompartmentAttribute,
    CompartmentText,
    colorref_css,
    connector_ends,
    connector_stereotype_label,
    fragment_label,
    lifeline_head_fill,
    lifeline_label,
    message_texts,
    line_dash,
    hides_attributes,
    label_slots,
    node_compartments,
    note_lines,
    object_fill,
    render_style,
    shows_inherited,
)
from eacore.catalogue import UNKNOWN_PROFILE, AmbiguousStereotype
from eacore.backends import XmiBackend
from eacore.embedded import duid, parse_kv
from eaedit.ops.diagrams import (
    can_shift,
    operands_of,
    shown_element,
)
from eaedit.ops.bindings import binding_holds, bound_guid, lifeline_classifier, message_operations
from eaedit.ui.changes import marks_for
from eaedit.ui.index import index_for, int_column as _int
from eaedit.ui.schemas import (
    AttributeRow,
    Choice,
    Compartment,
    ConnectorRef,
    Details,
    DiagramEntry,
    DiagramLine,
    DiagramObject,
    DiagramView,
    DropChoice,
    End,
    Icon,
    ItemRef,
    KindOption,
    LiteralRow,
    Operand,
    Row,
    SequenceMessage,
    Shape,
    TreeNode,
)

#: Summary keys that Details carries as their own members rather than under ``fields``.
_OWN = {"kind", "guid", "name", "qualified_name", "type", "stereotypes", "tags", "notes"}
_KINDS = ("package", "element", "attribute", "connector", "diagram")

#: Object kinds the browser canvas draws as a class box (header and compartments). A Note is a note; every other
#: kind (Part, State, ...) a generic box with its name, «stereotypes» and kind. The server renderer draws a
#: Requirement as it draws a class (no keyword; its notes compartment when shown; it carries no attributes).
CLASS_KINDS = frozenset({"Class", "Interface", "Enumeration", "DataType", "PrimitiveType", "Requirement"})

#: Object kinds a sequence diagram shows as lifelines: those the server renderer draws as lifelines (EA's own
#: Lifeline element, stored as Object_Type "Sequence", among them), and an Actor or Object: EA shows them as
#: lifelines; the renderer leaves them out.
LIFELINE_KINDS = frozenset({*SEQUENCE_LIFELINE_KINDS, "Actor", "Object", "Sequence"})


def shape_of(kind: str, sequence: bool = False) -> Shape:
    """The canvas shape for an object of EA kind ``kind``; ``sequence``: on a sequence diagram, where lifelines and
    combined fragments have their own shapes."""
    if sequence and kind in LIFELINE_KINDS:
        return "lifeline"
    if sequence and kind == "InteractionFragment":
        return "fragment"
    return "class" if kind in CLASS_KINDS else "note" if kind == "Note" else "box"


#: First stereotype that names an IDL kind wins; else the EA object type decides.
IDL_ICONS: dict[str, Icon] = {
    "idlStruct": "struct",
    "idlEnum": "enum",
    "idlTypedef": "typedef",
    "idlUnion": "union",
    "idlMap": "map",
}
#: IDL kind keyword and the stereotype that gives an element that kind, in the order the kind select lists them.
IDL_KINDS = (
    ("struct", "idlStruct"),
    ("union", "idlUnion"),
    ("enum", "idlEnum"),
    ("typedef", "idlTypedef"),
    ("map", "idlMap"),
)
TYPE_ICONS: dict[str, Icon] = {
    "Class": "class",
    "Interface": "interface",
    "Enumeration": "enumeration",
    "Note": "note",
    "Part": "part",
    "Activity": "activity",
}


def icon_of(session, element: Record) -> Icon:
    """Icon of a ``t_object`` row (see ``schemas.Icon``)."""
    for name, fq in stereotype_names(session, element, index_for(session)):
        icon = IDL_ICONS.get(name) or IDL_ICONS.get((fq or "").rsplit("::", 1)[-1])
        if icon:
            return icon
    return TYPE_ICONS.get(element.values.get("attr_object_type") or "", "other")


def _ref(record: Record) -> Ref:
    return Ref(record.table, record.key)


def _attr_pos(record: Record) -> int:
    return _int(record, "attr_pos")


def _text(value) -> str | None:
    return None if value is None else str(value)


def _nested(session, element: Record) -> list[Record]:
    return index_for(session).nested_by_parent.get(element.key, [])


def _attributes(session, element: Record) -> list[Record]:
    return index_for(session).attributes_by_owner.get(_ref(element), [])


def _subpackages(session, package: Record | None) -> list[Record]:
    return index_for(session).children_packages.get(package.key if package is not None else None, [])


def _diagrams(session, package: Record) -> list[Record]:
    return index_for(session).diagrams_by_package.get(package.key, [])


def _elements(session, package: Record) -> list[Record]:
    return index_for(session).elements_by_package.get(package.key, [])


def _twin(session, package: Record) -> Record | None:
    """A package's t_object twin; a root package such as the model itself has none."""
    return index_for(session).twin_of_package.get(package.key)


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
    )


def _is_literal(session, attribute: Record) -> bool:
    """An attribute of an Enumeration is a literal: it has no type to link."""
    owner = session.working.resolve(attribute.values.get("attr_object_id"))
    return owner is not None and owner.values.get("attr_object_type") == "Enumeration"


def _node(session, record: Record) -> TreeNode:
    node = _plain_node(session, record)
    node.change = marks_for(session).get(node.guid)
    if record.table == "t_object":
        node.icon = icon_of(session, record)
    elif record.table in ("t_package", "t_diagram"):
        node.icon = node.kind  # type: ignore[assignment]
    return node


def _plain_node(session, record: Record) -> TreeNode:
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
            link=None if _is_literal(session, record) else query.attribute_link(session, record, index_for(session)),
        )
    return TreeNode(
        guid=guid_of(record),
        kind="element",
        name=values.get("attr_name"),
        type=values.get("attr_object_type"),
        stereotype=values.get("attr_stereotype"),
        has_notes=bool(values.get("attr_note")),
        has_children=bool(_nested(session, record) or _attributes(session, record)),
    )


def children(session, parent: str | None) -> list[TreeNode]:
    """Root packages for None; else a package's packages, diagrams, elements, or an element's nested ones, attributes."""
    if parent is None:
        return [_node(session, p) for p in _subpackages(session, None)]
    record = session.working.resolve(session.find(parent, kinds=("package", "element")))
    if record.table == "t_package":
        rows = _subpackages(session, record) + _diagrams(session, record) + _elements(session, record)
    else:
        rows = _nested(session, record) + _attributes(session, record)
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
        link=query.attribute_link(session, attribute, index_for(session)),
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
            "objects": len(index_for(session).objects_by_diagram.get(_ref(record), [])),
        },
        tags={},
        package=_package_of(session, record),
    )


def details(session, guid: str, idl_layer: bool = False) -> Details:
    """Everything the details pane shows for one package, element, attribute, connector or diagram.

    ``idl_layer``: an eaidl config is attached, so every element is offered the IDL kinds."""
    record = session.working.resolve(session.find(guid, kinds=_KINDS))
    result = _details(session, guid, record)
    result.change = marks_for(session).get(result.guid)
    if result.kind in ("package", "diagram"):
        result.icon = result.kind
    elif result.kind == "element":
        result.icon = icon_of(session, record)
    _add_edit_refs(session, record, result)
    if result.kind == "element":
        _add_kinds(session, result, idl_layer)
    _add_sequence(session, record, result)
    return result


#: Lifeline elements the properties pane offers a classifier for: EA's Lifeline (type ``Sequence``) and an instance.
_CLASSIFIED_LIFELINES = ("Sequence", "Object")


def _add_sequence(session, record: Record, result: Details) -> None:
    """What the properties pane edits on a sequence diagram: a message's operation, a lifeline's classifier, a
    fragment's operands. None of it on an XMI export (the operations refuse it there)."""
    if _xmi(session):
        return
    values = record.values
    if record.table == "t_connector" and values.get("attr_connector_type") == "Sequence":
        options = message_operations(session, guid_of(record))
        first = options[0][2] if options else None
        result.operation_options = [
            Choice(value=guid, label=label if owner == first else f"{owner}::{label}") for guid, label, owner in options
        ]
        bound = bound_guid(session, record)
        if bound is None:
            result.operation_state = "unbound"
            return
        result.refs["operation"] = bound
        result.fields["arguments"] = parse_kv(values.get("attr_styleex") or "").get("paramvalues", "")
        result.fields["assign_to"] = parse_kv(values.get("attr_pdata2") or "").get("retatt", "")
        if binding_holds(session, record):
            result.operation_state = "bound"
        else:
            # bound to an operation that is gone or no longer its target's: kept as a choice, so it shows
            result.operation_state = "missing"
            label = f"{values.get('attr_name') or bound} (missing)"
            result.operation_options = [Choice(value=bound, label=label), *result.operation_options]
    elif record.table == "t_object" and values.get("attr_object_type") in _CLASSIFIED_LIFELINES:
        classes = [r for r in session.working.records("t_object") if r.values.get("attr_object_type") == "Class"]
        named = sorted((qualified_name(session.working, _ref(c)), guid_of(c)) for c in classes)
        result.classifier_options = [Choice(value=guid, label=name) for name, guid in named if guid]
        classifier = lifeline_classifier(session, record)
        if classifier is not None:
            result.refs["classifier"] = guid_of(classifier)
    elif record.table == "t_object" and values.get("attr_object_type") == "InteractionFragment":
        result.operands = _operands(session, record)


def _xmi(session) -> bool:
    return isinstance(session.backend, XmiBackend)


def _operands(session, fragment: Record) -> list[Operand]:
    xref = index_for(session).partitions.get((guid_of(fragment) or "").upper())
    return [Operand(guid=g, guard=guard, size=size) for g, guard, size in operands_of(xref)]


def kind_stereotype(session, name: str, fallback: str | None = None) -> str:
    """What to send to apply stereotype ``name``: the catalogue's own entry (a profile-less one by its bare name),
    else ``fallback`` (default: the IDL profile's ``IDL::<name>``)."""
    try:
        fq = session.catalogues.lookup(name)
    except AmbiguousStereotype:
        fq = None
    if fq is None:
        return fallback if fallback is not None else f"IDL::{name}"
    return name if fq.rpartition("::")[0] == UNKNOWN_PROFILE else fq


def _add_kinds(session, result: Details, idl_layer: bool) -> None:
    """``idl_kind`` and ``kind_options`` when the IDL layer applies to the element (see ``Details``)."""
    by_short = {s.rpartition("::")[2]: s for s in result.stereotypes}
    current = next((by_short[st] for _, st in IDL_KINDS if st in by_short), None)
    if not idl_layer and current is None:
        return
    result.idl_kind = current
    result.kind_options = [
        KindOption(
            label=f"{keyword}  «{st}»",
            stereotype=current
            if current is not None and current.rpartition("::")[2] == st
            else kind_stereotype(session, st),
        )
        for keyword, st in IDL_KINDS
    ]


def _guid_at(session, ref) -> str | None:
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    return guid_of(record) if record is not None else None


def _package_guid(session, record: Record) -> str | None:
    rs = session.working
    if record.table == "t_package":
        return _guid_at(session, record.values.get("attr_parent_id"))
    if record.table == "t_attribute":
        owner = rs.resolve(record.values.get("attr_object_id"))
        if owner is None:
            return None
        record = owner
    package = rs.owner_package(_ref(record))
    return _guid_at(session, _ref(package)) if package is not None else None


def _item_ref(session, element: Record, connectors: int = 0) -> ItemRef:
    return ItemRef(
        guid=guid_of(element),
        name=element.values.get("attr_name"),
        icon=icon_of(session, element),
        package=_package_of(session, element),
        connectors=connectors,
    )


def _real_element(session, ref) -> Record | None:
    """The element a connector end names: None for a dangling end or a package twin."""
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    if record is None or record.table != "t_object" or is_package_twin(record):
        return None
    return record


def _used_by(session, element: Record) -> list[ItemRef]:
    """Owners of attributes typed by ``element`` and elements generalizing it, by name."""
    index = index_for(session)
    ref = _ref(element)
    name = element.values.get("attr_name")
    owners: dict[Key, Record] = {}
    candidates = {a.key: a for a in index.attributes_by_classifier.get(ref, [])}
    if name:
        candidates.update((a.key, a) for a in index.attributes_by_type_name.get(name, []))
    for attribute in candidates.values():
        target, _ = query.type_target(session, attribute, index)
        owner = _real_element(session, attribute.values.get("attr_object_id"))
        if target is not None and target.key == element.key and owner is not None:
            owners.setdefault(owner.key, owner)
    for conn in index.connectors_by_end.get(ref, []):
        values = conn.values
        if values.get("attr_connector_type") == "Generalization" and values.get("attr_end_object_id") == ref:
            source = _real_element(session, values.get("attr_start_object_id"))
            if source is not None:
                owners.setdefault(source.key, source)
    rows = [_item_ref(session, r) for r in owners.values()]
    return sorted(rows, key=lambda r: (r.name or "", r.guid))


def _related(session, element: Record) -> list[ItemRef]:
    """Elements at the other end of ``element``'s connectors, with how many connectors join them, by name."""
    ref = _ref(element)
    counts: dict[Key, int] = {}
    records: dict[Key, Record] = {}
    for conn in index_for(session).connectors_by_end.get(ref, []):
        values = conn.values
        start, end = values.get("attr_start_object_id"), values.get("attr_end_object_id")
        other = _real_element(session, end if start == ref else start)
        if other is None or other.key == element.key:
            continue
        records[other.key] = other
        counts[other.key] = counts.get(other.key, 0) + 1
    rows = [_item_ref(session, records[key], counts[key]) for key in records]
    return sorted(rows, key=lambda r: (r.name or "", r.guid))


def _linked_attribute(session, conn: Record) -> Record | None:
    """The attribute of the connector's source whose linked association is ``conn``."""
    values = conn.values
    if values.get("attr_connector_type") != "Association":
        return None
    index = index_for(session)
    for attribute in index.attributes_by_owner.get(values.get("attr_start_object_id"), []):
        if attribute.values.get("attr_name") != values.get("attr_destrole"):
            continue
        linked = query.linked_association(session, attribute, index)
        if linked is not None and linked.key == conn.key:
            return attribute
    return None


#: StyleEx key of each Association end linked to an attribute of its element (EA's "Link to Element Feature"), and
#: the connector column naming that end's element.
_FEATURE_ENDS = {"source": ("LFSP", "attr_start_object_id"), "target": ("LFEP", "attr_end_object_id")}


def _feature_ends(session, conn: Record) -> dict[str, Record]:
    """The attribute each end of ``conn`` is linked to, by end; an attribute not on that end's element is ignored."""
    values = conn.values
    if values.get("attr_connector_type") != "Association":
        return {}
    style = parse_kv(values.get("attr_styleex"))
    index = index_for(session)
    ends: dict[str, Record] = {}
    for end, (key, column) in _FEATURE_ENDS.items():
        value = style.get(key, "")
        guid = value[: value.find("}") + 1] if value.startswith("{") else ""
        if not guid:
            continue
        for attribute in index.attributes_by_owner.get(values.get(column), []):
            if attribute.values.get("attr_ea_guid") == guid:
                ends[end] = attribute
                break
    return ends


def _shown_on(session) -> dict[Key, list[Ref]]:
    """Diagrams by the key of each element they show, in table order; computed once per model version."""
    index = index_for(session)
    shown = index.derived.get("shown_on")
    if shown is None:
        shown = {}
        for diagram, rows in index.objects_by_diagram.items():
            for row in rows:
                element = row.values.get("attr_object_id")
                if isinstance(element, Ref) and diagram not in shown.setdefault(element.key, []):
                    shown[element.key].append(diagram)
        index.derived["shown_on"] = shown
    return shown  # type: ignore[return-value]


def _diagram_refs(session, diagrams: list[Ref]) -> list[ItemRef]:
    rs = session.working
    refs = []
    for ref in diagrams:
        record = rs.resolve(ref)
        if record is None:
            continue
        package = record.values.get("attr_package_id")
        refs.append(
            ItemRef(
                guid=guid_of(record),
                name=record.values.get("attr_name"),
                icon="diagram",
                package=qualified_name(rs, package) if isinstance(package, Ref) and rs.resolve(package) else None,
            )
        )
    return sorted(refs, key=lambda r: ((r.package or "").lower(), (r.name or "").lower()))


def _diagrams_showing(session, record: Record) -> list[ItemRef]:
    """``Details.diagrams``: the diagrams that show ``record``."""
    shown = _shown_on(session)
    values = record.values
    if record.table == "t_attribute":
        owner = values.get("attr_object_id")
        return _diagram_refs(session, shown.get(owner.key, []) if isinstance(owner, Ref) else [])
    if record.table == "t_connector":
        if values.get("attr_connector_type") == "Sequence":
            diagram = values.get("attr_diagramid")
            return _diagram_refs(session, [diagram] if isinstance(diagram, Ref) else [])
        start, end = values.get("attr_start_object_id"), values.get("attr_end_object_id")
        if not isinstance(start, Ref) or not isinstance(end, Ref):
            return []
        ends = set(shown.get(end.key, []))
        links = index_for(session).links_by_diagram
        both = [
            d
            for d in shown.get(start.key, [])
            if d in ends
            and not any(
                link.values.get("attr_connectorid") == Ref("t_connector", record.key) and link.values.get("attr_hidden")
                for link in links.get(d, [])
            )
        ]
        return _diagram_refs(session, both)
    if record.table == "t_object":
        return _diagram_refs(session, shown.get(record.key, []))
    return []


_TREE_PARENT = {
    "t_attribute": "attr_object_id",
    "t_diagram": "attr_package_id",
    "t_package": "attr_parent_id",
}


def _tree_path(session, record: Record) -> list[str]:
    """``Details.path``: the GUIDs of the tree nodes above ``record``, root first, as ``children`` lists them."""
    rs = session.working
    path: list[str] = []
    seen: set[Key] = set()
    current = record
    while current.key not in seen:
        seen.add(current.key)
        values = current.values
        if current.table == "t_object":
            nested = values.get("attr_parentid")
            parent = nested if isinstance(nested, Ref) and nested.table == "t_object" else values.get("attr_package_id")
        elif current.table in _TREE_PARENT:
            parent = values.get(_TREE_PARENT[current.table])
        else:
            return []
        above = rs.resolve(parent) if isinstance(parent, Ref) else None
        if above is None:
            break
        path.append(guid_of(above))
        current = above
    return path[::-1]


def _add_edit_refs(session, record: Record, result: Details) -> None:
    """``refs``, ``used_by`` and ``related``: what the properties pane needs to edit and navigate."""
    refs: dict[str, str | None] = {"package": _package_guid(session, record)}
    if record.table == "t_attribute":
        index = index_for(session)
        refs["owner"] = _guid_at(session, record.values.get("attr_object_id"))
        refs["classifier"] = _guid_at(session, record.values.get("attr_classifier"))
        target, _ = query.type_target(session, record, index)
        refs["type"] = guid_of(target) if target is not None else None
        association = query.linked_association(session, record, index)
        refs["association"] = guid_of(association) if association is not None else None
    elif record.table == "t_connector":
        refs["source"] = _guid_at(session, record.values.get("attr_start_object_id"))
        refs["target"] = _guid_at(session, record.values.get("attr_end_object_id"))
        attribute = _linked_attribute(session, record)
        refs["attribute"] = guid_of(attribute) if attribute is not None else None
        for end, feature in _feature_ends(session, record).items():
            refs[f"{end}_feature"] = guid_of(feature)
            result.fields[f"{end}_feature"] = feature.values.get("attr_name")
    elif record.table == "t_object" and not is_package_twin(record):
        result.used_by = _used_by(session, record)
        result.related = _related(session, record)
    result.refs = {k: v for k, v in refs.items() if v}
    result.diagrams = _diagrams_showing(session, record)
    result.path = _tree_path(session, record)


def _details(session, guid: str, record: Record) -> Details:
    if record.table == "t_diagram":
        return _diagram_details(session, record)
    if record.table not in ("t_package", "t_object", "t_attribute", "t_connector"):
        raise InvalidOperationError(f"no details for {record.table}")
    if record.table == "t_package" and _twin(session, record) is None:
        return _root_details(session, record)
    info = query.get(session, guid, index_for(session))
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
    if record.table == "t_object":
        result.attributes, result.literals = _members(session, record)
        if result.literals:
            result.literal_rows = [
                LiteralRow(
                    guid=guid_of(a),
                    name=a.values.get("attr_name"),
                    notes=a.values.get("attr_notes"),
                    position=_attr_pos(a),
                )
                for a in _attributes(session, record)
            ]
        ref = _ref(record)
        result.connectors = [_connector_ref(session, c) for c in index_for(session).connectors_by_end.get(ref, [])]
    if record.table == "t_attribute" and not _is_literal(session, record):
        result.link = query.attribute_link(session, record, index_for(session))
    return result


def _off_counts(session, placed: set[Ref]) -> dict[Ref, int]:
    """Per placed element, the connectors that would be drawn if the other end were placed too (not Sequence) and
    whose other end is a real element (not a package twin, not dangling) that is not on the diagram."""
    rs = session.working
    by_end = index_for(session).connectors_by_end
    counts: dict[Ref, int] = {}
    for here in placed:
        for c in by_end.get(here, []):
            if c.values.get("attr_connector_type") == "Sequence":
                continue
            start, end = c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id")
            for mine, other in ((start, end), (end, start)):
                if mine != here or other in placed or not isinstance(other, Ref) or other.table != "t_object":
                    continue
                target = rs.resolve(other)
                if target is not None and not is_package_twin(target):
                    counts[here] = counts.get(here, 0) + 1
    return counts


def _name_of(session, ref) -> str | None:
    record = session.working.resolve(ref) if isinstance(ref, Ref) else None
    return record.values.get("attr_name") if record is not None else None


def _display_context(session, element: Record, diagram: Record) -> str | None:
    """The context of the header name the server renderer writes as ``context::name``: a nesting class, or the
    package of an element from another package when the diagram shows foreign elements (unless it shows full
    package paths, which go in a footer instead); None for the bare name."""
    values = element.values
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
    return context if context and not fqn else None


def _generalizations(session, element: Record) -> list[tuple[Ref, Record]]:
    """The elements ``element`` generalizes to, as (ref, record), in connector order; as the server renderer
    reads them (the target must exist)."""
    index = index_for(session)
    here = _ref(element)
    out = []
    for c in sorted(index.connectors_by_end.get(here, []), key=lambda c: index.connector_order[c.key]):
        v = c.values
        end = v.get("attr_end_object_id")
        if v.get("attr_connector_type") != "Generalization" or v.get("attr_start_object_id") != here:
            continue
        target = session.working.resolve(end) if isinstance(end, Ref) and end.table == "t_object" else None
        if target is not None:
            out.append((end, target))
    return out


def _compartment_attribute(attribute: Record, owner: str | None = None, depth: int = 0) -> CompartmentAttribute:
    v = attribute.values
    return CompartmentAttribute(
        guid=guid_of(attribute),
        name=v.get("attr_name") or "",
        type=(v.get("attr_type") or "").strip(),
        lower=_text(v.get("attr_lowerbound")),
        upper=_text(v.get("attr_upperbound")),
        scope=v.get("attr_scope"),
        stereotype=v.get("attr_stereotype"),
        owner=owner,
        depth=depth,
    )


def _shown_attributes(session, element: Record, inherited: bool) -> list[CompartmentAttribute]:
    """The element's attributes and, when the placement shows inherited ones (``AttInh=1``), those of each
    ancestor up its first generalization, as the server renderer reads them."""
    out = [_compartment_attribute(a) for a in _attributes(session, element)]
    if not inherited:
        return out
    seen = {_ref(element)}
    here, depth = element, 0
    while True:
        parents = _generalizations(session, here)
        if not parents or parents[0][0] in seen:
            break
        ref, here = parents[0]
        seen.add(ref)
        depth += 1
        owner = here.values.get("attr_name")
        out.extend(_compartment_attribute(a, owner, depth) for a in _attributes(session, here))
    return out


def _compartments(texts: list[CompartmentText]) -> list[Compartment]:
    """The renderer's compartment texts as compartments: each heading starts one, and the notes have their own."""
    result: list[Compartment] = []
    for t in texts:
        if t.kind == "stereotype":
            result.append(Compartment(kind="stereotype-group", title=t.text))
        elif t.kind == "owner":
            result.append(Compartment(kind="attributes", title=t.text))
        elif t.kind == "note":
            if not result or result[-1].kind != "notes":
                result.append(Compartment(kind="notes"))
            result[-1].rows.append(Row(text=t.text))
        else:
            if not result or result[-1].kind == "notes":
                result.append(Compartment(kind="attributes"))
            result[-1].rows.append(Row(text=f"{t.symbol} {t.text}", attribute=t.attribute))
    return result


def _showing_notes(objectstyle: str | None) -> str:
    """The placement's ObjectStyle with its notes compartment on (``Notes=1``), as EA writes it for that option."""
    kept = [kv for kv in (objectstyle or "").split(";") if kv and not kv.startswith("Notes=")]
    return ";".join([*kept, "Notes=1"]) + ";"


def _diagram_object(
    session,
    row: Record,
    off: dict[Ref, int],
    diagram: Record,
    style,
    placed: set[Ref],
    notes_on_shapes: bool = False,
) -> DiagramObject:
    element = shown_element(session, row)
    left, top, right, bottom = from_ea(row.values)
    objectstyle = row.values.get("attr_objectstyle")
    try:  # EA's own fill for this placement (BCol, a COLORREF; -1 = none)
        background = int(parse_kv(objectstyle).get("BCol", -1))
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
    name = values.get("attr_name")
    fill = object_fill(kind, values.get("attr_stereotype"), background, style)
    context = _display_context(session, element, diagram)
    # the renderer names the first general class that is not on the diagram above the header
    parent_name = next(
        (p.values.get("attr_name") for ref, p in _generalizations(session, element) if ref not in placed), None
    )
    drawn = node_compartments(
        kind=kind,
        name=name or "",
        display_context=context,
        parent_name=parent_name,
        # "notes on shapes" (a view option of the UI): every class as if its placement showed its notes
        objectstyle=_showing_notes(objectstyle) if notes_on_shapes and kind != "Note" else objectstyle,
        rect=(left, -top, right, -bottom),
        note=values.get("attr_note"),
        attributes=_shown_attributes(session, element, shows_inherited(objectstyle)),
        hide_attributes=hides_attributes(diagram.values.get("attr_pdata")),
        style=style,
    )
    shape = shape_of(kind, diagram.values.get("attr_diagram_type") == "Sequence")
    # notes, generic boxes, lifelines and fragments have no compartments: drawn at their stored size
    boxed = shape == "class"
    shown = f"{context}::{name}" if context else name
    if shape == "box" and not name:  # an EA Text element, say: its content is its notes
        shown = _box_text(kind, values.get("attr_note"))
    elif shape == "lifeline":  # the head's text and fill, as the renderer draws them
        shown = lifeline_label(name, _classifier_name(session, element))
        fill = lifeline_head_fill(background, style)
    elif shape == "fragment":  # its operator and name in the tab; the frame is not filled
        shown = fragment_label(_int(element, "attr_ntype"), values.get("attr_stereotype"), name)
        fill = None
    return DiagramObject(
        element=guid_of(element),
        kind=kind,
        shape=shape,
        name=name,
        stereotypes=[fq or name for name, fq in stereotype_names(session, element, index_for(session))],
        notes=values.get("attr_note"),
        compartments=_compartments(drawn.texts) if boxed else [],
        parent_name=parent_name if boxed else None,
        drawn_height=drawn.height if boxed else bottom - top,
        off_diagram=off.get(_ref(element), 0),
        fill=fill,
        display_name=shown,
        change=marks_for(session).get(guid_of(element)),
        icon=icon_of(session, element),
        operands=_operands(session, element) if shape == "fragment" else [],
        **base,
    )


#: Connector types the server renderer writes a «stereotype» for whatever the label slots say (unless hidden).
_STEREOTYPE_LABELLED = ("Abstraction", "Generalization", "Dependency", "Usage")


def _mid_labels(
    kind: str, name: str | None, stereotype: str | None, geometry: str | None, label: str | None = None
) -> tuple:
    """The texts the server renderer draws at a connector's middle: (name above, «stereotype» below).

    Associations show each only when the diagram link has that label slot (LMT, LMB) and it is not hidden;
    the types in ``_STEREOTYPE_LABELLED`` show their stereotype unless its LMB slot is hidden."""
    slots = label_slots(geometry)

    def shown(slot: str) -> bool:
        return slot in slots and not slots[slot]

    stereo = connector_stereotype_label(stereotype, label)
    if kind == "Association":
        top = name if name and name.strip() and shown("LMT") else None
        return top, stereo if stereo and shown("LMB") else None
    if kind in _STEREOTYPE_LABELLED and stereo and not slots.get("LMB", False):
        return None, stereo
    return None, None


def _classifier_name(session, element: Record) -> str | None:
    """A Part's, instance's or lifeline's classifier, as the renderer names it in its lifeline head
    (``Classifier``, else for a Part the GUID in ``PDATA1``); None for other kinds."""
    kind = element.values.get("attr_object_type")
    if kind not in ("Part", "Object", "Sequence"):
        return None
    ref = element.values.get("attr_classifier")
    classifier = session.working.resolve(ref) if isinstance(ref, Ref) else None
    pdata1 = element.values.get("attr_pdata1")
    if classifier is None and kind == "Part" and isinstance(pdata1, str) and pdata1.startswith("{"):
        classifier = session.working.get("t_object", pdata1)
    return classifier.values.get("attr_name") if classifier is not None else None


def message_kind(call_type: str | None, pdata4: str | None) -> str:
    """A message's kind as the renderer reads it: a reply when ``PDATA4`` is ``1`` (EA's return mark) or ``PDATA1``
    is ``Reply`` (any case), else ``Asynchronous`` or synchronous from ``PDATA1``."""
    kind = (call_type or "").lower()
    if pdata4 == "1" or kind == "reply":
        return "reply"
    return "async" if kind == "asynchronous" else "sync"


#: Down from the last message, where one past the renderer's places goes (a message EA has not laid out).
_MESSAGE_STEP = 40
#: A lifeline's head height, and how far below the heads the first message goes when none has a stored place (as
#: the server renderer lays them out: eaidl's ``placed_sequence_messages``).
_LIFELINE_HEAD = 50
_FIRST_MESSAGE_GAP = 40

#: How far (px) a message's stored end may be from its lifeline's centre and still be on it (EA stores them 5 px in).
_ON_LIFELINE = 10

#: What the view says when the stored message positions (which the Server SVG draws) no longer fit the canvas.
POSITIONS_LAG = (
    "Messages are drawn in their order between their lifelines; their stored positions are kept as they were (EA's "
    "own layout after a reorder or a moved lifeline is not known yet), so the Server SVG still shows the old ones."
)


def _positions_lag(rows: list[Record], centres: dict[Ref, float]) -> bool:
    """Whether the Server SVG draws the messages (``rows`` in their order) elsewhere than the canvas: with every
    message placed it keeps their stored places, so they differ when those do not go down in the order; and a stored
    end off its lifeline's centre (the lifeline moved) is drawn there. A message without stored geometry is laid out
    the same way by both (``placed_sequence_messages``), and with one of them the SVG lays out the placed ones in
    their order too."""
    ys = [-_int(c, "attr_ptstarty") for c in rows]
    if all(y > 0 for y in ys) and any(a >= b for a, b in zip(ys, ys[1:])):
        return True
    for c in rows:
        if not (_int(c, "attr_ptstartx") or _int(c, "attr_ptendx")):
            continue  # drawn between the lifelines' centres by both
        for end, x in (("attr_start_object_id", "attr_ptstartx"), ("attr_end_object_id", "attr_ptendx")):
            centre = centres.get(c.values.get(end))
            if centre is not None and abs(_int(c, x) - centre) > _ON_LIFELINE:
                return True
    return False


def _sequence_messages(
    session, record: Record, centres: dict[Ref, float], tops: dict[Ref, int], style
) -> tuple[list[SequenceMessage], str | None, int | None]:
    """The messages of sequence diagram ``record`` in their order (``SeqNo``), the view's notice when their stored
    positions lag behind (``POSITIONS_LAG``), and how far down the lifelines are drawn at least (None: as stored);
    ``centres`` and ``tops``: each lifeline's centre x and top by its element.

    A message without a stored place goes ``_MESSAGE_STEP`` below the one before it, the first of all (no stored
    place before it) ``_FIRST_MESSAGE_GAP`` below its lifelines' heads; the lifelines then reach ``_MESSAGE_STEP``
    below the lowest message, as the server renderer draws them (nothing is written).

    The renderer draws each message at its stored ``PtStartY``, which ``set_message_order`` (SeqNo only, as EA was
    seen writing) does not rewrite. The canvas assumes, pending EA's ground truth, that the messages keep the
    renderer's places top to bottom in their order: as stored, each is where the renderer draws it; reordered, they
    take those places in the new order. What EA itself does on a reorder has not been observed."""
    this = Ref("t_diagram", record.key)
    rows = [
        c
        for c in session.working.records("t_connector")
        if c.values.get("attr_connector_type") == "Sequence" and c.values.get("attr_diagramid") == this
    ]
    rows.sort(key=lambda c: (_int(c, "attr_seqno"), str(c.key)))
    places = sorted(-_int(c, "attr_ptstarty") for c in rows if _int(c, "attr_ptstarty"))
    ends = [
        tops[e]
        for c in rows
        for e in (c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id"))
        if e in tops
    ]
    first = min(ends, default=0) + _LIFELINE_HEAD + _FIRST_MESSAGE_GAP
    messages: list[SequenceMessage] = []
    for i, c in enumerate(rows):
        v = c.values
        label, returns = message_texts(
            v.get("attr_name"), v.get("attr_pdata2"), v.get("attr_styleex"), style.ea_detail_nodes
        )
        y = places[i] if i < len(places) else messages[-1].y + _MESSAGE_STEP if messages else first
        messages.append(
            SequenceMessage(
                guid=guid_of(c),
                name=v.get("attr_name"),
                label=label,
                returns=returns,
                source=_end_guid(session, v.get("attr_start_object_id")),
                target=_end_guid(session, v.get("attr_end_object_id")),
                y=y,
                order=_int(c, "attr_seqno"),
                kind=message_kind(v.get("attr_pdata1"), v.get("attr_pdata4")),
            )
        )
    unplaced = any(not _int(c, "attr_ptstarty") for c in rows)
    reach = max(m.y for m in messages) + _MESSAGE_STEP if unplaced else None
    return messages, POSITIONS_LAG if _positions_lag(rows, centres) else None, reach


def _box_text(kind: str, note: str | None) -> str:
    """What a generic box without a name shows in its place (an EA Text element's content is its notes): its notes'
    first line, else its kind."""
    return next((line for line in note_lines(note) if line.strip()), kind)


def _editable(record: Record) -> bool:
    """Whether the canvas draws the diagram: every one now (a sequence diagram with its lifelines and messages)."""
    return True


def diagram(session, guid: str, notes_on_shapes: bool = False) -> DiagramView:
    """A diagram's objects with geometry, the lines between them and each object's off-diagram connector count.

    ``notes_on_shapes`` (the diagram's view setting): every class shows its notes compartment."""
    record = session.working.resolve(session.find(guid, kinds=("diagram",)))
    this = Ref("t_diagram", record.key)
    index = index_for(session)
    rows = sorted_rows(index, record)
    placed = {_ref(e) for e in (shown_element(session, r) for r in rows) if e is not None}
    off = _off_counts(session, placed)
    # the same style render_working gives the server renderer
    style = render_style(session)
    objects = [_diagram_object(session, r, off, record, style, placed, notes_on_shapes) for r in rows]
    # in drawing order, so the list is stable
    packages = [_package_guid(session, record)]
    packages += [_package_guid(session, e) for e in (shown_element(session, r) for r in rows) if e is not None]
    links = {link.values.get("attr_connectorid"): link for link in index.links_by_diagram.get(this, [])}
    hidden = {conn for conn, link in links.items() if link.values.get("attr_hidden")}
    lines = []
    between = {c.key: c for ref in placed for c in index.connectors_by_end.get(ref, [])}
    for c in sorted(between.values(), key=lambda c: index.connector_order[c.key]):
        v = c.values
        if v.get("attr_connector_type") == "Sequence" or _ref(c) in hidden:
            continue
        if v.get("attr_start_object_id") not in placed or v.get("attr_end_object_id") not in placed:
            continue
        ref = _connector_ref(session, c)
        stereotype = v.get("attr_stereotype") or None
        link = links.get(_ref(c))
        mid_top, mid_bottom = _mid_labels(
            ref.type or "",
            ref.name,
            stereotype,
            link.values.get("attr_geometry") if link else None,
            v.get("attr_btm_mid_label"),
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
                stereotypes=[name for name, _ in stereotype_names(session, c, index)],
                mid_top=mid_top,
                mid_bottom=mid_bottom,
                source_end=End(kind=source_end),
                target_end=End(kind=target_end),
                dash=line_dash(ref.type or ""),
            )
        )
    kind = record.values.get("attr_diagram_type") or ""
    messages, notice = [], None
    if kind == "Sequence":
        centres: dict[Ref, float] = {}
        tops: dict[Ref, int] = {}
        for r in rows:  # an element placed twice: its first placement, as the canvas draws its lines
            left, top, right, _ = from_ea(r.values)
            centres.setdefault(r.values.get("attr_object_id"), (left + right) / 2)
            tops.setdefault(r.values.get("attr_object_id"), top)
        messages, notice, reach = _sequence_messages(session, record, centres, tops, style)
        if reach is not None:  # drawn longer, never stored so: rect stays the placement
            for obj in objects:
                if obj.shape == "lifeline":
                    obj.drawn_height = max(obj.drawn_height, reach - obj.rect[1])
    return DiagramView(
        guid=guid_of(record),
        name=record.values.get("attr_name"),
        type=kind,
        stereotype=record.values.get("attr_stereotype"),
        package=_package_of(session, record) or "",
        packages=[p for p in dict.fromkeys(packages) if p],
        notes=record.values.get("attr_notes"),
        objects=objects,
        lines=lines,
        messages=messages,
        notice=notice,
        editable=_editable(record),
        can_make_room=can_shift(record),
        drops=_drops(record) if kind == "Sequence" and _editable(record) and not _xmi(session) else [],
    )


def _drops(record: Record) -> list[DropChoice]:
    """A sequence diagram's drop choices: a class as an instance of it, or as itself (EA's paste as instance / as
    link)."""
    args = {"diagram": guid_of(record)}
    return [
        DropChoice(
            label="As instance", op="create_instance_lifeline", args=args, element_arg="classifier", types=["Class"]
        ),
        DropChoice(label="As link", op="place_lifeline", args=args, element_arg="element", types=["Class"]),
    ]


def sorted_rows(index, record: Record) -> list[Record]:
    """A diagram's object rows in drawing order."""
    rows = index.objects_by_diagram.get(Ref("t_diagram", record.key), [])
    return sorted(rows, key=lambda r: (_int(r, "attr_sequence"), str(r.key)))


def diagram_list(session) -> list[DiagramEntry]:
    """Every diagram of the model, by package then name."""
    marks = marks_for(session)
    entries = [
        DiagramEntry(
            guid=guid_of(d),
            name=d.values.get("attr_name"),
            package=_package_of(session, d) or "",
            editable=_editable(d),
            change=marks.get(guid_of(d)),
        )
        for d in session.working.records("t_diagram")
    ]
    return sorted(entries, key=lambda e: (e.package.lower(), (e.name or "").lower()))
