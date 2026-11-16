"""Read-only queries over a session's working copy. Not operations: nothing is changed or logged."""

from __future__ import annotations

from typing import Any

from eacore.records import Key, Record, Ref, key_str
from eaedit.defaults import FIELDS
from eaedit.errors import EaeditError, NotFoundError
from eaedit.ops.common import package_twin, stereotype_names, tag_table
from eaedit.resolve import guid_of, is_package_twin, qualified_name
from eaedit.scope import Scope

KIND = {"t_package": "package", "t_object": "element", "t_attribute": "attribute", "t_connector": "connector"}
#: Column holding each kind's own type (an attribute's type is its FIELDS "type").
TYPE_COLUMN = {"t_object": "attr_object_type", "t_connector": "attr_connector_type", "t_attribute": "attr_type"}


def _plain(session, value: Any) -> Any:
    """A column value fit for YAML or JSON: references become qualified names where they have one."""
    if not isinstance(value, Ref):
        return value
    try:
        return qualified_name(session.working, value)
    except EaeditError:
        return key_str(value.key)


def _subject(session, record: Record) -> Record:
    """The row the caller means: a package's ``t_object`` twin reads as the package."""
    if record.table == "t_object" and is_package_twin(record):
        package = session.working.resolve(record.values["attr_pdata1"])
        if package is not None:
            return package
    return record


def _summary(session, record: Record) -> dict:
    record = _subject(session, record)
    holder = package_twin(session, record) if record.table == "t_package" else record
    column = TYPE_COLUMN.get(record.table)
    return {
        "kind": KIND[record.table],
        "guid": guid_of(record),
        "name": record.values.get("attr_name"),
        "qualified_name": qualified_name(session.working, Ref(record.table, record.key)),
        "type": record.values.get(column) if column else "Package",
        "stereotype": holder.values.get("attr_stereotype"),
    }


def tags_of(session, record: Record, index=None) -> dict[str, Any]:
    """Tagged values of ``record`` by name, as EA shows them (the first of a duplicated name wins)."""
    owner = package_twin(session, record) if record.table == "t_package" else record
    table, column = tag_table(owner.table)
    ref = Ref(owner.table, owner.key)
    if index is not None:
        rows = list(index.tags_by_owner.get(ref, []))
    else:
        rows = [t for t in session.working.records(table) if t.values.get(column) == ref]
    # As EA shows duplicates: the lowest PropertyID first, new rows last; the first of a name wins.
    rows.sort(key=lambda t: (t.rid is None, t.rid or 0))
    tags: dict[str, Any] = {}
    for row in rows:
        tags.setdefault(row.values.get("attr_property"), row.values.get("attr_value"))
    return tags


def get(session, identifier: str, index=None) -> dict:
    """One record as a plain dict. ``index`` (an ``eaedit.index.ReadIndex``) replaces tag and stereotype scans."""
    record = session.working.resolve(session.find(identifier))
    result = _summary(session, record)
    del result["stereotype"]
    if record.table == "t_package":
        # element properties of a package live on its twin; the package row's own columns win
        twin = package_twin(session, record)
        sources = [(FIELDS["t_object"], twin), (FIELDS["t_package"], record)]
    else:
        sources = [(FIELDS.get(record.table, {}), record)]
    for fields, row in sources:
        for name, column in fields.items():
            result[name] = _plain(session, row.values.get(column))
    if record.table == "t_connector":
        for end, column in (("source", "attr_start_object_id"), ("target", "attr_end_object_id")):
            result[end] = _plain(session, record.values.get(column))
    elif record.table == "t_attribute":
        result["owner"] = _plain(session, record.values.get("attr_object_id"))
        result["classifier"] = _plain(session, record.values.get("attr_classifier"))
    result["stereotypes"] = [fq or name for name, fq in stereotype_names(session, record, index)]
    result["tags"] = tags_of(session, record, index)
    return result


def _roots(session, package: str | None) -> list[Ref]:
    """The package given, else the focus, else every root package."""
    if package is not None:
        return [session.find(package, kinds=("package",))]
    if session.scope.focus:
        return list(session.scope.focus)
    return [Ref("t_package", p.key) for p in session.working.records("t_package") if not _parent(p)]


def _parent(package: Record) -> Key | None:
    parent = package.values.get("attr_parent_id")
    return parent.key if isinstance(parent, Ref) else None


def _packages(session, roots: list[Ref]) -> set[Key]:
    return Scope(roots, "off").focus_packages(session.working)


def _sorted(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda row: (row["qualified_name"], row["guid"]))


def list_(session, package: str | None = None, recursive: bool = True) -> list[dict]:
    """Packages and elements below ``package`` (default: the focus), the starting packages excluded."""
    roots = _roots(session, package)
    starts = {ref.key for ref in roots}
    if recursive:
        packages = _packages(session, roots)
        holders = packages
    else:
        packages = {p.key for p in session.working.records("t_package") if _parent(p) in starts}
        holders = starts
    rows = [_summary(session, session.working.get("t_package", key)) for key in packages - starts]
    for obj in session.working.records("t_object"):
        package_ref = obj.values.get("attr_package_id")
        if not is_package_twin(obj) and isinstance(package_ref, Ref) and package_ref.key in holders:
            rows.append(_summary(session, obj))
    return _sorted(rows)


def tree(session, package: str | None = None) -> str:
    """An indented outline: each starting package, then its packages and elements, nested elements under owners."""
    working = session.working
    sub: dict[Key, list[Record]] = {}
    for pkg in working.records("t_package"):
        sub.setdefault(_parent(pkg), []).append(pkg)
    in_package: dict[Key, list[Record]] = {}
    in_element: dict[Key, list[Record]] = {}
    for obj in working.records("t_object"):
        if is_package_twin(obj):
            continue
        parent, package_ref = obj.values.get("attr_parentid"), obj.values.get("attr_package_id")
        if isinstance(parent, Ref):
            in_element.setdefault(parent.key, []).append(obj)
        elif isinstance(package_ref, Ref):
            in_package.setdefault(package_ref.key, []).append(obj)

    def label(record: Record) -> str:
        holder = package_twin(session, record) if record.table == "t_package" else record
        kind = "Package" if record.table == "t_package" else record.values.get("attr_object_type")
        stereotype = holder.values.get("attr_stereotype")
        return f"{record.values.get('attr_name') or ''} [{kind}]" + (f" «{stereotype}»" if stereotype else "")

    def by_name(records: list[Record]) -> list[Record]:
        return sorted(records, key=lambda r: (r.values.get("attr_name") or "", key_str(r.key)))

    lines: list[str] = []

    def element(obj: Record, depth: int) -> None:
        lines.append("  " * depth + label(obj))
        for child in by_name(in_element.get(obj.key, [])):
            element(child, depth + 1)

    def package_(pkg: Record, depth: int) -> None:
        for child in by_name(sub.get(pkg.key, [])):
            lines.append("  " * depth + label(child))
            package_(child, depth + 1)
        for obj in by_name(in_package.get(pkg.key, [])):
            element(obj, depth)

    for root in _roots(session, package):
        record = working.resolve(root)
        if record is None:
            raise NotFoundError(f"package {key_str(root.key)} is not in the model (deleted?)")
        lines.append(qualified_name(working, root))
        package_(record, 1)
    return "\n".join(lines)


def _has_stereotype(session, record: Record, stereotype: str) -> bool:
    return any(stereotype in (name, fq) for name, fq in stereotype_names(session, _subject(session, record)))


def search(session, text: str, stereotype: str | None = None, type: str | None = None) -> list[dict]:
    """Elements and packages in the focus whose name, alias or notes contain ``text``, ignoring case."""
    needle = text.casefold()
    packages = _packages(session, _roots(session, None))
    rows = []
    for obj in session.working.records("t_object"):
        package_ref = obj.values.get("attr_package_id")
        if not isinstance(package_ref, Ref) or package_ref.key not in packages:
            continue
        if type is not None and obj.values.get("attr_object_type") != type:
            continue
        haystack = [obj.values.get(c) for c in ("attr_name", "attr_alias", "attr_note")]
        if not any(needle in value.casefold() for value in haystack if isinstance(value, str)):
            continue
        if stereotype is not None and not _has_stereotype(session, obj, stereotype):
            continue
        rows.append(_summary(session, obj))
    return _sorted(rows)


def _end_key(session, identifier: str) -> Key:
    record = session.working.resolve(session.find(identifier, kinds=("element", "package")))
    return package_twin(session, record).key if record.table == "t_package" else record.key


def find_connectors(
    session,
    source: str | None = None,
    target: str | None = None,
    type: str | None = None,
    stereotype: str | None = None,
) -> list[dict]:
    """Connectors matching every given filter: end identifiers, connector type and stereotype."""
    ends = {
        column: _end_key(session, identifier)
        for column, identifier in (("attr_start_object_id", source), ("attr_end_object_id", target))
        if identifier is not None
    }
    rows = []
    for conn in session.working.records("t_connector"):
        values = conn.values
        if any(values.get(column) != Ref("t_object", key) for column, key in ends.items()):
            continue
        if type is not None and values.get("attr_connector_type") != type:
            continue
        if stereotype is not None and not _has_stereotype(session, conn, stereotype):
            continue
        row = _summary(session, conn)
        row["source"] = _plain(session, values.get("attr_start_object_id"))
        row["target"] = _plain(session, values.get("attr_end_object_id"))
        rows.append(row)
    return _sorted(rows)


#: Type names that need no model element: IDL and catalogue primitives.
PRIMITIVES = frozenset(
    {
        "string", "wstring", "boolean", "char", "octet", "short", "long", "long long",
        "unsigned short", "unsigned long", "unsigned long long", "float", "double",
        "int8", "uint8", "int16", "uint16", "int32", "uint32", "int64", "uint64",
        # EA's built-in data types, as EA writes them
        "int", "integer", "unsigned", "bool", "byte", "date", "datetime", "decimal", "void",
        "String", "Boolean", "Integer", "Real", "UnlimitedNatural",
    }
)  # fmt: skip


def _type_element(session, attribute: Record, owner: Record | None, index=None) -> Record | None:
    """The element an attribute's type names: its classifier when set, else by name (own package, then unique)."""
    classifier = attribute.values.get("attr_classifier")
    if isinstance(classifier, Ref):
        found = session.working.resolve(classifier)
        if found is not None:
            return found
    return named_type_element(session, owner, attribute.values.get("attr_type"), index)


def named_type_element(session, owner: Record | None, name: str | None, index=None) -> Record | None:
    """The element a type name links to for an attribute of ``owner``: the first of that name in the owner's
    package, else the one element of that name in the model (None: no element, or several elsewhere)."""
    if not name:
        return None
    if index is not None:
        named = index.elements_by_name.get(name, [])
    else:
        named = [
            o
            for o in session.working.records("t_object")
            if o.values.get("attr_name") == name and not is_package_twin(o)
        ]
    package = owner.values.get("attr_package_id") if owner is not None else None
    local = [o for o in named if package is not None and o.values.get("attr_package_id") == package]
    if local:
        return local[0]
    return named[0] if len(named) == 1 else None


def type_target(session, attribute: Record, index=None) -> tuple[Record | None, str | None]:
    """The element an attribute's type resolves to, and why there is none: ``(element, None)`` or ``(None, reason)``.

    The one link rule: classifier first, else the name in the owner's package, else the one element of that name.
    """
    owner_ref = attribute.values.get("attr_object_id")
    owner = session.working.resolve(owner_ref) if isinstance(owner_ref, Ref) else None
    found = _type_element(session, attribute, owner, index)
    if found is not None:
        return found, None
    name = attribute.values.get("attr_type")
    if name is None or not str(name).strip() or name in PRIMITIVES:
        return None, f"type {name!r} is primitive: there is no element to link to"
    if index is not None:
        named = index.elements_by_name.get(name, [])
    else:
        named = [
            o
            for o in session.working.records("t_object")
            if o.values.get("attr_name") == name and not is_package_twin(o)
        ]
    if len(named) > 1:
        return None, f"type {name!r} is ambiguous: {len(named)} elements named {name!r}"
    return None, f"type {name!r} is not a model element"


def linked_association(session, attribute: Record, index=None) -> Record | None:
    """The Association from the attribute's owner to its type's element whose target role is the attribute's name.

    ``index`` (an ``eaedit.index.ReadIndex``) replaces the scans of the object and connector tables.
    """
    owner_ref = attribute.values.get("attr_object_id")
    target, _ = type_target(session, attribute, index)
    if target is None:
        return None
    end = Ref("t_object", target.key)
    candidates = index.connectors_by_end.get(end, []) if index is not None else session.working.records("t_connector")
    for conn in candidates:
        values = conn.values
        if (
            values.get("attr_connector_type") == "Association"
            and values.get("attr_start_object_id") == owner_ref
            and values.get("attr_end_object_id") == end
            and values.get("attr_destrole") == attribute.values.get("attr_name")
        ):
            return conn
    return None


def attribute_link(session, attribute: Record, index=None) -> str:
    """How an attribute's type is tied to the model: linked, unlinked, primitive or unknown.

    Linked means an Association from the owner to the type's element whose target role is the attribute's name.
    """
    type_name = attribute.values.get("attr_type")
    if type_name is None or not str(type_name).strip():
        return "primitive"  # an untyped attribute, such as an enumeration literal: shown blank, never red
    if type_target(session, attribute, index)[0] is not None:
        return "linked" if linked_association(session, attribute, index) is not None else "unlinked"
    if attribute.values.get("attr_type") in PRIMITIVES:
        return "primitive"
    return "unknown"
