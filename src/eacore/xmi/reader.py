"""Read an EA XMI 2.1 export into eacore records, plus where each editable value sits in the file.

Records are in ``.qea`` form (keys and column keys as in ``EA_TABLEMAP``, references as ``Ref``,
note newlines as ``\\r\\n``), so they compare directly with ``SqlBackend.load``. Only the columns
listed below are read; the rest of the file is never interpreted and so is preserved on write.

- ``t_package``: ``attr_ea_guid``, ``attr_name``, ``attr_parent_id``, ``attr_notes``.
- ``t_object`` (packages' own rows, elements, Notes): ``attr_ea_guid``, ``attr_name``,
  ``attr_object_type``, ``attr_package_id``, ``attr_parentid``, ``attr_stereotype``, ``attr_note``,
  and ``attr_pdata1`` for packages.
- ``t_attribute``: ``attr_ea_guid``, ``attr_name``, ``attr_object_id``, ``attr_stereotype``, ``attr_notes``.
- ``t_connector`` (``NoteLink`` only): ``attr_ea_guid``, ``attr_connector_type``,
  ``attr_start_object_id``, ``attr_end_object_id``.

Notes live in EA's extension: ``element/properties/@documentation`` and
``attribute/documentation/@value``. A Note element also has a UML copy in
``ownedComment/@body``, which EA ignores on import; it is located too so a writer keeps both
copies equal. EA omits the attribute for an empty note, so an absent attribute reads as ``None``
and is located with ``present=False``.

A package's ``t_package.attr_notes`` mirrors its ``t_object.attr_note`` and is located at the same
places. It is located so a writer can tell which records a patch touches; it is not ``EDITABLE``.
"""

from __future__ import annotations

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

    def ref(self, table: str, xmi_id: str | None) -> Ref | None:
        return None if not xmi_id else Ref(table, ea_guid(xmi_id))

    def add(self, table: str, key: Key, values: dict[str, Any], note_column: str | None = None, locations=()):
        self.rs.add(Record(table, key, values))
        if note_column is not None:
            self.source[(table, key, note_column)] = list(locations)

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
        }
        if model is not None and self.get(model, "ea_eleType") == "package":
            values["attr_pdata1"] = Ref("t_package", key)
            self.add(
                "t_package",
                key,
                {"attr_ea_guid": key, "attr_name": values["attr_name"], "attr_parent_id": parent, "attr_notes": note},
                # EA mirrors a package's note into t_package; the file holds it once, with the object's note
                "attr_notes",
                locations,
            )
        self.add("t_object", key, values, "attr_note", locations)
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
        }
        self.add("t_attribute", key, values, "attr_notes", locations)

    def read_connector(self, connector: ET.Element) -> None:
        properties = self.child(connector, "properties")
        connector_type = self.get(properties, "ea_type") if properties is not None else None
        if connector_type != "NoteLink":
            return
        key = ea_guid(self.get(connector, "xmi:idref"))
        source, target = self.child(connector, "source"), self.child(connector, "target")
        values = {
            "attr_ea_guid": key,
            "attr_connector_type": connector_type,
            "attr_start_object_id": self.ref("t_object", self.get(source, "xmi:idref") if source is not None else None),
            "attr_end_object_id": self.ref("t_object", self.get(target, "xmi:idref") if target is not None else None),
        }
        self.add("t_connector", key, values)


def read_records(doc: XmiDocument) -> tuple[RecordSet, SourceMap]:
    """Records of ``doc`` in ``.qea`` form, and the locations of every ``EDITABLE`` value and its mirrors."""
    return _Reader(doc).read()
