"""EA-shaped XMI fragments for new objects, built from record values (probe 4's after export).

Each builder inverts the reader's column mapping for one copy of an object: the UML fragment or the
EXT element of EA's extension. It returns unindented text: one element per line, nested lines indented
with one tab per level relative to the fragment's root, ``\\n``-separated and with no trailing newline,
as ``edits.insert_child`` takes it. Attributes are in EA's order and escaped with ``encode_attr``. A
column that is None is not written (EA leaves an empty value out); the reader then reads it as None.

Builders take record values (``Record.values``: column to ``.qea`` value) and, explicitly, what is not
in those records: row ids (``ea_localid``), literal counters, an end's element values, a package's name,
and the child fragments (tags, attributes, links) to nest. A value no observed export has written raises
``ValueError`` naming it, for the caller to refuse the change.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from eacore.records import Ref
from eacore.xmi.codec import encode_attr, note_to_xmi
from eacore.xmi.diagrams import diagram_style1
from eacore.xmi.forms import FORMS, TAG_NOTES
from eacore.xmi.index import literal_id, xmi_id

Values = Mapping[str, Any]

_EXT_TYPES = {
    "Class": "uml:Class",
    "Enumeration": "uml:Enumeration",
    "Requirement": "uml:Requirement",
    "Package": "uml:Package",
    "Note": "uml:Note",
}
#: ``style/@appearance`` keys in EA's order; None for the swimlane keys, which are no t_object column
_APPEARANCE = (
    ("BackColor", "attr_backcolor"),
    ("BorderColor", "attr_bordercolor"),
    ("BorderWidth", "attr_borderwidth"),
    ("FontColor", "attr_fontcolor"),
    ("VSwimLanes", None),
    ("HSwimLanes", None),
    ("BorderStyle", "attr_borderstyle"),
)
#: the classifier flags EA writes in an element's EXT ``properties``, by object type (probe 4: none for a Package or
#: a Requirement, no ``isActive`` for an Enumeration)
_CLASSIFIER_FLAGS = {
    "Class": (
        ("isRoot", "attr_isroot"),
        ("isLeaf", "attr_isleaf"),
        ("isAbstract", "attr_abstract"),
        ("isActive", "attr_isactive"),
    ),
    "Enumeration": (("isRoot", "attr_isroot"), ("isLeaf", "attr_isleaf"), ("isAbstract", "attr_abstract")),
}
_CHANGEABILITY = {0: "changeable", 1: "frozen"}
_AGGREGATION = {0: "none", 1: "shared", 2: "composite"}
_SIGNS = {"Public": "+", "Private": "-", "Protected": "#", "Package": "~"}
_XREF_FIELDS = (
    ("XID", "attr_xrefid"),
    ("NAM", "attr_name"),
    ("TYP", "attr_type"),
    ("VIS", "attr_visibility"),
    ("PAR", "attr_partition"),
    ("DES", "attr_description"),
    ("CLT", "attr_client"),
    ("SUP", "attr_supplier"),
)
#: connector types whose EXT connector has a ``parameterSubstitutions`` element (probe 4)
_PARAMETER_SUBSTITUTIONS = frozenset({"Association", "Generalization"})
#: the UML primitive EA generalizes each Java primitive to (probe 4); other types have no generalization
_PRIMITIVE_GENERALS = {
    "int": "Integer",
    "boolean": "Boolean",
    "double": "UnlimitedNatural",
    "float": "UnlimitedNatural",
    "long": "UnlimitedNatural",
}
_UML = "http://schema.omg.org/spec/UML/2.1/"


# Generic shape


def _element(name: str, attrs: Iterable[tuple[str, Any]], encoding: str, children: Sequence[str] = ()) -> str:
    """``<name a="v" …/>``, or with ``children`` (fragments) one tab deeper and a closing tag."""
    text = "".join(f' {key}="{encode_attr(str(value), encoding)}"' for key, value in attrs if value is not None)
    if not children:
        return f"<{name}{text}/>"
    body = "\n".join("\t" + line for fragment in children for line in fragment.split("\n"))
    return f"<{name}{text}>\n{body}\n</{name}>"


def _flag(value: Any) -> str | None:
    """A .qea flag (0/1, or '0'/'1' text) as XMI ``true``/``false``."""
    return None if value is None else ("true" if int(value) else "false")


def _digits(value: Any) -> str | None:
    return None if value is None else str(int(value))


def _visibility(scope: Any) -> str | None:
    """The .qea scope (``Public``) as UML visibility (``public``)."""
    return None if scope is None else str(scope).lower()


def _note(value: Any) -> str | None:
    return None if value is None else note_to_xmi(value)


def _id(ref: Any) -> str | None:
    """The ``EAID_`` id of a ``Ref`` to a t_object (None for no ref, or 0 as the .qea's "none")."""
    return xmi_id(ref.key) if isinstance(ref, Ref) else None


def _package_id(ref: Any) -> str | None:
    return xmi_id(ref.key, package=True) if isinstance(ref, Ref) else None


def _value_child(name: str, attr: str, value: Any, encoding: str) -> str:
    return _element(name, [(attr, value)], encoding)


def _list(name: str, children: Sequence[str], encoding: str) -> str:
    return _element(name, [], encoding, children)


def _xrefs(rows: Sequence[Values], encoding: str) -> str:
    return _element("xrefs", [("value", xrefs_value(rows) if rows else None)], encoding)


def xrefs_value(rows: Sequence[Values]) -> str:
    """The ``xrefs/@value`` text (decoded) of ``t_xref`` rows: the inverse of the reader's ``read_xrefs``."""
    return "".join(
        "$XREFPROP="
        + "".join(f"${name}={row[column]}${name};" for name, column in _XREF_FIELDS if row.get(column) is not None)
        + "$ENDXREF;"
        for row in rows
    )


def _literal(name: str, xmi_type: str, number: int, guid: str, value: str, encoding: str, end: bool = False) -> str:
    attrs = [("xmi:type", xmi_type), ("xmi:id", literal_id(number, guid, connector_end=end)), ("value", value)]
    return _element(name, attrs, encoding)


def _bounds(
    texts: tuple[str, str, str] | None, numbers: Sequence[int], guid: str, encoding: str, end: bool = False
) -> list[str]:
    """``lowerValue`` and ``upperValue`` literals from (lower, upper, upper's xmi:type) texts; none for None."""
    if texts is None:
        return []
    if len(numbers) < 2:
        raise ValueError("two literal ids are needed for the bounds")
    lower, upper, upper_type = texts
    return [
        _literal("lowerValue", "uml:LiteralInteger", numbers[0], guid, lower, encoding, end),
        _literal("upperValue", upper_type, numbers[1], guid, upper, encoding, end),
    ]


def _card(card: Any) -> tuple[str, str, str] | None:
    """A multiplicity's UML bound texts (``*`` is -1 in a LiteralUnlimitedNatural); None for none."""
    if card is None:
        return None
    return (
        FORMS["card_lower"].write(card, None),
        FORMS["card_upper"].write(card, None),
        FORMS["card_upper_type"].write(card, None),
    )


# UML fragments


def uml_class(values: Values, kind: str, *, children: Sequence[str] = (), encoding: str) -> str:
    """An element's UML ``packagedElement`` of xmi:type ``kind`` (``uml:Class``; a Requirement is one too,
    ``uml:Enumeration``), with ``children`` (attributes, generalizations) nested.

    not written: every column but GUID, name, scope and abstract (they are in the EXT element)."""
    attrs = [
        ("xmi:type", kind),
        ("xmi:id", xmi_id(values["attr_ea_guid"])),
        ("name", values.get("attr_name")),
        ("visibility", _visibility(values.get("attr_scope"))),
        ("isAbstract", "true" if str(values.get("attr_abstract")) == "1" else None),
    ]
    return _element("packagedElement", attrs, encoding, children)


def uml_comment(values: Values, *, children: Sequence[str] = (), encoding: str) -> str:
    """A Note's UML ``ownedComment`` (F20, D11): its text as ``body``, with ``children`` (an ``annotatedElement`` per
    NoteLink) nested.

    not written: every column but GUID and the note (they are in the EXT element)."""
    attrs = [
        ("xmi:type", "uml:Comment"),
        ("xmi:id", xmi_id(values["attr_ea_guid"])),
        ("body", _note(values.get("attr_note"))),
    ]
    return _element("ownedComment", attrs, encoding, children)


def uml_package(values: Values, *, children: Sequence[str] = (), encoding: str) -> str:
    """A package's UML ``packagedElement`` from its t_package values (or its t_object's), with ``children``.

    not written: every column but GUID and name (they are in the EXT element)."""
    attrs = [
        ("xmi:type", "uml:Package"),
        ("xmi:id", xmi_id(values["attr_ea_guid"], package=True)),
        ("name", values.get("attr_name")),
        ("visibility", "public"),
    ]
    return _element("packagedElement", attrs, encoding, children)


def uml_attribute(values: Values, type_ref: str | None, literal_ids: Sequence[int], *, encoding: str) -> str:
    """An attribute's UML ``ownedAttribute`` (an enumeration literal's too, with no type).

    ``type_ref`` is the type's idref (``EAID_…`` for an element, which EA writes first; ``EAJava_<type>``
    for a primitive, written last; None for none). ``literal_ids`` are the ``EAID_LI`` counters of the
    lowerValue and upperValue, and of the defaultValue when the attribute has a default.

    not written: attr_object_id (placement), attr_classifier (``type_ref``), attr_type (``type_ref`` and EXT
    properties), and the EXT element's other columns."""
    guid = values["attr_ea_guid"]
    attrs = [
        ("xmi:type", "uml:Property"),
        ("xmi:id", xmi_id(guid)),
        ("name", values.get("attr_name")),
        ("visibility", _visibility(values.get("attr_scope"))),
        ("isStatic", _flag(values.get("attr_isstatic"))),
        ("isReadOnly", _flag(values.get("attr_const"))),
        ("isDerived", _flag(values.get("attr_derived"))),
        ("isOrdered", _flag(values.get("attr_isordered"))),
        (
            "isUnique",
            None if values.get("attr_allowduplicates") is None else _flag(1 - int(values["attr_allowduplicates"])),
        ),
        ("isDerivedUnion", "false"),
    ]
    lower, upper = values.get("attr_lowerbound"), values.get("attr_upperbound")
    bounds = None
    if lower is not None and upper is not None:
        bounds = (
            FORMS["bound_lower"].write(lower, None),
            FORMS["bound_upper"].write(upper, None),
            FORMS["bound_upper_type"].write(upper, None),
        )
    children = _bounds(bounds, literal_ids, guid, encoding)
    default = values.get("attr_default")
    if default not in (None, ""):  # an empty default is no default
        if len(literal_ids) < 3:
            raise ValueError("a third literal id is needed for the default")
        # probe 5 S2: EA writes a LiteralInteger for an integer (negative too), a LiteralString for any other text
        text = str(default)
        if re.fullmatch(r"[+-]?[0-9]+", text) and not re.fullmatch(r"0|-?[1-9][0-9]*", text):
            raise ValueError(f"default {text!r}: how EA writes an integer with a sign or leading zero is not observed")
        kind = "uml:LiteralInteger" if re.fullmatch(r"-?[0-9]+", text) else "uml:LiteralString"
        children.append(_literal("defaultValue", kind, literal_ids[2], guid, text, encoding))
    if type_ref is not None:
        type_ = _value_child("type", "xmi:idref", type_ref, encoding)
        children = [type_, *children] if type_ref.startswith("EAID_") else [*children, type_]
    return _element("ownedAttribute", attrs, encoding, children)


def _end_readonly(changeable: Any) -> str:
    # probe 4: an end with no changeability is read-only in UML, "none" is not
    if changeable is None:
        return "true"
    if changeable == "none":
        return "false"
    raise ValueError(f"the UML end of changeability {changeable!r} is not evidenced")


_END_SIDES = (("dst", "attr_dest", "attr_end_object_id"), ("src", "attr_source", "attr_start_object_id"))


def _association_end(values: Values, side: str, literal_ids: Sequence[int], tag: str, encoding: str) -> str:
    """One end's UML ``Property``: an ``ownedEnd`` of the association, or (navigable) an ``ownedAttribute`` of
    the class at the other end. EA ids it ``EAID_src``/``EAID_dst`` + the connector id less its first two hex
    digits (R2)."""
    prefix, column = next((p, c) for s, p, c in _END_SIDES if s == side)
    guid = values["attr_ea_guid"]
    own = xmi_id(guid)
    aggregate = values.get(prefix + "isaggregate") or 0
    if aggregate:
        raise ValueError(f"the UML form of an aggregate {side} end is not evidenced")
    attrs = [
        ("xmi:type", "uml:Property"),
        ("xmi:id", f"EAID_{side}{own[7:]}"),
        ("name", values.get(prefix + "role")),
        ("visibility", _visibility(values.get(prefix + "access"))),
        ("association", own),
        ("isStatic", "false"),
        ("isReadOnly", _end_readonly(values.get(prefix + "changeable"))),
        ("isDerived", "false"),
        ("isOrdered", _flag(values.get(prefix + "isordered") or 0)),
        ("isUnique", "true"),
        ("isDerivedUnion", "false"),
        ("aggregation", _AGGREGATION[aggregate]),
    ]
    children = [_value_child("type", "xmi:idref", _id(values.get(column)), encoding)]
    children += _bounds(_card(values.get(prefix + "card")), literal_ids, guid, encoding, True)
    return _element(tag, attrs, encoding, children)


def uml_association(values: Values, ends: Mapping[str, Sequence[int]], *, encoding: str) -> str:
    """An association's UML ``packagedElement``: per end, target (``dst``) first, a ``memberEnd`` and, unless the
    end is navigable, its ``ownedEnd``. ``ends`` gives the ``EAID_LI`` counters of each end's lowerValue and
    upperValue, by ``src``/``dst``; an end without a multiplicity has none.

    A navigable target end is written by ``uml_navigable_end`` into the source class instead (EA's form in every
    fixture). not written: the EXT connector's columns. A navigable source end and an aggregate end are not
    evidenced and raise."""
    if values.get("attr_sourceisnavigable"):
        raise ValueError("the UML form of a navigable src end is not evidenced")
    own = xmi_id(values["attr_ea_guid"])
    children: list[str] = []
    for side, prefix, _ in _END_SIDES:
        children.append(_value_child("memberEnd", "xmi:idref", f"EAID_{side}{own[7:]}", encoding))
        if not values.get(prefix + "isnavigable"):
            children.append(_association_end(values, side, ends.get(side, ()), "ownedEnd", encoding))
    attrs = [
        ("xmi:type", "uml:Association"),
        ("xmi:id", own),
        ("name", values.get("attr_name")),
        ("visibility", "public"),
    ]
    return _element("packagedElement", attrs, encoding, children)


def uml_navigable_end(values: Values, literal_ids: Sequence[int], *, encoding: str) -> str:
    """A navigable target end: an ``ownedAttribute`` (with ``association=``) of the source class, typed by the
    target. ``literal_ids`` are its bounds' ``EAID_LI`` counters. No fixture has a navigable end with a
    multiplicity: its bounds follow the ``ownedEnd``'s (type first)."""
    if not values.get("attr_destisnavigable"):
        raise ValueError("the dst end is not navigable: it is an ownedEnd of the association")
    return _association_end(values, "dst", literal_ids, "ownedAttribute", encoding)


def uml_generalization(values: Values, *, substitutable: str = "true", encoding: str) -> str:
    """A generalization's UML ``generalization`` (a child of the source class). ``isSubstitutable`` is no
    column; EA wrote ``true`` for a new one.

    not written: the EXT connector's columns."""
    attrs = [
        ("xmi:type", "uml:Generalization"),
        ("xmi:id", xmi_id(values["attr_ea_guid"])),
        ("general", _id(values.get("attr_end_object_id"))),
        ("isSubstitutable", substitutable),
    ]
    return _element("generalization", attrs, encoding)


def uml_dependency(values: Values, *, encoding: str) -> str:
    """A dependency's UML ``packagedElement`` (in the source's package).

    not written: the EXT connector's columns."""
    attrs = [
        ("xmi:type", "uml:Dependency"),
        ("xmi:id", xmi_id(values["attr_ea_guid"])),
        ("name", values.get("attr_name")),
        ("visibility", "public"),
        ("supplier", _id(values.get("attr_end_object_id"))),
        ("client", _id(values.get("attr_start_object_id"))),
    ]
    return _element("packagedElement", attrs, encoding)


def annotated_element(values: Values, *, note: Ref, encoding: str) -> str:
    """A NoteLink's ``annotatedElement`` in ``note``'s ``ownedComment``: the link's other end."""
    start, end = values.get("attr_start_object_id"), values.get("attr_end_object_id")
    other = end if start == note else start
    return _value_child("annotatedElement", "xmi:idref", _id(other), encoding)


# EA's extension


def ext_element(
    object_values: Values,
    package_values: Values | None = None,
    *,
    localid: int,
    package_name: str | None,
    tags: Sequence[str] = (),
    xrefs: Sequence[Values] = (),
    attributes: Sequence[str] = (),
    links: Sequence[str] = (),
    swimlanes: tuple[int, int] = (1, 1),
    encoding: str,
) -> str:
    """An element's EXT ``element``; a package's from its t_object and t_package values. ``localid`` is
    its ``ea_localid`` (a package's Package_ID), ``package_name`` the name of the package it is in,
    ``tags``, ``attributes`` and ``links`` the child fragments and ``xrefs`` its t_xref rows.
    ``swimlanes`` are the appearance's VSwimLanes and HSwimLanes, which are no t_object column.

    not written: attr_pdata1 of a package (its ea_eleType says it), attr_pdata1 of a Requirement (it
    mirrors attr_status), a Part's attr_pdata1 and a Note's attr_pdata4 (no supported kind has them),
    t_package attr_ea_guid, attr_name, attr_parent_id and attr_notes (the t_object row's copies), and the
    classifier flags EA does not write for the object type (``_CLASSIFIER_FLAGS``)."""
    values = object_values
    object_type = values.get("attr_object_type")
    if object_type not in _EXT_TYPES:
        raise ValueError(f"the EXT element of a {object_type} is not evidenced")
    guid = values["attr_ea_guid"]
    package = package_values is not None
    parent = _package_id(values.get("attr_package_id"))
    if package:
        model = [("package2", xmi_id(guid)), ("package", parent)]
    else:
        model = [("package", parent), ("owner", _id(values.get("attr_parentid")))]
    model += [
        ("tpos", values.get("attr_tpos")),
        ("ea_localid", localid),
        ("ea_eleType", "package" if package else "element"),
    ]
    properties = [
        ("documentation", _note(values.get("attr_note"))),
        ("isSpecification", _flag(values.get("attr_isspec"))),
        ("sType", object_type),
        ("nType", values.get("attr_ntype")),
        ("genlinks", values.get("attr_genlinks")),
        ("alias", values.get("attr_alias")),
        ("scope", _visibility(values.get("attr_scope"))),
        ("stereotype", values.get("attr_stereotype")),
    ]
    # EA writes the classifier flags of a Class, an Enumeration's without isActive, and none for a Package or a
    # Requirement (probe 4), whatever its .qea holds
    flags = _CLASSIFIER_FLAGS.get(object_type, ())
    properties += [(name, _flag(values.get(column))) for name, column in flags]
    requirement = object_type == "Requirement"
    project = [
        ("author", values.get("attr_author")),
        ("version", values.get("attr_version")),
        ("phase", values.get("attr_phase")),
        ("created", values.get("attr_createddate")),
        ("modified", values.get("attr_modifieddate")),
        ("complexity", values.get("attr_complexity")),
        ("status", values.get("attr_status")),
        ("difficulty", values.get("attr_pdata3") if requirement else None),
        ("priority", values.get("attr_pdata2") if requirement else None),
    ]
    appearance = "".join(
        f"{key}={value};"
        for key, column in _APPEARANCE
        if (value := swimlanes[key == "HSwimLanes"] if column is None else values.get(column)) is not None
    )
    children = [
        _element("model", model, encoding),
        _element("properties", properties, encoding),
        _element("project", project, encoding),
        _value_child("code", "gentype", values.get("attr_gentype"), encoding),
        _element("style", [("appearance", appearance or None), ("styleex", values.get("attr_styleex"))], encoding),
        _list("tags", tags, encoding),
        _xrefs(xrefs, encoding),
        _element(
            "extendedProperties", [("tagged", values.get("attr_tagged")), ("package_name", package_name)], encoding
        ),
    ]
    if package_values is not None:
        p = package_values
        children += [
            _element("packageproperties", [("version", p.get("attr_version")), ("tpos", p.get("attr_tpos"))], encoding),
            "<paths/>",
            _element(
                "times",
                [
                    ("created", p.get("attr_createddate")),
                    ("modified", p.get("attr_modifieddate")),
                    ("lastloaddate", p.get("attr_lastloaddate")),
                    ("lastsavedate", p.get("attr_lastsavedate")),
                ],
                encoding,
            ),
            _element(
                "flags",
                [
                    ("iscontrolled", _digits(p.get("attr_iscontrolled"))),
                    ("isprotected", _digits(p.get("attr_protected"))),
                    ("batchsave", _digits(p.get("attr_batchsave"))),
                    ("batchload", _digits(p.get("attr_batchload"))),
                    ("usedtd", _digits(p.get("attr_usedtd"))),
                    ("logxml", _digits(p.get("attr_logxml"))),
                    ("packageFlags", p.get("attr_packageflags")),
                ],
                encoding,
            ),
        ]
    if attributes:
        children.append(_list("attributes", attributes, encoding))
    if links:
        children.append(_list("links", links, encoding))
    attrs = [
        ("xmi:idref", xmi_id(guid, package=package)),
        ("xmi:type", _EXT_TYPES[object_type]),
        ("name", values.get("attr_name")),
        ("scope", _visibility(values.get("attr_scope"))),
    ]
    return _element("element", attrs, encoding, children)


def ext_attribute(
    values: Values, localid: int, *, tags: Sequence[str] = (), xrefs: Sequence[Values] = (), encoding: str
) -> str:
    """An attribute's EXT ``attribute``; ``localid`` is its ``ea_localid`` (the attribute's ID).

    not written: attr_object_id (placement), attr_classifier (the UML type)."""
    changeability = values.get("attr_const")
    properties = [
        ("type", values.get("attr_type")),
        ("derived", values.get("attr_derived")),
        ("precision", values.get("attr_precision")),
        ("collection", _flag(values.get("attr_iscollection"))),
        ("length", values.get("attr_length")),
        ("static", _digits(values.get("attr_isstatic"))),
        ("duplicates", _digits(values.get("attr_allowduplicates"))),
        ("changeability", None if changeability is None else _CHANGEABILITY[int(changeability)]),
    ]
    children = [
        _value_child("initial", "body", values.get("attr_default"), encoding),
        _value_child("documentation", "value", _note(values.get("attr_notes")), encoding),
        _element("model", [("ea_localid", localid), ("ea_guid", values["attr_ea_guid"])], encoding),
        _element("properties", properties, encoding),
        _element(
            "coords",
            [("ordered", _digits(values.get("attr_isordered"))), ("scale", values.get("attr_scale"))],
            encoding,
        ),
        _element(
            "containment",
            [("containment", values.get("attr_containment")), ("position", values.get("attr_pos"))],
            encoding,
        ),
        _value_child("stereotype", "stereotype", values.get("attr_stereotype"), encoding),
        _element(
            "bounds", [("lower", values.get("attr_lowerbound")), ("upper", values.get("attr_upperbound"))], encoding
        ),
        "<options/>",
        _value_child("style", "value", values.get("attr_style"), encoding),
        _value_child("styleex", "value", values.get("attr_styleex"), encoding),
        _list("tags", tags, encoding),
        _xrefs(xrefs, encoding),
    ]
    attrs = [
        ("xmi:idref", xmi_id(values["attr_ea_guid"])),
        ("name", values.get("attr_name")),
        ("scope", values.get("attr_scope")),
    ]
    return _element("attribute", attrs, encoding, children)


def _role_label(access: Any, role: Any) -> str | None:
    return None if role is None else _SIGNS.get(access, "") + str(role)


def top_end_label(values: Values) -> str | None:
    """A connector's ``labels/@rt``: its attr_top_end_label, else (EA's export of its own new association) the
    target role with its visibility sign. The reader reads it back as attr_top_end_label."""
    label = values.get("attr_top_end_label")
    return label if label is not None else _role_label(values.get("attr_destaccess"), values.get("attr_destrole"))


def _connector_end(name: str, values: Values, prefix: str, element: Values, localid: int, encoding: str) -> str:
    aggregate = values.get(prefix + "isaggregate")
    children = [
        _element(
            "model",
            [("ea_localid", localid), ("type", element.get("attr_object_type")), ("name", element.get("attr_name"))],
            encoding,
        ),
        _element(
            "role",
            [
                ("name", values.get(prefix + "role")),
                ("visibility", values.get(prefix + "access")),
                ("targetScope", values.get(prefix + "ts")),
            ],
            encoding,
        ),
        _element(
            "type",
            [
                ("multiplicity", values.get(prefix + "card")),
                ("aggregation", None if aggregate is None else _AGGREGATION[int(aggregate)]),
                ("containment", values.get(prefix + "containment")),
            ],
            encoding,
        ),
        _value_child("constraints", "qualifier", values.get(prefix + "qualifier"), encoding),
        _element(
            "modifiers",
            [
                ("isOrdered", _flag(values.get(prefix + "isordered"))),
                ("changeable", values.get(prefix + "changeable")),
                ("isNavigable", _flag(values.get(prefix + "isnavigable"))),
            ],
            encoding,
        ),
        _value_child("style", "value", values.get(prefix + "style"), encoding),
        _value_child("documentation", "value", _note(values.get(prefix + "rolenote")), encoding),
        "<xrefs/>",
        "<tags/>",
    ]
    return _element(
        name,
        [("xmi:idref", _id(values.get("attr_start_object_id" if prefix == "attr_source" else "attr_end_object_id")))],
        encoding,
        children,
    )


def ext_connector(
    values: Values,
    source_values: Values,
    target_values: Values,
    localid: int,
    *,
    end_localids: tuple[int, int],
    tags: Sequence[str] = (),
    xrefs: Sequence[Values] = (),
    linewidth: int = 0,
    encoding: str,
) -> str:
    """A connector's EXT ``connector``. ``source_values`` and ``target_values`` are its end elements'
    t_object values (each end names its element's type and name), ``end_localids`` their ``ea_localid``s.
    ``linewidth`` is no t_connector column; EA wrote 0. The ``labels`` are derived: the roles with their
    visibility sign, the multiplicities, the name, the stereotype as «name», and ``top_end_label`` as ``rt``.

    not written: attr_diagramid, a sequence message's attr_ptstartx/y and attr_ptendx/y (no supported kind
    has them)."""
    stereotype = values.get("attr_stereotype")
    connector_type = values.get("attr_connector_type")
    labels = [
        ("lb", values.get("attr_sourcecard")),
        ("lt", _role_label(values.get("attr_sourceaccess"), values.get("attr_sourcerole"))),
        ("mb", None if stereotype is None else f"«{stereotype}»"),
        ("mt", values.get("attr_name")),
        ("rb", values.get("attr_destcard")),
        ("rt", top_end_label(values)),
    ]
    modifiers = [("isRoot", _flag(values.get("attr_isroot"))), ("isLeaf", _flag(values.get("attr_isleaf")))]
    extended = [
        ("conditional", values.get("attr_btm_mid_label")),
        ("stateflags", values.get("attr_stateflags")),
        ("virtualInheritance", values.get("attr_virtualinheritance")),
        *((f"privatedata{n}", values.get(f"attr_pdata{n}")) for n in range(1, 6)),
    ]
    appearance = [
        ("linemode", values.get("attr_routestyle")),
        ("linecolor", values.get("attr_linecolor")),
        ("linewidth", linewidth),
        ("seqno", values.get("attr_seqno")),
        ("headStyle", values.get("attr_headstyle")),
        ("lineStyle", values.get("attr_linestyle")),
    ]
    children = [
        _connector_end("source", values, "attr_source", source_values, end_localids[0], encoding),
        _connector_end("target", values, "attr_dest", target_values, end_localids[1], encoding),
        _element("model", [("ea_localid", localid)], encoding),
        _element(
            "properties",
            [
                ("ea_type", connector_type),
                ("stereotype", stereotype),
                ("direction", values.get("attr_direction")),
                # not observed with a subtype: after direction is a guess
                ("subtype", values.get("attr_subtype")),
            ],
            encoding,
        ),
    ]
    if any(value is not None for _, value in modifiers):
        children.append(_element("modifiers", modifiers, encoding))
    if connector_type in _PARAMETER_SUBSTITUTIONS:
        children.append("<parameterSubstitutions/>")
    children += [
        _value_child("documentation", "value", _note(values.get("attr_notes")), encoding),
        _element("appearance", appearance, encoding),
        _element("labels", labels, encoding),
        _element("extendedProperties", extended, encoding),
        _value_child("style", "value", values.get("attr_styleex"), encoding),
        _xrefs(xrefs, encoding),
        _list("tags", tags, encoding),
    ]
    attrs = [("xmi:idref", xmi_id(values["attr_ea_guid"])), ("name", values.get("attr_name"))]
    return _element("connector", attrs, encoding, children)


def links_entry(values: Values, *, encoding: str) -> str:
    """The ``links`` entry (in both end elements' EXT ``element``) of a connector."""
    attrs = [
        ("xmi:id", xmi_id(values["attr_ea_guid"])),
        ("start", _id(values.get("attr_start_object_id"))),
        ("end", _id(values.get("attr_end_object_id"))),
    ]
    return _element(values["attr_connector_type"], attrs, encoding)


_TAG_OWNERS = {
    "t_objectproperties": "attr_object_id",
    "t_attributetag": "attr_elementid",
    "t_connectortag": "attr_elementid",
}


def ext_tag(table: str, values: Values, *, encoding: str) -> str:
    """A tagged value's EXT ``tags/tag``: ``value#NOTES#notes`` in ``@value`` (an attribute tag's notes in
    ``@notes``), and for an element tag its owner as ``modelElement``. An empty value is not written.

    not written: the owner of an attribute or connector tag (placement)."""
    if table not in _TAG_OWNERS:
        raise ValueError(f"{table} is not a tag table")
    value, notes = values.get("attr_value") or "", _note(values.get("attr_notes"))
    if TAG_NOTES in value:
        raise ValueError(f"a tag value cannot contain {TAG_NOTES!r}")
    attribute = table == "t_attributetag"
    text = value if attribute or notes is None else f"{value}{TAG_NOTES}{notes}"
    attrs = [
        ("xmi:id", xmi_id(values["attr_ea_guid"])),
        ("name", values.get("attr_property")),
        ("value", text or None),
        ("notes", notes if attribute else None),
        ("modelElement", _id(values.get("attr_object_id")) if table == "t_objectproperties" else None),
    ]
    return _element("tag", attrs, encoding)


def app(prefix: str, name: str, meta: str, owner_id: str, attrs: Mapping[str, str], *, encoding: str) -> str:
    """A profile application ``<prefix:name base_meta="owner_id" …attrs/>`` (in uml:Model)."""
    return _element(f"{prefix}:{name}", [(f"base_{meta}", owner_id), *attrs.items()], encoding)


def profile_stereotype(name: str, meta: str, *, tag: bool = False, encoding: str) -> str:
    """thecustomprofile's ``uml:Stereotype`` for ``name`` on base ``meta`` and its ``uml:Extension`` (two
    sibling elements). A tag's stereotype has a String property of its own name too (F6)."""
    base = f"{name}-base_{meta}"
    extension, end = f"{meta}_{name}", f"extension_{name}"
    properties = [
        _element(
            "ownedAttribute",
            [("xmi:type", "uml:Property"), ("xmi:id", base), ("name", f"base_{meta}"), ("association", extension)],
            encoding,
            [_value_child("type", "href", _UML + meta, encoding)],
        )
    ]
    if tag:
        attrs = [("xmi:type", "uml:Property"), ("xmi:id", f"{name}-{name}"), ("name", name)]
        properties.append(
            _element("ownedAttribute", attrs, encoding, [_value_child("type", "href", _UML + "String", encoding)])
        )
    stereotype = _element(
        "packagedElement", [("xmi:type", "uml:Stereotype"), ("xmi:id", name), ("name", name)], encoding, properties
    )
    member = f"{end} {base}"
    owned_end = [
        ("xmi:type", "uml:ExtensionEnd"),
        ("xmi:id", end),
        ("name", end),
        ("type", name),
        ("isComposite", "true"),
        ("lower", "0"),
        ("upper", "1"),
        ("memberEnd", member),
    ]
    attrs = [("xmi:type", "uml:Extension"), ("xmi:id", extension), ("name", f"A_{extension}"), ("memberEnd", member)]
    return stereotype + "\n" + _element("packagedElement", attrs, encoding, [_element("ownedEnd", owned_end, encoding)])


def primitive(name: str, *, general: str | None = None, encoding: str) -> str:
    """The ``uml:PrimitiveType`` ``EAJava_<name>`` of a new primitive type name, generalized to the UML
    primitive ``general`` (by default the one EA used for that Java type, none for another name)."""
    general = general or _PRIMITIVE_GENERALS.get(name)
    own = f"EAJava_{name}"
    children = []
    if general is not None:
        href = _value_child("general", "href", f"{_UML}uml.xml#{general}", encoding)
        children.append(
            _element(
                "generalization", [("xmi:type", "uml:Generalization"), ("xmi:id", f"{own}_General")], encoding, [href]
            )
        )
    attrs = [("xmi:type", "uml:PrimitiveType"), ("xmi:id", own), ("name", name), ("visibility", "public")]
    return _element("packagedElement", attrs, encoding, children)


# Diagrams (probe 5, D1-D3, D6)

#: the font EA's export appends to a diagram's ``swimlanes`` (the .qea Swimlanes column lacks it; every diagram of
#: the fixtures has this one)
SWIMLANE_FONT = (
    "SwimlaneFont=lfh:-10,lfw:0,lfi:0,lfu:0,lfs:0,lfface:Carlito,lfe:0,lfo:0,lfchar:1,lfop:0,lfcp:0,lfq:0,lfpf=0,"
    "lfWidth=0;"
)
#: the ``swimlanes`` EA writes for a diagram whose Swimlanes is NULL (one made through its API, probe 5)
DEFAULT_SWIMLANES = (
    "locked=false;orientation=0;width=0;inbar=false;names=false;color=-1;bold=false;fcol=0;tcol=-1;ofCol=-1;"
    "ufCol=-1;hl=1;ufh=0;hh=0;cls=0;bw=0;hli=0;bro=0;"
)
#: ``matrixitems/@value`` of every diagram in the fixtures
_MATRIX_ITEMS = "locked=false;matrixactive=false;swimlanesactive=true;kanbanactive=false;width=1;clrLine=0;"
#: a link's ``geometry`` and ``style`` before its values are written in (D3: NULL Geometry and Style)
_LINK_GEOMETRY = "SX=0;SY=0;EX=0;EY=0;Path=;"
_LINK_STYLE = ";Hidden=0;"


def ext_diagram(
    values: Values,
    *,
    owner_id: str,
    parent_id: str | None,
    localid: int,
    elements: Sequence[str] = (),
    encoding: str,
) -> str:
    """A diagram's EXT ``diagrams/diagram`` (D1, D6): ``model`` (``owner_id`` its package's ``EAPK_`` id, ``parent_id``
    an owning element's ``EAID_`` id, ``localid`` its Diagram_ID), ``properties``, ``project``, ``style1`` from its
    columns (``diagrams.diagram_style1``), ``style2`` (empty for a NULL StyleEx), ``swimlanes`` with EA's
    ``SwimlaneFont`` (``DEFAULT_SWIMLANES`` for a NULL Swimlanes), the empty ``matrixitems``, ``extendedProperties``
    and ``xrefs`` EA writes for a new diagram, and ``elements`` (object and link fragments) when there are any."""
    swimlanes = values.get("attr_swimlanes")
    if swimlanes is not None and "SwimlaneFont=" in swimlanes:
        raise ValueError(f"attr_swimlanes {swimlanes!r} holds SwimlaneFont=, which the export adds")
    model = [
        ("package", owner_id),
        ("localID", str(localid)),
        ("owner", owner_id),
        ("tpos", _digits(values.get("attr_tpos"))),
        ("parent", parent_id),
    ]
    properties = [
        ("name", values.get("attr_name")),
        ("type", values.get("attr_diagram_type")),
        ("documentation", _note(values.get("attr_notes"))),
    ]
    project = [
        ("author", values.get("attr_author")),
        ("version", values.get("attr_version")),
        ("created", values.get("attr_createddate")),
        ("modified", values.get("attr_modifieddate")),
    ]
    children = [
        _element("model", model, encoding),
        _element("properties", properties, encoding),
        _element("project", project, encoding),
        _value_child("style1", "value", diagram_style1(values), encoding),
        _value_child("style2", "value", values.get("attr_styleex"), encoding),
        _value_child("swimlanes", "value", (swimlanes or DEFAULT_SWIMLANES) + SWIMLANE_FONT, encoding),
        _value_child("matrixitems", "value", _MATRIX_ITEMS, encoding),
        _element("extendedProperties", [], encoding),
        _element("xrefs", [], encoding),
    ]
    if elements:
        children.append(_list("elements", elements, encoding))
    return _element("diagram", [("xmi:id", xmi_id(values["attr_ea_guid"]))], encoding, children)


def diagram_object(values: Values, subject_id: str, seqno: int, encoding: str) -> str:
    """A diagram object (D2): its rectangle (Top and Bottom positive), ``subject_id`` (the element's id), its dense
    ``seqno`` and its ObjectStyle."""
    rect = [values.get(c) for c in ("attr_rectleft", "attr_recttop", "attr_rectright", "attr_rectbottom")]
    if any(v is None or isinstance(v, bool) or not isinstance(v, int) for v in rect):
        raise ValueError(f"its rectangle {rect!r} is not four whole numbers")
    left, top, right, bottom = rect
    geometry = f"Left={left};Top={-top};Right={right};Bottom={-bottom};"
    attrs = [
        ("geometry", geometry),
        ("subject", subject_id),
        ("seqno", str(seqno)),
        ("style", values.get("attr_objectstyle")),
    ]
    return _element("element", attrs, encoding)


def diagram_link(values: Values, subject_id: str, encoding: str) -> str:
    """A diagram link (D3): ``geometry`` is Geometry (``SX=0;SY=0;EX=0;EY=0;`` when NULL) and ``Path=`` its bends
    (``;`` written ``$``), ``style`` is Style (``;`` when NULL) and ``Hidden=``. The link forms check the values."""
    geometry = _LINK_GEOMETRY
    if values.get("attr_geometry") is not None:
        geometry = FORMS["link_geometry"].write(values["attr_geometry"], geometry)
    geometry = FORMS["link_path"].write(values.get("attr_path"), geometry)
    style = FORMS["link_style"].write(values.get("attr_style"), _LINK_STYLE)
    style = FORMS["link_hidden"].write(values.get("attr_hidden") or 0, style)
    return _element("element", [("geometry", geometry), ("subject", subject_id), ("style", style)], encoding)
