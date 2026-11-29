"""Lookup tables over a session's working copy, so reads (the UI's, the text views') do not scan whole record tables.

An index is built once per ``(session, session.version)`` and dropped when the session is garbage collected (the
snapshot session is replaced when the model file changes) or its version moves (every operation, undo, rollback and
commit bumps it). Building costs one pass over the tables; each read is then a few dictionary lookups.
"""

from __future__ import annotations

import weakref
from dataclasses import dataclass, field

from eacore.integrity import STEREO_XREF_TYPES
from eacore.records import Key, Record, Ref
from eaedit.resolve import twin_package


def int_column(record: Record, column: str) -> int:
    """A numeric column as an int; 0 when unset or not a number."""
    try:
        return int(record.values.get(column))
    except (TypeError, ValueError):
        return 0


def by_name(records: list[Record]) -> list[Record]:
    return sorted(records, key=lambda r: (r.values.get("attr_name") or "", str(r.key)))


@dataclass
class ReadIndex:
    #: Packages by parent package key (None: roots), sorted by name.
    children_packages: dict[Key | None, list[Record]] = field(default_factory=dict)
    #: Diagrams by package key, sorted by name.
    diagrams_by_package: dict[Key, list[Record]] = field(default_factory=dict)
    #: Top-level (not nested) elements, package twins excluded, by package key, sorted by name.
    elements_by_package: dict[Key, list[Record]] = field(default_factory=dict)
    #: Nested elements by the key of the element nesting them, sorted by name.
    nested_by_parent: dict[Key, list[Record]] = field(default_factory=dict)
    #: Attributes by owner element, ordered by position.
    attributes_by_owner: dict[Ref, list[Record]] = field(default_factory=dict)
    #: Connectors by each of their ends, in table order.
    connectors_by_end: dict[Ref, list[Record]] = field(default_factory=dict)
    #: Position of each connector in its table, to restore table order after a merge.
    connector_order: dict[Key, int] = field(default_factory=dict)
    #: Elements (package twins excluded) by name, in table order.
    elements_by_name: dict[str, list[Record]] = field(default_factory=dict)
    #: The ``t_object`` twin of each package, by package key.
    twin_of_package: dict[Key, Record] = field(default_factory=dict)
    #: Diagram objects and diagram links by diagram, in table order.
    objects_by_diagram: dict[Ref, list[Record]] = field(default_factory=dict)
    links_by_diagram: dict[Ref, list[Record]] = field(default_factory=dict)
    #: Tagged values by owner (an element, attribute or connector row), lowest PropertyID first, new rows last.
    tags_by_owner: dict[Ref, list[Record]] = field(default_factory=dict)
    #: The stereotype list row (``t_xref``) of an object, by ``(client guid, xref type)``; the first one wins.
    stereotype_xrefs: dict[tuple[str, str], Record] = field(default_factory=dict)
    #: A combined fragment's operands row (``t_xref`` ``Partitions``), by the fragment's GUID in upper case.
    partitions: dict[str, Record] = field(default_factory=dict)
    #: Attributes by their type text, and by the element their Classifier names (``Details.used_by``).
    attributes_by_type_name: dict[str, list[Record]] = field(default_factory=dict)
    attributes_by_classifier: dict[Ref, list[Record]] = field(default_factory=dict)
    #: Change marks (``guid -> "new" | "modified"``) of this version, filled on first use by ``changes.marks_for``.
    marks: dict[str, str] | None = None
    #: Values derived from this version by their readers (e.g. the catalogue), filled on first use.
    derived: dict[str, object] = field(default_factory=dict, compare=False)

    @classmethod
    def build(cls, working) -> ReadIndex:
        ix = cls()
        packages: dict[Key | None, list[Record]] = {}
        for p in working.records("t_package"):
            parent = p.values.get("attr_parent_id")
            packages.setdefault(parent.key if isinstance(parent, Ref) else None, []).append(p)
        ix.children_packages = {k: by_name(v) for k, v in packages.items()}

        diagrams: dict[Key, list[Record]] = {}
        for d in working.records("t_diagram"):
            package = d.values.get("attr_package_id")
            if isinstance(package, Ref) and package.table == "t_package":
                diagrams.setdefault(package.key, []).append(d)
        ix.diagrams_by_package = {k: by_name(v) for k, v in diagrams.items()}

        elements: dict[Key, list[Record]] = {}
        nested: dict[Key, list[Record]] = {}
        for o in working.records("t_object"):
            twin = twin_package(o)
            if twin is not None:
                package = working.get("t_package", twin)
                if package is not None:  # a twin shares its package's GUID (by which the package finds it)
                    guid = package.values.get("attr_ea_guid") or package.key
                    if o.values.get("attr_ea_guid") == guid or o.key == guid:
                        ix.twin_of_package.setdefault(twin, o)
                continue
            ix.elements_by_name.setdefault(o.values.get("attr_name"), []).append(o)
            parent = o.values.get("attr_parentid")
            if isinstance(parent, Ref):
                if parent.table == "t_object":
                    nested.setdefault(parent.key, []).append(o)
                continue
            package = o.values.get("attr_package_id")
            if isinstance(package, Ref) and package.table == "t_package":
                elements.setdefault(package.key, []).append(o)
        ix.elements_by_package = {k: by_name(v) for k, v in elements.items()}
        ix.nested_by_parent = {k: by_name(v) for k, v in nested.items()}

        attributes: dict[Ref, list[Record]] = {}
        for a in working.records("t_attribute"):
            owner = a.values.get("attr_object_id")
            if isinstance(owner, Ref) and owner.table == "t_object":
                attributes.setdefault(owner, []).append(a)
            type_name = a.values.get("attr_type")
            if type_name:
                ix.attributes_by_type_name.setdefault(type_name, []).append(a)
            classifier = a.values.get("attr_classifier")
            if isinstance(classifier, Ref):
                ix.attributes_by_classifier.setdefault(classifier, []).append(a)
        ix.attributes_by_owner = {
            k: sorted(v, key=lambda a: (int_column(a, "attr_pos"), str(a.key))) for k, v in attributes.items()
        }

        for position, c in enumerate(working.records("t_connector")):
            ix.connector_order[c.key] = position
            ends = {c.values.get("attr_start_object_id"), c.values.get("attr_end_object_id")}
            for end in ends:
                if isinstance(end, Ref):
                    ix.connectors_by_end.setdefault(end, []).append(c)

        for r in working.records("t_diagramobjects"):
            diagram = r.values.get("attr_diagram_id")
            if isinstance(diagram, Ref):
                ix.objects_by_diagram.setdefault(diagram, []).append(r)
        for r in working.records("t_diagramlinks"):
            diagram = r.values.get("attr_diagramid")
            if isinstance(diagram, Ref):
                ix.links_by_diagram.setdefault(diagram, []).append(r)

        for table, column in (
            ("t_objectproperties", "attr_object_id"),
            ("t_attributetag", "attr_elementid"),
            ("t_connectortag", "attr_elementid"),
        ):
            for t in working.records(table):
                owner = t.values.get(column)
                if isinstance(owner, Ref):
                    ix.tags_by_owner.setdefault(owner, []).append(t)
        for rows in ix.tags_by_owner.values():
            rows.sort(key=lambda t: (t.rid is None, t.rid or 0))

        for x in working.records("t_xref"):
            v = x.values
            if v.get("attr_name") == "Stereotypes":
                ix.stereotype_xrefs.setdefault((v.get("attr_client"), v.get("attr_type")), x)
            elif v.get("attr_name") == "Partitions":
                ix.partitions.setdefault(str(v.get("attr_client") or "").upper(), x)
        return ix

    def stereotype_xref(self, guid: str | None, table: str = "t_object") -> Record | None:
        return self.stereotype_xrefs.get((guid, STEREO_XREF_TYPES[table]))


#: ``session -> (version, index)``; entries go with the session, so a replaced snapshot drops its index.
_CACHE: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def index_for(session) -> ReadIndex:
    """The index over ``session.working`` as of ``session.version``, built on first use."""
    cached = _CACHE.get(session)
    if cached is not None and cached[0] == session.version:
        return cached[1]
    index = ReadIndex.build(session.working)
    _CACHE[session] = (session.version, index)
    return index
