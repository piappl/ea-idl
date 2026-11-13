"""Read an EA XMI 2.1 export into eacore records, plus where each editable value sits in the file.

Records are in ``.qea`` form (keys and column keys as in ``EA_TABLEMAP``, references as ``Ref``,
note newlines as ``\\r\\n``), so they compare directly with ``SqlBackend.load``. Only the columns
listed below are read; the rest of the file is never interpreted and so is preserved on write.

- ``t_package``: ``attr_ea_guid``, ``attr_name``, ``attr_parent_id``, ``attr_notes``.
- ``t_object`` (packages' own rows, elements, Notes): ``attr_ea_guid``, ``attr_name``,
  ``attr_object_type``, ``attr_package_id``, ``attr_parentid``, ``attr_stereotype``, ``attr_note``,
  ``attr_genlinks``, ``attr_abstract``, and ``attr_pdata1`` for packages.
- ``t_attribute``: ``attr_ea_guid``, ``attr_name``, ``attr_object_id``, ``attr_stereotype``, ``attr_notes``,
  ``attr_type``, ``attr_pos``, ``attr_lowerbound``, ``attr_upperbound``, ``attr_iscollection``,
  ``attr_isordered``, ``attr_isstatic``, ``attr_default``.
- ``t_connector``: ``attr_ea_guid``, ``attr_connector_type``, ``attr_start_object_id``,
  ``attr_end_object_id``, ``attr_stereotype``, ``attr_direction``, ``attr_subtype``, and per end
  (``source``/``dest``) ``access``, ``role``, ``containment``, ``isaggregate``, ``isordered``.
- ``t_xref``: every column EA writes in an ``xrefs/@value`` (``$XREFPROP=…$ENDXREF;``) of an
  element, attribute or connector: ``attr_xrefid``, ``attr_name``, ``attr_type``, ``attr_visibility``,
  ``attr_partition``, ``attr_description``, ``attr_client``, ``attr_supplier``.

Each record's ``rid`` is the exporting repository's row id (``model/@ea_localid``) where the file
has it: Object_ID of elements, Package_ID of packages, ID of attributes, Connector_ID. A package's
t_object row has none.

Notes live in EA's extension: ``element/properties/@documentation`` and
``attribute/documentation/@value``. A Note element also has a UML copy in
``ownedComment/@body``, which EA ignores on import; it is located too so a writer keeps both
copies equal. EA omits the attribute for an empty note, so an absent attribute reads as ``None``
and is located with ``present=False``.

A package's ``t_package.attr_notes`` mirrors its ``t_object.attr_note`` and is located at the same
places. It is located so a writer can tell which records a patch touches; it is not ``EDITABLE``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree as ET

from eacore.records import Key, Record, RecordSet, Ref
from eacore.tablemap import EA_TABLEMAP
from eacore.xmi.codec import decode_attr, note_from_xmi
from eacore.xmi.document import UnsupportedXmiError, XmiDocument

#: Columns a writer may change, by table.
EDITABLE: dict[str, frozenset[str]] = {
    "t_object": frozenset({"attr_note"}),
    "t_attribute": frozenset({"attr_notes"}),
}

_EA_ID_PREFIXES = ("EAID_", "EAPK_")
#: ``type/@aggregation`` of a connector end to ``t_connector.*IsAggregate``
_AGGREGATION = {"none": 0, "shared": 1, "composite": 2}
_XREF = re.compile(r"\$XREFPROP=(.*?)\$ENDXREF;", re.S)
_XREF_FIELDS = {
    "XID": "attr_xrefid",
    "NAM": "attr_name",
    "TYP": "attr_type",
    "VIS": "attr_visibility",
    "PAR": "attr_partition",
    "DES": "attr_description",
    "CLT": "attr_client",
    "SUP": "attr_supplier",
}


@dataclass(frozen=True)
class Location:
    """Where a value sits: attribute ``attr`` of tag ``tag_index``.

    ``present=False`` means the attribute is absent (EA's empty note) and must be inserted on write.
    """

    tag_index: int
    attr: str
    present: bool


SourceMap = dict[tuple[str, Key, str], list[Location]]


def ea_guid(xmi_id: str) -> str:
    """``EAID_D8D46E4E_1FE4_46fe_…`` (or ``EAPK_…``) to ``{D8D46E4E-1FE4-46fe-…}``, case kept."""
    if not xmi_id.startswith(_EA_ID_PREFIXES):
        raise UnsupportedXmiError(f"not an EA id: {xmi_id!r}")
    return "{" + xmi_id[5:].replace("_", "-") + "}"


def _local(element: ET.Element) -> str:
    return element.tag.rpartition("}")[2]


class _Reader:
    def __init__(self, doc: XmiDocument) -> None:
        self.doc = doc
        self.index = {id(element): i for i, element in enumerate(doc.elements)}
        self.rs = RecordSet(EA_TABLEMAP)
        self.source: SourceMap = {}

    def get(self, element: ET.Element, name: str) -> str | None:
        """Unescaped value of attribute ``name`` (as written, e.g. ``xmi:idref``), or None if absent."""
        span = self.doc.tags[self.index[id(element)]].attrs.get(name)
        return None if span is None else decode_attr(self.doc.text[span.start : span.end])

    def note(self, element: ET.Element | None, name: str) -> tuple[str | None, list[Location]]:
        if element is None:
            return None, []
        value = self.get(element, name)
        location = Location(self.index[id(element)], name, value is not None)
        return (None if value is None else note_from_xmi(value)), [location]

    def child(self, element: ET.Element, name: str) -> ET.Element | None:
        return next((c for c in element if _local(c) == name), None)

    def children(self, element: ET.Element | None, name: str) -> list[ET.Element]:
        return [] if element is None else [c for c in element if _local(c) == name]

    def attr(self, owner: ET.Element | None, child: str, name: str) -> str | None:
        """Value of attribute ``name`` of ``owner``'s first ``child`` element, or None if either is absent."""
        element = self.child(owner, child) if owner is not None else None
        return self.get(element, name) if element is not None else None

    def flag(self, owner: ET.Element | None, child: str, name: str) -> int | None:
        """``true``/``false`` or ``1``/``0`` as stored in a .qea integer column."""
        value = self.attr(owner, child, name)
        if value is None or value.isdigit():
            return _int(value)
        if value not in ("true", "false"):
            raise UnsupportedXmiError(f"{self.doc.path}: {child}/@{name}={value!r} is not a boolean")
        return int(value == "true")

    def ref(self, table: str, xmi_id: str | None) -> Ref | None:
        return None if not xmi_id else Ref(table, ea_guid(xmi_id))

    def local_id(self, owner: ET.Element) -> int | None:
        """``model/@ea_localid``: the exporting repository's row id, used as the record's ``rid``."""
        model = self.child(owner, "model")
        value = self.get(model, "ea_localid") if model is not None else None
        return int(value) if value else None

    def add(
        self,
        table: str,
        key: Key,
        values: dict[str, Any],
        note_column: str | None = None,
        locations=(),
        rid: int | None = None,
    ):
        self.rs.add(Record(table, key, values, rid))
        if note_column is not None:
            self.source[(table, key, note_column)] = list(locations)

    def read_xrefs(self, owner: ET.Element) -> None:
        """``t_xref`` rows from ``owner``'s ``xrefs/@value`` (EA's ``$XREFPROP=…$ENDXREF;`` encoding)."""
        xrefs = self.child(owner, "xrefs")
        text = self.get(xrefs, "value") if xrefs is not None else None
        for body in _XREF.findall(text or ""):
            values = {
                column: match.group(1)
                for name, column in _XREF_FIELDS.items()
                if (match := re.search(rf"\${name}=(.*?)\${name};", body, re.S))
            }
            self.add("t_xref", values["attr_xrefid"], values)

    def read(self) -> tuple[RecordSet, SourceMap]:
        root = self.doc.elements[0]
        extension = next(
            (c for c in root if _local(c) == "Extension" and c.get("extender") == "Enterprise Architect"), None
        )
        if extension is None:
            raise UnsupportedXmiError(f"{self.doc.path}: no Enterprise Architect extension")
        comments = {
            self.get(c, "xmi:id"): c
            for c in root.iter()
            if _local(c) == "ownedComment" and (self.get(c, "xmi:id") or "").startswith("EAID_")
        }
        for element in self.children(self.child(extension, "elements"), "element"):
            self.read_element(element, comments)
        for connector in self.children(self.child(extension, "connectors"), "connector"):
            self.read_connector(connector)
        return self.rs, self.source

    def read_element(self, element: ET.Element, comments: dict[str | None, ET.Element]) -> None:
        xmi_id = self.get(element, "xmi:idref")
        key = ea_guid(xmi_id)
        model = self.child(element, "model")
        properties = self.child(element, "properties")
        object_type = self.get(properties, "sType") if properties is not None else None
        note, locations = self.note(properties, "documentation")
        if object_type == "Note" and xmi_id in comments:
            locations.append(self.note(comments[xmi_id], "body")[1][0])
        owner = self.get(model, "owner") if model is not None else None
        parent = self.ref("t_package", self.get(model, "package") if model is not None else None)
        values = {
            "attr_ea_guid": key,
            "attr_name": self.get(element, "name"),
            "attr_object_type": object_type,
            "attr_package_id": parent,
            # .qea stores 0 for "no parent element"
            "attr_parentid": self.ref("t_object", owner) if owner else 0,
            "attr_stereotype": self.get(properties, "stereotype") if properties is not None else None,
            "attr_note": note,
            "attr_genlinks": self.attr(element, "properties", "genlinks"),
        }
        abstract = self.flag(element, "properties", "isAbstract")
        if abstract is not None:
            # a .qea stores '0'/'1' as text here; EA's package properties carry no isAbstract
            values["attr_abstract"] = str(abstract)
        if model is not None and self.get(model, "ea_eleType") == "package":
            values["attr_pdata1"] = Ref("t_package", key)
            self.add(
                "t_package",
                key,
                {"attr_ea_guid": key, "attr_name": values["attr_name"], "attr_parent_id": parent, "attr_notes": note},
                # EA mirrors a package's note into t_package; the file holds it once, with the object's note
                "attr_notes",
                locations,
                rid=self.local_id(element),
            )
            # a package's ea_localid is its Package_ID; the file has no Object_ID for it
            self.add("t_object", key, values, "attr_note", locations)
        else:
            self.add("t_object", key, values, "attr_note", locations, rid=self.local_id(element))
        self.read_xrefs(element)
        for attribute in self.children(self.child(element, "attributes"), "attribute"):
            self.read_attribute(attribute, key)

    def read_attribute(self, attribute: ET.Element, object_key: str) -> None:
        key = ea_guid(self.get(attribute, "xmi:idref"))
        stereotype = self.child(attribute, "stereotype")
        note, locations = self.note(self.child(attribute, "documentation"), "value")
        values = {
            "attr_ea_guid": key,
            "attr_name": self.get(attribute, "name"),
            "attr_object_id": Ref("t_object", object_key),
            "attr_stereotype": self.get(stereotype, "stereotype") if stereotype is not None else None,
            "attr_notes": note,
            "attr_type": self.attr(attribute, "properties", "type"),
            "attr_pos": _int(self.attr(attribute, "containment", "position")),
            "attr_lowerbound": self.attr(attribute, "bounds", "lower"),
            "attr_upperbound": self.attr(attribute, "bounds", "upper"),
            "attr_iscollection": self.flag(attribute, "properties", "collection"),
            "attr_isordered": self.flag(attribute, "coords", "ordered"),
            "attr_isstatic": self.flag(attribute, "properties", "static"),
            "attr_default": self.attr(attribute, "initial", "body"),
        }
        self.add("t_attribute", key, values, "attr_notes", locations, rid=self.local_id(attribute))
        self.read_xrefs(attribute)

    def read_connector(self, connector: ET.Element) -> None:
        key = ea_guid(self.get(connector, "xmi:idref"))
        source, target = self.child(connector, "source"), self.child(connector, "target")
        values = {
            "attr_ea_guid": key,
            "attr_connector_type": self.attr(connector, "properties", "ea_type"),
            "attr_start_object_id": self.ref("t_object", self.get(source, "xmi:idref") if source is not None else None),
            "attr_end_object_id": self.ref("t_object", self.get(target, "xmi:idref") if target is not None else None),
            "attr_stereotype": self.attr(connector, "properties", "stereotype"),
            "attr_direction": self.attr(connector, "properties", "direction"),
            "attr_subtype": self.attr(connector, "properties", "subtype"),
        }
        for prefix, end in (("attr_source", source), ("attr_dest", target)):
            aggregation = self.attr(end, "type", "aggregation")
            values[prefix + "access"] = self.attr(end, "role", "visibility")
            values[prefix + "role"] = self.attr(end, "role", "name")
            values[prefix + "containment"] = self.attr(end, "type", "containment")
            if aggregation is not None and aggregation not in _AGGREGATION:
                raise UnsupportedXmiError(f"{self.doc.path}: unknown aggregation {aggregation!r}")
            values[prefix + "isaggregate"] = None if aggregation is None else _AGGREGATION[aggregation]
            values[prefix + "isordered"] = self.flag(end, "modifiers", "isOrdered")
        self.add("t_connector", key, values, rid=self.local_id(connector))
        self.read_xrefs(connector)


def _int(value: str | None) -> int | None:
    return None if value is None else int(value)


def read_records(doc: XmiDocument) -> tuple[RecordSet, SourceMap]:
    """Records of ``doc`` in ``.qea`` form, and the locations of every ``EDITABLE`` value and its mirrors."""
    return _Reader(doc).read()
