"""Where EA's copies of each object sit in an XMI export, by xmi id, for structural edits.

Every index is a tag index into ``XmiDocument.tags``. Built once per document; edits are planned against it.
"""

import re
from dataclasses import dataclass, field

from eacore.xmi.codec import decode_attr
from eacore.xmi.document import XmiDocument
from eacore.xmi.scan import Tag

_LITERAL = re.compile(r"EAID_LI(\d{6})")
_PRIMITIVE = "EAJava_"
_CUSTOM_PROFILE = "thecustomprofile"


def xmi_id(guid: str, *, package: bool = False) -> str:
    """``{D8D46E4E-1FE4-46fe-…}`` to ``EAID_D8D46E4E_1FE4_46fe_…`` (``EAPK_…`` for a package's EXT id), case
    kept: the inverse of ``reader.ea_guid``."""
    return ("EAPK_" if package else "EAID_") + guid.strip("{}").replace("-", "_")


def literal_id(number: int, guid: str, *, connector_end: bool = False) -> str:
    """EA's id of a ``lowerValue``/``upperValue``/``defaultValue`` literal (R2): ``EAID_LI`` + 6-digit counter +
    ``_`` (an attribute's) or ``__`` (a connector end's) + GUID groups 2–5."""
    tail = guid.strip("{}").split("-", 1)[1].replace("-", "_")
    return f"EAID_LI{number:06d}{'__' if connector_end else '_'}{tail}"


@dataclass
class XmiIndex:
    #: UML element (anything with an ``xmi:id`` in ``uml:Model``) by xmi:id
    uml: dict[str, int] = field(default_factory=dict)
    #: the xmi:id of the UML package that owns each UML element (none for a package directly in uml:Model)
    uml_package_of: dict[str, str] = field(default_factory=dict)
    #: EXT ``elements/element``, ``attributes/attribute`` and ``connectors/connector`` by xmi:idref
    ext_elements: dict[str, int] = field(default_factory=dict)
    ext_attributes: dict[str, int] = field(default_factory=dict)
    ext_connectors: dict[str, int] = field(default_factory=dict)
    #: ``links`` entries (``<Association xmi:id=…/>``) of EXT elements, by connector id
    links: dict[str, list[int]] = field(default_factory=dict)
    #: profile applications (``<prefix:Name base_X="owner"/>`` in uml:Model) by owner id
    apps: dict[str, list[int]] = field(default_factory=dict)
    #: thecustomprofile's ``uml:Stereotype`` and its ``uml:Extension``, by the stereotype's xmi:id
    profile_stereotypes: dict[str, tuple[int, int]] = field(default_factory=dict)
    #: the stereotype names of each embedded ``uml:Profile``, by nsPrefix
    embedded_profiles: dict[str, set[str]] = field(default_factory=dict)
    #: the ``xmlns:P`` prefixes declared on the root
    declared_prefixes: set[str] = field(default_factory=set)
    #: ``uml:PrimitiveType`` ``EAJava_<name>`` by name
    primitives: dict[str, int] = field(default_factory=dict)
    #: diagram objects (``diagram/elements/element``) by subject
    diagram_objects: dict[str, list[int]] = field(default_factory=dict)
    #: diagrams (``diagrams/diagram``) by the ids in their ``model/@owner``, ``model/@package`` and ``model/@parent``
    #: (an element-owned diagram's element)
    diagrams_of: dict[str, list[int]] = field(default_factory=dict)
    #: EXT ``diagrams/diagram`` elements by their ``xmi:id``
    diagrams: dict[str, int] = field(default_factory=dict)
    #: the EXT ``diagrams`` list (-1: none)
    diagram_list: int = -1
    uml_model: int = -1
    #: EA's extension's ``elements`` list, -1 if there is none
    elements: int = -1
    #: EA's extension's ``connectors`` list, -1 if there is none
    connectors: int = -1
    primitivetypes: int = -1
    #: the package the primitives sit in (``EAJavaTypesPackage``), -1 if there is none
    primitive_package: int = -1
    custom_profile: int = -1
    #: the largest ``EAID_LI`` counter in the file, 0 without any
    max_literal: int = 0
    #: the largest ``model/@ea_localid`` by ``ea_eleType`` (``element``, ``package``), and of EXT
    #: attributes, connectors and operations under those names
    max_localid: dict[str, int] = field(default_factory=dict)


class _Doc:
    def __init__(self, doc: XmiDocument) -> None:
        self.doc = doc
        self.children: dict[int, list[int]] = {}
        for tag in doc.tags:
            if tag.parent is not None:
                self.children.setdefault(tag.parent, []).append(tag.index)

    def get(self, tag: Tag, name: str) -> str | None:
        span = tag.attrs.get(name)
        return None if span is None else decode_attr(self.doc.text[span.start : span.end])

    def kids(self, index: int, name: str | None = None) -> list[int]:
        return [i for i in self.children.get(index, []) if name is None or self.doc.tags[i].name == name]

    def first(self, index: int, name: str) -> int:
        found = self.kids(index, name)
        return found[0] if found else -1

    def subtree(self, index: int) -> range:
        end = self.doc.tags[index].close_end
        stop = index + 1
        while stop < len(self.doc.tags) and self.doc.tags[stop].start < end:
            stop += 1
        return range(index + 1, stop)


def index_document(doc: XmiDocument) -> XmiIndex:
    d = _Doc(doc)
    idx = XmiIndex()
    root = doc.tags[0]
    idx.declared_prefixes = {name[len("xmlns:") :] for name in root.attrs if name.startswith("xmlns:")}
    for tag in doc.tags:
        found = _LITERAL.match(d.get(tag, "xmi:id") or "")
        if found:
            idx.max_literal = max(idx.max_literal, int(found.group(1)))
    idx.uml_model = d.first(0, "uml:Model")
    extension = next(
        (i for i in d.kids(0, "xmi:Extension") if d.get(doc.tags[i], "extender") == "Enterprise Architect"), -1
    )
    if idx.uml_model >= 0:
        _index_uml(d, idx)
    if extension >= 0:
        _index_extension(d, idx, extension)
    return idx


def _index_uml(d: _Doc, idx: XmiIndex) -> None:
    doc = d.doc
    packages: dict[int, str] = {}
    for i in d.subtree(idx.uml_model):
        tag = doc.tags[i]
        if tag.parent == idx.uml_model and tag.name != "packagedElement":
            # a profile application: <prefix:Name base_X="owner" …/>
            for name in tag.attrs:
                owner = d.get(tag, name) if name.startswith("base_") else None
                if owner:
                    idx.apps.setdefault(owner, []).append(i)
            continue
        own = d.get(tag, "xmi:id")
        if tag.name == "packagedElement" and d.get(tag, "xmi:type") == "uml:Package" and own:
            packages[i] = own
        if own is None:
            continue
        idx.uml[own] = i
        parent = tag.parent
        while parent is not None and parent not in packages:
            parent = doc.tags[parent].parent
        if parent is not None:
            idx.uml_package_of[own] = packages[parent]


def _index_extension(d: _Doc, idx: XmiIndex, extension: int) -> None:
    doc = d.doc
    idx.elements = d.first(extension, "elements")
    for element in d.kids(idx.elements, "element"):
        _put(idx.ext_elements, d.get(doc.tags[element], "xmi:idref"), element)
        model = d.first(element, "model")
        if model >= 0:
            _count_localid(d, idx, model, d.get(doc.tags[model], "ea_eleType"))
        for attribute in d.kids(d.first(element, "attributes"), "attribute"):
            _put(idx.ext_attributes, d.get(doc.tags[attribute], "xmi:idref"), attribute)
            _count_localid(d, idx, d.first(attribute, "model"), "attribute")
        for operation in d.kids(d.first(element, "operations"), "operation"):
            _count_localid(d, idx, d.first(operation, "model"), "operation")
        for link in d.kids(d.first(element, "links")):
            own = d.get(doc.tags[link], "xmi:id")
            if own:
                idx.links.setdefault(own, []).append(link)
    idx.connectors = d.first(extension, "connectors")
    for connector in d.kids(idx.connectors, "connector"):
        _put(idx.ext_connectors, d.get(doc.tags[connector], "xmi:idref"), connector)
        _count_localid(d, idx, d.first(connector, "model"), "connector")
    idx.primitivetypes = d.first(extension, "primitivetypes")
    if idx.primitivetypes >= 0:
        for i in d.subtree(idx.primitivetypes):
            tag = doc.tags[i]
            own = d.get(tag, "xmi:id") or ""
            if own == "EAJavaTypesPackage":
                idx.primitive_package = i
            if d.get(tag, "xmi:type") == "uml:PrimitiveType" and own.startswith(_PRIMITIVE):
                idx.primitives[own[len(_PRIMITIVE) :]] = i
    for profile in d.kids(d.first(extension, "profiles"), "uml:Profile"):
        prefix = d.get(doc.tags[profile], "nsPrefix") or ""
        names = idx.embedded_profiles.setdefault(prefix, set())
        stereotypes: dict[str, int] = {}
        for i in d.kids(profile, "packagedElement"):
            tag = doc.tags[i]
            if d.get(tag, "xmi:type") == "uml:Stereotype":
                name = d.get(tag, "name")
                if name:
                    names.add(name)
                _put(stereotypes, d.get(tag, "xmi:id"), i)
        if prefix != _CUSTOM_PROFILE:
            continue
        idx.custom_profile = profile
        for i in d.kids(profile, "packagedElement"):
            if d.get(doc.tags[i], "xmi:type") != "uml:Extension":
                continue
            end = d.first(i, "ownedEnd")
            stereotype = d.get(doc.tags[end], "type") if end >= 0 else None
            if stereotype in stereotypes:
                idx.profile_stereotypes[stereotype] = (stereotypes[stereotype], i)
    idx.diagram_list = d.first(extension, "diagrams")
    for diagram in d.kids(idx.diagram_list, "diagram"):
        _put(idx.diagrams, d.get(doc.tags[diagram], "xmi:id"), diagram)
        model = d.first(diagram, "model")
        if model >= 0:
            local = d.get(doc.tags[model], "localID")
            if local and local.isdigit():
                idx.max_localid["diagram"] = max(idx.max_localid.get("diagram", 0), int(local))
            for name in ("owner", "package", "parent"):
                owner = d.get(doc.tags[model], name)
                if owner and diagram not in idx.diagrams_of.get(owner, []):
                    idx.diagrams_of.setdefault(owner, []).append(diagram)
        for element in d.kids(d.first(diagram, "elements"), "element"):
            subject = d.get(doc.tags[element], "subject")
            if subject:
                idx.diagram_objects.setdefault(subject, []).append(element)


def _put(found: dict[str, int], own: str | None, index: int) -> None:
    """Index an entry by its id; an entry without one is not indexed (nothing can name it)."""
    if own:
        found[own] = index


def _count_localid(d: _Doc, idx: XmiIndex, model: int, kind: str | None) -> None:
    if model < 0 or kind is None:
        return
    value = d.get(d.doc.tags[model], "ea_localid")
    if value and value.isdigit():
        idx.max_localid[kind] = max(idx.max_localid.get(kind, 0), int(value))
