"""Read an EA XMI 2.1 export into eacore records, plus where each editable value sits in the file.

Records are in ``.qea`` form (keys and column keys as in ``EA_TABLEMAP``, references as ``Ref``,
note newlines as ``\\r\\n``), so they compare directly with ``SqlBackend.load``. Only the columns
listed below are read; the rest of the file is never interpreted and so is preserved on write.

- ``t_package``: ``attr_ea_guid``, ``attr_name``, ``attr_parent_id``, ``attr_notes``, and from
  ``packageproperties`` (version, tpos), ``times`` (created, modified, last load and save dates) and
  ``flags`` (``iscontrolled``, ``protected``, ``usedtd``, ``logxml``, ``batchsave``, ``batchload``,
  ``packageflags``). The export's root package (no ``model`` element) is a t_package row only, as
  in the ``.qea``; its name is read from the UML ``packagedElement``.
- ``t_object`` (packages' own rows, elements, Notes): ``attr_ea_guid``, ``attr_name``,
  ``attr_object_type``, ``attr_package_id``, ``attr_parentid``, ``attr_stereotype``, ``attr_note``,
  ``attr_genlinks``, ``attr_abstract``, and ``attr_pdata1`` for packages; and from ``project``
  (author, version, phase, complexity, status, created/modified dates; a Requirement's priority and
  difficulty as PDATA2 and PDATA3, and its status as PDATA1 too; other elements' are not read), ``code`` (gentype),
  ``style`` (``appearance`` colours, border width and style; ``styleex``), ``properties`` (scope,
  isSpecification, isRoot, isLeaf, isActive, nType, alias), ``extendedProperties`` (tagged; a Part's
  ``propertyType`` as PDATA1, an InteractionFragment's ``diagram`` as PDATA1, a ``t_diagram`` reference; a
  Note's ``relatedlinks`` as PDATA4) and ``model/@tpos``.
  Values are converted to ``.qea`` form (``true`` to 1, ``public`` to ``Public``).

A column whose XMI attribute is absent is left out of the record and reads as None; no default is
filled in where EA's exporter writes nothing. A value of a column read since stage 2 that does not
parse (a date, scope, flag or number EA was not seen to write) is left out of that record with a
warning naming the GUID, column and value; the rest of the file is still read. What stage 1 relies on
(keys, references, row ids, note locations and the columns it read) raises ``UnsupportedXmiError``
naming the file instead.
- ``t_attribute``: ``attr_ea_guid``, ``attr_name``, ``attr_object_id``, ``attr_stereotype``, ``attr_notes``,
  ``attr_type``, ``attr_pos``, ``attr_lowerbound``, ``attr_upperbound``, ``attr_iscollection``,
  ``attr_isordered``, ``attr_isstatic``, ``attr_default``, ``attr_scope`` (``@scope``),
  ``attr_containment``, ``attr_styleex``, ``attr_allowduplicates`` (``properties/@duplicates``),
  ``attr_const`` (``properties/@changeability``: ``changeable`` 0, ``frozen`` 1), ``attr_derived``,
  ``attr_length``, ``attr_precision`` (``properties``), ``attr_scale`` (``coords/@scale``), the alias
  ``attr_style`` (``style/@value``), and ``attr_classifier`` from the UML
  ``ownedAttribute/type/@xmi:idref``: a ``Ref`` to an element, ``'0'`` for a primitive
  (``EAJava_int``) and for an ``ownedAttribute`` with no type (an enumeration literal, as EA stores it),
  absent for an attribute with no UML ``ownedAttribute``.
- ``t_operation``, from an element's ``operations/operation``: ``attr_ea_guid``, ``attr_object_id``,
  ``attr_name``, ``attr_scope`` (``@scope``), ``attr_stereotype``, ``attr_pos`` (``properties/@position``),
  ``attr_notes`` (``documentation/@value``), and from ``type`` the return ``attr_type``, ``returnarray``,
  ``synchronised``, ``concurrency``, ``static``, ``isAbstract``, ``const``, ``pure`` and ``isQuery``;
  ``attr_classifier`` from the UML ``ownedOperation``'s return ``ownedParameter/@type``: a ``Ref`` to an
  element, absent for a primitive (the .qea's NULL). ``t_operationparams``, from its ``parameters/parameter``
  (the return pseudo-parameter ``EAID_RETURNID_…`` is no row): ``attr_type``, ``attr_pos``, ``attr_const``
  (``properties``), ``attr_notes``, and from the UML ``ownedParameter`` ``attr_name``, ``attr_kind``
  (``@direction``) and ``attr_classifier`` (``@type``: a ``Ref``, or ``'0'`` for a primitive); a parameter
  with no ``ownedParameter`` has none of the three, with a warning. EA writes no IsRoot/IsLeaf for an
  operation and no default for a parameter. An operation's or parameter's ``tags`` and ``xrefs``
  (``t_operationtag``, ``t_xref``) are not read: the probe's are empty, so their form is not evidenced.
- ``t_objectconstraint`` and ``t_objectrequires``, from an element's ``constraints/constraint`` and
  ``requirements/requirement``: name, type, status and ``@description`` as notes; a constraint's
  ``@weight``; a requirement's stability, difficulty, priority and ``@lastupdate``. Keyed as in
  ``EA_TABLEMAP``; ReqID is not in the file. EA has no unique index on t_objectrequires besides ReqID,
  so a later requirement with the key of an earlier one is left out with a warning (ruling S2b-R2).
  The notes of operations, parameters, constraints and requirements are read as notes but are not
  in ``EDITABLE`` or the ``SourceMap``.
- ``t_connector``: ``attr_ea_guid``, ``attr_connector_type``, ``attr_start_object_id``,
  ``attr_end_object_id``, ``attr_stereotype``, ``attr_direction``, ``attr_subtype``, and per end
  (``source``/``dest``) ``access``, ``role``, ``containment``, ``isaggregate``, ``isordered``,
  ``changeable``, ``isnavigable``, ``style``, ``ts`` (``role/@targetScope``), ``card``
  (``type/@multiplicity``, as written), ``qualifier`` (``constraints/@qualifier``) and ``rolenote``
  (``documentation/@value``); ``attr_notes`` from the connector's ``documentation/@value`` (a note);
  ``attr_name``;
  from ``appearance`` head and line style, line colour, seqno and route style (``linemode``); from
  ``modifiers`` isRoot and isLeaf; ``attr_btm_mid_label`` (``extendedProperties/@conditional``),
  ``attr_top_end_label`` (``labels/@rt``); and from ``extendedProperties`` virtualInheritance,
  stateflags, ``privatedata1``–``5`` as PDATA1–5 and a sequence message's ``sequence_points`` as
  its end points; ``style/@value`` as StyleEx. An unknown aggregation is left out with a warning.
  EA writes no role type, IsSpec, IsSignal, IsStimulus, edges, bold, Target2 or diagram id for a
  connector in the fixtures, except a sequence message's diagram: ``extendedProperties/@diagram``, read
  as ``attr_diagramid`` (a ``t_diagram`` reference).
- ``t_xref``: every column EA writes in an ``xrefs/@value`` (``$XREFPROP=…$ENDXREF;``) of an
  element, attribute or connector: ``attr_xrefid``, ``attr_name``, ``attr_type``, ``attr_visibility``,
  ``attr_partition``, ``attr_description``, ``attr_client``, ``attr_supplier``. A diagram's
  "diagram properties" row is not among them: its XrefID is not in the file.
- ``t_diagram``, ``t_diagramobjects`` and ``t_diagramlinks``, from EA's ``diagrams`` element: see
  ``eacore.xmi.diagrams``, which also locates their name, notes, author, version, StyleEx and style1 display
  flags, an object's rectangle and style, and a link's geometry, path, style and hidden flag in the ``SourceMap``
  (``EDITABLE``). An object's ObjectStyle keeps its DUID, the object's key (``refusal``); its Sequence (a restack) is
  planned (``eacore.xmi.structure_diagrams``). ``not_editable`` says why another diagram column is refused.
- Tagged values, from the ``tags/tag`` elements of EA's extension: an element's (a package's too,
  owned by its t_object row) as ``t_objectproperties``, an attribute's as ``t_attributetag`` and a
  connector's as ``t_connectortag``; each keyed by its ``xmi:id`` as ``attr_ea_guid``, with its owner
  (the enclosing element, attribute or connector), ``attr_property`` (``@name``) and, from
  ``@value``, ``attr_value`` and ``attr_notes``: EA writes ``value#NOTES#notes``, and an empty value
  before the marker is a NULL Value. A tag may write its notes as ``@notes`` instead (the probe's
  attribute tag does), which is read for every tag table; notes in both places are left out with a
  warning. Notes newlines are converted as for notes; the value is kept as written. Connector end
  tags (``source``/``target``) and package ``t_taggedvalue`` rows are not read: the fixtures have none
  in the file.

Each record's ``rid`` is the exporting repository's row id (``model/@ea_localid``) where the file
has it: Object_ID of elements, Package_ID of packages, ID of attributes, OperationID of operations,
Connector_ID. A package's t_object row has none.

Notes live in EA's extension: ``element/properties/@documentation`` and
``attribute/documentation/@value``. A Note element also has a UML copy in
``ownedComment/@body``, which EA ignores on import; it is located too so a writer keeps both
copies equal. EA omits the attribute for an empty note, so an absent attribute reads as ``None``
and is located with ``present=False``.

A package's ``t_package.attr_notes`` mirrors its ``t_object.attr_note`` and is located at the same
places, in the same form. They are mirrors, like a package's two name rows: written together (as
eaedit's ``update_package`` does) they compose into the one copy, and either written alone changes both.
The export's root package has only a ``t_package`` row and no note in the file: its note is refused.

The other ``EDITABLE`` columns are located at every copy EA 16.1 rewrote for the same edit (probe 3),
each with the ``forms`` form its attribute holds:

- an element's name: UML ``packagedElement/@name``, EXT ``element/@name``, the ``model/@name`` of
  every connector end on it and, for a package, the ``extendedProperties/@package_name`` of every
  element whose ``model/@package`` it is. A package's t_object and t_package names are mirrors at
  the same places. An element that is not a UML ``packagedElement`` (Note, Part) and the export's
  root package are refused, as is a name a missing copy (an end without ``model/@name``) would leave stale;
- ``t_object``: alias at ``properties/@alias`` (not a package's), modified date at
  ``project/@modified``; ``t_package``: modified date at ``times/@modified``;
- ``t_attribute``: name at UML ``ownedAttribute/@name`` and EXT ``attribute/@name``, alias at
  ``style/@value``, position (Pos) at EXT ``containment/@position`` (EA keeps the attributes in name
  order in the file, so a reorder changes only the positions);
- ``t_connector``: an association's name at UML ``packagedElement/@name``, EXT ``connector/@name``
  and ``labels/@mt`` (other connector types refused); notes at ``documentation/@value``;
- tags: Value and Notes in ``tag/@value`` (or an attribute tag's ``@notes``), and the profile
  application ``<profile:NAME base_X="OWNER" NAME="…"/>`` in ``uml:Model`` that holds the non-empty
  effective value (Value, or Notes when Value is ``<memo>``). For element and connector tags a copy
  that is missing or ambiguous refuses that column; an attribute tag may have none (its value can sit
  in another profile's application, as SysML's ``unit``), and then has no copy. Setting or clearing the
  effective value and switching Value to or from ``<memo>`` add, remove or move the copy: the
  structural planner (``eacore.xmi.structure``) writes those.

The Stereotype column of elements, attributes and connectors, a connector's ends (``attr_start_object_id``,
``attr_end_object_id``: a reconnect), an element's package (``t_object.attr_package_id``, a package's with
``t_package.attr_parent_id``: a move), a Part's ``attr_pdata1`` (cleared) and the ``t_xref`` columns are ``EDITABLE``
but not located (``PLANNED``): the structural planner rewrites them with the copies EA keeps (the owner's whole
``xrefs/@value``, its profile applications, a connector's label; a reconnected end's UML type, EXT end, ``links``
entries and diagram links; a moved element's UML and EXT element, cut and re-inserted in its new package; a Part's
``propertyType`` and UML ``type``).

Refused columns are in ``SourceMap.refused`` with the reason, not in the map.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, replace
from typing import Any
from xml.etree import ElementTree as ET

from eacore.embedded import duid
from eacore.records import Key, Record, RecordSet, Ref, TextRefs, key_str
from eacore.tablemap import EA_TABLEMAP
from eacore.xmi.codec import decode_attr, note_from_xmi
from eacore.xmi.document import UnsupportedXmiError, XmiDocument
from eacore.xmi.forms import FORMS, STYLE1

#: Columns a writer may change, by table.
EDITABLE: dict[str, frozenset[str]] = {
    "t_object": frozenset(
        {
            "attr_note",
            "attr_name",
            "attr_alias",
            "attr_modifieddate",
            "attr_stereotype",
            "attr_package_id",
            "attr_pdata1",
        }
    ),
    "t_package": frozenset({"attr_name", "attr_notes", "attr_modifieddate", "attr_parent_id"}),
    "t_attribute": frozenset(
        {
            "attr_notes",
            "attr_name",
            "attr_style",
            "attr_lowerbound",
            "attr_upperbound",
            "attr_type",
            "attr_classifier",
            "attr_stereotype",
            "attr_pos",
        }
    ),
    "t_connector": frozenset(
        {
            "attr_name",
            "attr_stereotype",
            "attr_notes",
            "attr_sourcerole",
            "attr_destrole",
            "attr_sourcecard",
            "attr_destcard",
            "attr_start_object_id",
            "attr_end_object_id",
        }
    ),
    "t_objectproperties": frozenset({"attr_value", "attr_notes"}),
    "t_attributetag": frozenset({"attr_value", "attr_notes"}),
    "t_connectortag": frozenset({"attr_value", "attr_notes"}),
    # a diagram's name, notes, author, version, StyleEx and display flags (style1); an object's rectangle,
    # ObjectStyle (its DUID kept: ``refusal``) and Sequence (a restack, planned); a link's geometry and style
    # (probe 5, D7, D8, D10)
    "t_diagram": frozenset(
        {"attr_name", "attr_notes", "attr_author", "attr_version", "attr_styleex"}
        | {column for _, column, _ in STYLE1 if column is not None}
    ),
    "t_diagramobjects": frozenset(
        {"attr_rectleft", "attr_recttop", "attr_rectright", "attr_rectbottom", "attr_objectstyle", "attr_sequence"}
    ),
    "t_diagramlinks": frozenset({"attr_geometry", "attr_path", "attr_style", "attr_hidden"}),
    # an owner's xrefs/@value, rewritten whole by the structural planner (``eacore.xmi.structure``)
    "t_xref": frozenset(
        {
            "attr_name",
            "attr_type",
            "attr_visibility",
            "attr_partition",
            "attr_description",
            "attr_client",
            "attr_supplier",
        }
    ),
}

#: ``EDITABLE`` columns the structural planner writes with the copies EA keeps of them (``eacore.xmi.structure``):
#: they are not located in the ``SourceMap``
PLANNED: dict[str, frozenset[str]] = {
    "t_object": frozenset({"attr_stereotype", "attr_package_id", "attr_pdata1"}),
    "t_package": frozenset({"attr_parent_id"}),
    "t_attribute": frozenset({"attr_stereotype"}),
    "t_connector": frozenset({"attr_stereotype", "attr_start_object_id", "attr_end_object_id"}),
    "t_diagramobjects": frozenset({"attr_sequence"}),
    "t_xref": EDITABLE["t_xref"],
}

#: why a column the reader reads is not ``EDITABLE``, where the reason is known (``not_editable``)
_NOT_EDITABLE: dict[tuple[str, str], str] = {
    ("t_diagram", "attr_swimlanes"): "EA's export adds SwimlaneFont=…; to it, which the .qea lacks (a parity gap)",
    ("t_diagram", "attr_diagram_type"): "a diagram's type change is not observed in EA",
    ("t_diagram", "attr_package_id"): "moving a diagram on its own is not observed in EA",
    ("t_diagram", "attr_parentid"): "moving a diagram on its own is not observed in EA",
    ("t_diagram", "attr_tpos"): "a diagram's TPos change is not observed in EA",
    ("t_diagram", "attr_createddate"): "a diagram's created date change is not observed in EA",
    ("t_diagram", "attr_modifieddate"): "EA left a diagram's modified date as it was for every probe 5 edit",
    ("t_diagramobjects", "attr_diagram_id"): "it is part of the diagram object's identity: delete and insert it",
    ("t_diagramobjects", "attr_object_id"): "it is part of the diagram object's identity: delete and insert it",
    ("t_diagramlinks", "attr_diagramid"): "it is the diagram link's key: delete and insert it",
    ("t_diagramlinks", "attr_connectorid"): "it is the diagram link's key: delete and insert it",
}
#: tables whose columns the reader does not read are not in the export at all
_DIAGRAM_TABLES = frozenset({"t_diagram", "t_diagramobjects", "t_diagramlinks"})


def not_editable(table: str, column: str) -> str:
    """Why ``column`` of ``table`` cannot be edited in an XMI export (it is not ``EDITABLE``)."""
    reason = _NOT_EDITABLE.get((table, column))
    if reason is None and table in _DIAGRAM_TABLES and column not in READ_COLUMNS.get(table, frozenset()):
        reason = "EA's XMI export does not hold it"
    return "column is not editable in XMI" + (f": {reason}" if reason else "")


def _columns(names: str) -> frozenset[str]:
    return frozenset(f"attr_{name}" for name in names.split())


#: Every column the reader can give each table's records (a record leaves out those its file has no value for).
#: ``XmiBackend.columns`` lists them, so a new record may carry a column no record of the export has yet.
READ_COLUMNS: dict[str, frozenset[str]] = {
    "t_attribute": _columns(
        "allowduplicates classifier const containment default derived ea_guid iscollection isordered isstatic "
        "length lowerbound name notes object_id pos precision scale scope stereotype style styleex type "
        "upperbound"
    ),
    "t_attributetag": _columns("ea_guid elementid notes property value"),
    "t_connector": _columns(
        "btm_mid_label connector_type destaccess destcard destchangeable destcontainment destisaggregate "
        "destisnavigable destisordered destqualifier destrole destrolenote deststyle destts diagramid direction ea_guid "
        "end_object_id headstyle isleaf isroot linecolor linestyle name notes pdata1 pdata2 pdata3 pdata4 "
        "pdata5 ptendx ptendy ptstartx ptstarty routestyle seqno sourceaccess sourcecard sourcechangeable "
        "sourcecontainment sourceisaggregate sourceisnavigable sourceisordered sourcerole sourcestyle "
        "sourcets start_object_id stateflags stereotype styleex subtype top_end_label virtualinheritance"
    ),
    "t_connectortag": _columns("ea_guid elementid notes property value"),
    "t_diagram": _columns(
        "attpri attpro attpub author createddate cx cy diagram_type ea_guid locked modifieddate name notes "
        "orientation package_id parentid scale showborder showdetails showforeign showpackagecontents styleex "
        "swimlanes tpos version"
    ),
    "t_diagramlinks": _columns("connectorid diagramid geometry hidden path style"),
    "t_diagramobjects": _columns("diagram_id object_id objectstyle rectbottom rectleft rectright recttop sequence"),
    "t_object": _columns(
        "abstract alias author backcolor bordercolor borderstyle borderwidth complexity createddate ea_guid "
        "fontcolor genlinks gentype isactive isleaf isroot isspec modifieddate name note ntype object_type "
        "package_id parentid pdata1 pdata2 pdata3 pdata4 phase scope status stereotype styleex tagged tpos "
        "version"
    ),
    "t_objectconstraint": _columns("constraint constrainttype notes object_id status weight"),
    "t_objectproperties": _columns("ea_guid notes object_id property value"),
    "t_objectrequires": _columns("difficulty lastupdate notes object_id priority reqtype requirement stability status"),
    "t_operation": _columns(
        "abstract concurrency const ea_guid isquery isstatic name notes object_id pos pure returnarray scope "
        "synchronized type"
    ),
    "t_operationparams": _columns("classifier const ea_guid kind name operationid pos type"),
    "t_package": _columns(
        "batchload batchsave createddate ea_guid iscontrolled lastloaddate lastsavedate logxml modifieddate "
        "name notes packageflags parent_id protected tpos usedtd version"
    ),
    "t_xref": _columns("client description name partition supplier type visibility xrefid"),
}
#: tag tables whose non-empty effective value EA copies into a profile application in uml:Model (an
#: attribute tag's copy is optional: ``_OPTIONAL_COPY``)
_PROFILED_TAGS = frozenset({"t_objectproperties", "t_connectortag", "t_attributetag"})
_OPTIONAL_COPY = frozenset({"t_attributetag"})
#: a tag value standing for "the value is in the notes"
_MEMO = "<memo>"

_EA_ID_PREFIXES = ("EAID_", "EAPK_")
#: UML ``packagedElement`` types that can type an attribute (not relationships, packages or notes)
_TYPES = frozenset(
    f"uml:{name}"
    for name in (
        "Class",
        "Interface",
        "DataType",
        "Enumeration",
        "PrimitiveType",
        "Signal",
        "Component",
        "Actor",
        "UseCase",
        "Artifact",
        "Node",
        "Device",
        "ExecutionEnvironment",
        "Collaboration",
        "InformationItem",
    )
)
#: ``type/@aggregation`` of a connector end to ``t_connector.*IsAggregate``
_AGGREGATION = {"none": 0, "shared": 1, "composite": 2}
_SCOPES = {"public": "Public", "private": "Private", "protected": "Protected", "package": "Package"}
#: a parameter's UML ``ownedParameter/@direction`` (UML ParameterDirectionKind but ``return``, which is
#: no t_operationparams row) is its t_operationparams.Kind, as written; another value is left out with a warning
_PARAMETER_KINDS = frozenset({"in", "out", "inout"})
#: an operation's return pseudo-parameter in EA's extension: no t_operationparams row in the .qea
_RETURN_PARAMETER = "EAID_RETURNID_"
#: an attribute's ``properties/@changeability`` to ``t_attribute.Const``: ``changeable`` (every nafv4
#: attribute) and ``frozen`` (the EA16 probe's const attribute, Const 1 in its .qea); any other value
#: leaves Const out with a warning
_CHANGEABILITY = {"changeable": 0, "frozen": 1}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
#: ``style/@appearance`` keys to t_object columns
_APPEARANCE = {
    "BackColor": "attr_backcolor",
    "BorderColor": "attr_bordercolor",
    "BorderWidth": "attr_borderwidth",
    "BorderStyle": "attr_borderstyle",
    "FontColor": "attr_fontcolor",
}
#: ``extendedProperties/@sequence_points`` keys of a sequence message to t_connector columns
_SEQUENCE_POINTS = {
    "PtStartX": "attr_ptstartx",
    "PtStartY": "attr_ptstarty",
    "PtEndX": "attr_ptendx",
    "PtEndY": "attr_ptendy",
}
#: ``flags`` attributes of a package to t_package columns
_PACKAGE_FLAGS = {
    "attr_iscontrolled": "iscontrolled",
    "attr_protected": "isprotected",
    "attr_usedtd": "usedtd",
    "attr_logxml": "logxml",
    "attr_batchsave": "batchsave",
    "attr_batchload": "batchload",
}
_RELATED_LINK = re.compile(r"(EAID_[0-9A-Za-z_]+)")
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
    ``form`` names the ``eacore.xmi.forms`` form that maps the attribute text to the column value.
    ``mirror`` declares that the value here follows another column written at the same attribute in
    another form (the target role label read as Top_End_Label); a column at an attribute it does not
    mirror must read back unchanged when the attribute is written.
    """

    tag_index: int
    attr: str
    present: bool
    form: str = "note"
    mirror: bool = False


Field = tuple[str, Key, str]


class SourceMap(dict[Field, list[Location]]):
    """Locations of each located value, by (table, key, column).

    ``refused`` maps a value that cannot be written to the reason: a copy EA rewrites that could not
    be placed in the file, or a kind of record whose copies the probes have not evidenced.

    ``primitives`` are the type names with an ``EAJava_<name>`` PrimitiveType element in the file, and
    ``classifiers`` the UML name of each ``EAID_`` packagedElement an attribute can be typed with, by
    t_object key: an attribute's type and classifier must name the same one (``refusal``).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.refused: dict[Field, str] = {}
        self.primitives: frozenset[str] = frozenset()
        self.classifiers: dict[Key, str | None] = {}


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
        self.source = SourceMap()
        #: profile applications holding a tag value, by (owner xmi:id, tag name)
        self.profile: dict[tuple[str | None, str], list[ET.Element]] = {}
        #: copies of an element's name EA rewrites outside the element, by its xmi:id: connector ends'
        #: ``model/@name``, and for a package its elements' ``extendedProperties/@package_name``; None
        #: where the copy's attribute is missing
        self.name_copies: dict[str | None, list[Location | None]] = {}
        #: the name columns of an element (a package's t_object and t_package rows), by xmi:id
        self.name_fields: dict[str, list[Field]] = {}
        #: UML packagedElement by xmi:id, with its parent element (filled by ``read``)
        self.packaged: dict[str | None, tuple[ET.Element, ET.Element]] = {}
        #: UML ownedAttribute by xmi:id (filled by ``read``)
        self.owned_attributes: dict[str | None, ET.Element] = {}
        #: UML connector ends (ownedEnd, or a navigable end's ownedAttribute) by (association xmi:id,
        #: "src" or "dst"); several for one key are ambiguous (filled by ``read``)
        self.uml_ends: dict[tuple[str | None, str], list[ET.Element]] = {}
        #: UML ownedOperation and ownedParameter by xmi:id (filled by ``read``)
        self.owned_operations: dict[str | None, ET.Element] = {}
        self.owned_parameters: dict[str | None, ET.Element] = {}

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

    def at(self, element: ET.Element, name: str, form: str) -> Location:
        """Location of attribute ``name`` of ``element`` (present or not), read in ``form``."""
        index = self.index[id(element)]
        return Location(index, name, name in self.doc.tags[index].attrs, form)

    def locate(self, field: Field, locations: list[Location]) -> None:
        self.source[field] = list(locations)

    def refuse(self, field: Field, reason: str) -> None:
        self.source.pop(field, None)
        self.source.refused[field] = reason

    def locate_in(self, field: Field, owner: ET.Element | None, child: str, name: str, form: str) -> None:
        """Locate ``field`` at ``owner``'s ``child/@name``; refuse it if there is no such element."""
        element = self.child(owner, child) if owner is not None else None
        if element is None:
            self.refuse(field, f"no <{child}> element to hold it")
        else:
            self.locate(field, [self.at(element, name, form)])

    def child(self, element: ET.Element, name: str) -> ET.Element | None:
        return next((c for c in element if _local(c) == name), None)

    def children(self, element: ET.Element | None, name: str) -> list[ET.Element]:
        return [] if element is None else [c for c in element if _local(c) == name]

    def attrs(self, element: ET.Element, names: tuple[str, ...] = ("value", "xmi:type")) -> list[str | None]:
        return [self.get(element, name) for name in names]

    def attr(self, owner: ET.Element | None, child: str, name: str) -> str | None:
        """Value of attribute ``name`` of ``owner``'s first ``child`` element, or None if either is absent."""
        element = self.child(owner, child) if owner is not None else None
        return self.get(element, name) if element is not None else None

    def flag(self, owner: ET.Element | None, child: str, name: str) -> int | None:
        """``true``/``false`` or ``1``/``0`` as stored in a .qea integer column (stage 1: raises)."""
        return self.strict(self.attr(owner, child, name), _bool01, f"{child}/@{name}")

    def strict(self, raw: str | None, parse, what: str) -> Any:
        """``parse(raw)``, or None for an absent ``raw``; ``UnsupportedXmiError`` naming the file if it fails."""
        if raw is None:
            return None
        try:
            return parse(raw)
        except ValueError:
            raise UnsupportedXmiError(f"{self.doc.path}: unexpected {what}={raw!r}") from None

    def lenient(self, table: str, key: Key, column: str, raw: str | None, parse) -> Any:
        """``parse(raw)``, or None for an absent ``raw``. A value that does not parse is not read: None,
        with a warning naming the record, column and value (ruling S2-R5)."""
        if raw is None:
            return None
        try:
            return parse(raw)
        except ValueError:
            warnings.warn(
                f"{self.doc.path}: {table} {key_str(key)}: unexpected {column} value {raw!r}, not read", stacklevel=3
            )
            return None

    def pairs(self, table: str, key: Key, what: str, value: str | None) -> dict[str, str]:
        """``A=1;B=2;`` as a dict; an item without ``=`` is skipped with a warning (ruling S2-R5)."""
        out: dict[str, str] = {}
        for item in (value or "").split(";"):
            if not item:
                continue
            if "=" not in item:
                warnings.warn(
                    f"{self.doc.path}: {table} {key}: unexpected {what} item {item!r}, not read", stacklevel=3
                )
                continue
            name, text = item.split("=", 1)
            out[name] = text
        return out

    def ref(self, table: str, xmi_id: str | None) -> Ref | None:
        return None if not xmi_id else Ref(table, ea_guid(xmi_id))

    def local_id(self, owner: ET.Element) -> int | None:
        """``model/@ea_localid``: the exporting repository's row id, used as the record's ``rid``."""
        model = self.child(owner, "model")
        value = self.get(model, "ea_localid") if model is not None else None
        return self.strict(value or None, int, "model/@ea_localid")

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
            if "attr_xrefid" not in values:
                raise UnsupportedXmiError(f"{self.doc.path}: xrefs/@value entry without an XID")
            self.add("t_xref", values["attr_xrefid"], values)

    def read_tags(self, owner: ET.Element, table: str, column: str, owner_ref: Ref) -> None:
        """Tagged values in ``owner``'s ``tags`` element as ``table`` rows owned by ``owner_ref``."""
        tags = self.children(self.child(owner, "tags"), "tag")
        names = [self.get(tag, "name") for tag in tags]
        for tag, name in zip(tags, names, strict=True):
            key = ea_guid(self.get(tag, "xmi:id"))
            values: dict[str, Any] = {"attr_ea_guid": key, column: owner_ref, "attr_property": name}
            text = self.get(tag, "value")
            for column_, form in (("attr_value", "tag_value"), ("attr_notes", "tag_notes")):
                value = FORMS[form].read(text)
                if value is not None:
                    values[column_] = value
            value_field, notes_field = (table, key, "attr_value"), (table, key, "attr_notes")
            self.locate(value_field, [self.at(tag, "value", "tag_value")])
            notes = self.get(tag, "notes")
            if notes is not None:
                # an attribute tag's notes are an attribute of their own, not after #NOTES#
                if "attr_notes" in values:
                    warnings.warn(
                        f"{self.doc.path}: {table} {key}: notes both in @notes and after #NOTES#, not read",
                        stacklevel=2,
                    )
                    del values["attr_notes"]
                    self.refuse(notes_field, "notes both in @notes and after #NOTES#")
                else:
                    values["attr_notes"] = note_from_xmi(notes)
                    self.locate(notes_field, [self.at(tag, "notes", "note")])
            elif "attr_notes" in values or table == "t_objectproperties":
                # an element tag's new notes go after #NOTES# (probe 3: aplain)
                self.locate(notes_field, [self.at(tag, "value", "tag_notes")])
            elif table == "t_attributetag":
                # an attribute tag's notes are @notes (probe 3: unit)
                self.locate(notes_field, [self.at(tag, "notes", "note")])
            else:
                self.refuse(notes_field, f"where EA writes the first notes of a {table} row is not evidenced")
            if table in _PROFILED_TAGS:
                self.locate_profile_copy(owner, table, key, values, names.count(name))
            self.add(table, key, values)

    def locate_profile_copy(self, owner: ET.Element, table: str, key: Key, values: dict[str, Any], same: int) -> None:
        """Add the profile application ``<profile:NAME base_X="OWNER" NAME="…"/>`` to the
        locations of the column it copies: the tag's effective value, Value or, when Value is
        ``<memo>``, Notes. A non-empty effective value whose copy is missing or ambiguous (``same``
        tags of this name on the owner) refuses that column."""
        name = values["attr_property"]
        memo = values.get("attr_value") == _MEMO
        column, form = ("attr_notes", "note") if memo else ("attr_value", "text")
        field = (table, key, column)
        if not values.get(column) or field in self.source.refused:
            return  # empty: no copy (the structural planner adds one when it is set)
        copies = self.profile.get((self.get(owner, "xmi:idref"), name), [])
        if not copies and table in _OPTIONAL_COPY:
            return
        if len(copies) != 1 or same != 1:
            self.refuse(field, f"its profile application copy <{name} base_…> cannot be placed in the file")
            return
        self.source[field].append(self.at(copies[0], name, form))

    def read(self) -> tuple[RecordSet, SourceMap]:
        try:
            return self._read()
        except UnsupportedXmiError as error:
            # e.g. ea_guid's "not an EA id": say which file
            if str(self.doc.path) in str(error):
                raise
            raise UnsupportedXmiError(f"{self.doc.path}: {error}") from None

    def _read(self) -> tuple[RecordSet, SourceMap]:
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
        # an attribute's classifier is only in the UML tree
        self.owned_attributes = {
            self.get(c, "xmi:id"): c for c in root.iter() if _local(c) == "ownedAttribute" and self.get(c, "xmi:id")
        }
        # a parameter's name, direction and type, and an operation's return type, are only in the UML tree
        for name, found in (("ownedOperation", self.owned_operations), ("ownedParameter", self.owned_parameters)):
            found.update({self.get(c, "xmi:id"): c for c in root.iter() if _local(c) == name and self.get(c, "xmi:id")})
        # the root package's name and place are only in the UML tree
        self.packaged = {
            self.get(c, "xmi:id"): (c, parent)
            for parent in root.iter()
            for c in parent
            if _local(c) == "packagedElement"
        }
        # what an attribute can be typed with: a primitive EAJava_<name>, or an element EAID_…
        self.source.primitives = frozenset(
            xmi_id[len("EAJava_") :]
            for xmi_id, (c, _) in self.packaged.items()
            if xmi_id and xmi_id.startswith("EAJava_") and self.get(c, "xmi:type") == "uml:PrimitiveType"
        )
        self.source.classifiers = {
            ea_guid(xmi_id): self.get(c, "name")
            for xmi_id, (c, _) in self.packaged.items()
            if xmi_id and xmi_id.startswith("EAID_") and self.get(c, "xmi:type") in _TYPES
        }
        # a connector end's UML Property (an ownedEnd, or a navigable end's ownedAttribute), which EA
        # ids EAID_src…/EAID_dst…
        for c in root.iter():
            end_id = (self.get(c, "xmi:id") or "") if _local(c) in ("ownedEnd", "ownedAttribute") else ""
            if end_id.startswith(("EAID_src", "EAID_dst")):
                self.uml_ends.setdefault((self.get(c, "association"), end_id[5:8]), []).append(c)
        # a tag's value is copied into a profile application at the end of uml:Model:
        # <profile:NAME base_X="OWNER" NAME="…"/>
        model = self.child(root, "Model")
        for application in [] if model is None else model:
            attrs = self.doc.tags[self.index[id(application)]].attrs
            name = _local(application)
            if name in attrs:
                for attr in attrs:
                    if attr.startswith("base_"):
                        self.profile.setdefault((self.get(application, attr), name), []).append(application)
        for element in self.children(self.child(extension, "elements"), "element"):
            self.read_element(element, comments)
        for connector in self.children(self.child(extension, "connectors"), "connector"):
            self.read_connector(connector)
        # diagrams.py builds on this module, so it is imported here
        from eacore.xmi.diagrams import read_diagrams

        read_diagrams(self, extension)
        for xmi_id, fields in self.name_fields.items():
            copies = self.name_copies.get(xmi_id, [])
            for field in fields:
                if field in self.source.refused:
                    continue
                if None in copies:
                    self.refuse(field, "a copy EA rewrites (a connector end's or an element's package name) is missing")
                else:
                    self.source[field].extend(copies)  # type: ignore[arg-type]
        return self.rs, self.source

    def read_element(self, element: ET.Element, comments: dict[str | None, ET.Element]) -> None:
        xmi_id = self.get(element, "xmi:idref")
        key = ea_guid(xmi_id)
        model = self.child(element, "model")
        if model is None and xmi_id.startswith("EAPK_"):
            # the export's root package: EA writes only its package columns, and the .qea has no t_object row
            self.read_root_package(element, xmi_id)
            return
        properties = self.child(element, "properties")
        object_type = self.get(properties, "sType") if properties is not None else None
        note, locations = self.note(properties, "documentation")
        if object_type == "Note" and xmi_id in comments:
            locations.append(self.note(comments[xmi_id], "body")[1][0])
        owner = self.get(model, "owner") if model is not None else None
        package_id = self.get(model, "package") if model is not None else None
        parent = self.ref("t_package", package_id)
        if package_id:
            # EA rewrites an element's package_name when its package is renamed (probe 3)
            extended = self.child(element, "extendedProperties")
            has = extended is not None and self.get(extended, "package_name") is not None
            self.name_copies.setdefault(package_id, []).append(
                self.at(extended, "package_name", "text") if has else None  # type: ignore[arg-type]
            )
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
        values.update(self.object_columns(element, key))
        if model is not None and self.get(model, "ea_eleType") == "package":
            values["attr_pdata1"] = Ref("t_package", key)
            package = {"attr_ea_guid": key, "attr_name": values["attr_name"], "attr_parent_id": parent}
            package["attr_notes"] = note
            package.update(self.package_columns(element, key))
            self.add(
                "t_package",
                key,
                package,
                # EA mirrors a package's note into t_package; the file holds it once, with the object's note
                "attr_notes",
                locations,
                rid=self.local_id(element),
            )
            # a package's ea_localid is its Package_ID; the file has no Object_ID for it
            self.add("t_object", key, values, "attr_note", locations)
            fields = [("t_object", key, "attr_name"), ("t_package", key, "attr_name")]
            # not mirrors: the two rows' dates differ in the fixtures; EA stamps both on an edit (probe 3)
            self.locate_in(("t_object", key, "attr_modifieddate"), element, "project", "modified", "date")
            self.locate_in(("t_package", key, "attr_modifieddate"), element, "times", "modified", "date")
            self.refuse(("t_object", key, "attr_alias"), "a package's alias is not evidenced")
        else:
            self.add("t_object", key, values, "attr_note", locations, rid=self.local_id(element))
            fields = [("t_object", key, "attr_name")]
            self.locate_in(("t_object", key, "attr_modifieddate"), element, "project", "modified", "date")
            self.locate_in(("t_object", key, "attr_alias"), element, "properties", "alias", "text")
        self.locate_name(element, xmi_id, object_type, fields)
        self.read_xrefs(element)
        self.read_tags(element, "t_objectproperties", "attr_object_id", Ref("t_object", key))
        for attribute in self.children(self.child(element, "attributes"), "attribute"):
            self.read_attribute(attribute, key)
        for operation in self.children(self.child(element, "operations"), "operation"):
            self.read_operation(operation, key)
        for constraint in self.children(self.child(element, "constraints"), "constraint"):
            self.read_constraint(constraint, key)
        for requirement in self.children(self.child(element, "requirements"), "requirement"):
            self.read_requirement(requirement, key)

    def locate_name(self, element: ET.Element, xmi_id: str, object_type: str | None, fields: list[Field]) -> None:
        """An element's name: its UML ``packagedElement/@name`` and EXT ``element/@name``; the copies
        outside it are added once the whole file is read. Elements of another UML form (a Note's
        ``ownedComment``, a Part's ``ownedAttribute``) are refused: probe 3 renamed a class and a package."""
        uml = self.packaged.get(xmi_id, (None, None))[0]
        if uml is None or self.get(uml, "name") is None or self.get(element, "name") is None:
            for field in fields:
                self.refuse(
                    field,
                    f"renaming a {object_type or 'element'} that is not a named UML packagedElement is not evidenced",
                )
            return
        for field in fields:
            self.locate(field, [self.at(uml, "name", "text"), self.at(element, "name", "text")])
        self.name_fields[xmi_id] = fields

    def read_root_package(self, element: ET.Element, xmi_id: str) -> None:
        """The export's root package: a ``t_package`` row only. Its name is in the UML tree, where a
        ``packagedElement`` directly under ``uml:Model`` is a root (.qea ``Parent_ID`` 0)."""
        key = ea_guid(xmi_id)
        uml, uml_parent = self.packaged.get(xmi_id, (None, None))
        parent: Ref | int | None
        if uml_parent is None:
            parent = None  # not in the UML tree: the file does not say
        elif _local(uml_parent) == "Model":
            parent = 0
        else:
            parent = Ref("t_package", ea_guid(self.get(uml_parent, "xmi:id")))
        values = {
            "attr_ea_guid": key,
            "attr_name": self.get(uml, "name") if uml is not None else None,
            "attr_parent_id": parent,
            "attr_notes": None,
        }
        values.update(self.package_columns(element, key))
        self.add("t_package", key, values)
        self.locate_in(("t_package", key, "attr_modifieddate"), element, "times", "modified", "date")
        self.refuse(("t_package", key, "attr_name"), "renaming the export's root package is not evidenced")
        self.refuse(("t_package", key, "attr_notes"), "the export's root package has no note in the file")

    def object_columns(self, element: ET.Element, key: Key) -> dict[str, Any]:
        """``t_object`` columns of EA's project, code, style, properties, extendedProperties and model
        elements, in .qea form. A column whose XMI attribute is absent is left out (reads as None), as
        is one whose value does not parse (with a warning)."""
        style = self.child(element, "style")
        extended = self.child(element, "extendedProperties")

        def parsed(column: str, raw: str | None, parse) -> Any:
            return self.lenient("t_object", key, column, raw, parse)

        columns: dict[str, Any] = {
            "attr_author": self.attr(element, "project", "author"),
            "attr_version": self.attr(element, "project", "version"),
            "attr_phase": self.attr(element, "project", "phase"),
            "attr_complexity": self.attr(element, "project", "complexity"),
            "attr_status": self.attr(element, "project", "status"),
            "attr_createddate": parsed("attr_createddate", self.attr(element, "project", "created"), _date),
            "attr_modifieddate": parsed("attr_modifieddate", self.attr(element, "project", "modified"), _date),
            "attr_gentype": self.attr(element, "code", "gentype"),
            "attr_styleex": self.get(style, "styleex") if style is not None else None,
            "attr_scope": parsed("attr_scope", self.attr(element, "properties", "scope"), _scope),
            "attr_isspec": parsed("attr_isspec", self.attr(element, "properties", "isSpecification"), _bool01),
            "attr_isroot": parsed("attr_isroot", self.attr(element, "properties", "isRoot"), _bool01),
            "attr_isleaf": parsed("attr_isleaf", self.attr(element, "properties", "isLeaf"), _bool01),
            "attr_isactive": parsed("attr_isactive", self.attr(element, "properties", "isActive"), _bool01),
            "attr_ntype": parsed("attr_ntype", self.attr(element, "properties", "nType"), _int),
            "attr_tagged": parsed("attr_tagged", self.get(extended, "tagged") if extended is not None else None, _int),
            "attr_tpos": parsed("attr_tpos", self.attr(element, "model", "tpos"), _int),
            "attr_alias": self.attr(element, "properties", "alias"),
            # a typed Part/Port/Object: the classifier's GUID, as text
            "attr_pdata1": self.get(extended, "propertyType") if extended is not None else None,
            # a Note linked to connectors: idref1=<connector>;...
            "attr_pdata4": self.related_links(self.get(extended, "relatedlinks") if extended is not None else None),
        }
        diagram = self.get(extended, "diagram") if extended is not None else None
        if diagram and self.attr(element, "properties", "sType") == "InteractionFragment":
            # the sequence diagram the fragment sits on, as the .qea's PDATA1 (nafv4-model, p6)
            columns["attr_pdata1"] = self.ref("t_diagram", diagram)
        if self.attr(element, "properties", "sType") == "Requirement":
            # a Requirement's Status property is its PDATA1, which EA mirrors in Status (IEA §13.1.3);
            # the file holds it once, as project/@status. Its Priority and Difficulty are PDATA2 and
            # PDATA3 (IEA §4.1.6). Each is left out where the attribute is absent.
            requirement = {
                "attr_pdata1": columns["attr_status"],
                "attr_pdata2": self.attr(element, "project", "priority"),
                "attr_pdata3": self.attr(element, "project", "difficulty"),
            }
            columns.update({column: value for column, value in requirement.items() if value is not None})
        appearance = self.pairs("t_object", key, "appearance", self.attr(element, "style", "appearance"))
        # other keys (VSwimLanes, HSwimLanes) are not t_object columns and are ignored
        for name, column in _APPEARANCE.items():
            columns[column] = parsed(column, appearance.get(name), int)
        return {column: value for column, value in columns.items() if value is not None}

    def package_columns(self, element: ET.Element, key: Key) -> dict[str, Any]:
        """``t_package`` columns of EA's packageproperties, times and flags elements, in .qea form.
        A column whose XMI attribute is absent is left out (reads as None), as is one whose value
        does not parse (with a warning)."""

        def parsed(column: str, raw: str | None, parse) -> Any:
            return self.lenient("t_package", key, column, raw, parse)

        columns: dict[str, Any] = {
            "attr_version": self.attr(element, "packageproperties", "version"),
            "attr_tpos": parsed("attr_tpos", self.attr(element, "packageproperties", "tpos"), _int),
            "attr_createddate": parsed("attr_createddate", self.attr(element, "times", "created"), _date),
            "attr_modifieddate": parsed("attr_modifieddate", self.attr(element, "times", "modified"), _date),
            "attr_lastloaddate": parsed("attr_lastloaddate", self.attr(element, "times", "lastloaddate"), _date),
            "attr_lastsavedate": parsed("attr_lastsavedate", self.attr(element, "times", "lastsavedate"), _date),
            "attr_packageflags": self.attr(element, "flags", "packageFlags"),
        }
        for column, name in _PACKAGE_FLAGS.items():
            columns[column] = parsed(column, self.attr(element, "flags", name), _bool01)
        return {column: value for column, value in columns.items() if value is not None}

    def related_links(self, value: str | None) -> TextRefs | None:
        """``extendedProperties/@relatedlinks`` (``idref1=EAID_…;``) as a Note's PDATA4: connector IDs in text."""
        if value is None:
            return None
        parts = _RELATED_LINK.split(value)
        # split keeps the ids at the odd positions
        template = "".join(
            "{%d}" % (i // 2) if i % 2 else part.replace("{", "{{").replace("}", "}}") for i, part in enumerate(parts)
        )
        return TextRefs(template, tuple(Ref("t_connector", ea_guid(xmi_id)) for xmi_id in parts[1::2]))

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
            "attr_pos": self.strict(self.attr(attribute, "containment", "position"), int, "containment/@position"),
            "attr_lowerbound": self.attr(attribute, "bounds", "lower"),
            "attr_upperbound": self.attr(attribute, "bounds", "upper"),
            "attr_iscollection": self.flag(attribute, "properties", "collection"),
            "attr_isordered": self.flag(attribute, "coords", "ordered"),
            "attr_isstatic": self.flag(attribute, "properties", "static"),
            "attr_default": self.attr(attribute, "initial", "body"),
        }
        values.update(self.attribute_columns(attribute))
        self.add("t_attribute", key, values, "attr_notes", locations, rid=self.local_id(attribute))
        uml = self.owned_attributes.get(self.get(attribute, "xmi:idref"))
        name_field = ("t_attribute", key, "attr_name")
        if uml is None or self.get(uml, "name") is None or values["attr_name"] is None:
            self.refuse(name_field, "the attribute has no named UML ownedAttribute")
        else:
            self.locate(name_field, [self.at(uml, "name", "text"), self.at(attribute, "name", "text")])
        # the alias; EA inserts @value into an empty <style/> (probe 3)
        self.locate_in(("t_attribute", key, "attr_style"), attribute, "style", "value", "text")
        self.locate_in(("t_attribute", key, "attr_pos"), attribute, "containment", "position", "int")
        self.locate_bounds(attribute, key, uml)
        self.locate_type(attribute, key, uml)
        self.read_xrefs(attribute)
        self.read_tags(attribute, "t_attributetag", "attr_elementid", Ref("t_attribute", key))

    def locate_bounds(self, attribute: ET.Element, key: Key, uml: ET.Element | None) -> None:
        """An attribute's bounds: EXT ``bounds/@lower``/``@upper`` as written, and the UML ownedAttribute's
        ``lowerValue/@value``, ``upperValue/@value`` and ``upperValue/@xmi:type`` (probe 3)."""
        bounds = self.child(attribute, "bounds")
        for column, child, name, forms in (
            ("attr_lowerbound", "lowerValue", "lower", {"value": "bound_lower"}),
            ("attr_upperbound", "upperValue", "upper", {"value": "bound_upper", "xmi:type": "bound_upper_type"}),
        ):
            field = ("t_attribute", key, column)
            value = self.child(uml, child) if uml is not None else None
            if bounds is None or value is None or any(self.get(value, attr) is None for attr in forms):
                self.refuse(field, f"no UML <{child}> or EXT <bounds> to hold it (inserting one is not supported yet)")
                continue
            uml_copies = [self.at(value, attr, form) for attr, form in forms.items()]
            self.locate(field, [*uml_copies, self.at(bounds, name, "text")])

    def locate_type(self, attribute: ET.Element, key: Key, uml: ET.Element | None) -> None:
        """An attribute's type at EXT ``properties/@type`` and, with its classifier, the UML
        ``type/@xmi:idref``: ``EAJava_<type>`` for a primitive (classifier '0'), the element's id for a
        class (probe 3). ``refusal`` keeps the two columns in agreement."""
        type_ = self.child(uml, "type") if uml is not None else None
        properties = self.child(attribute, "properties")
        type_field, classifier_field = ("t_attribute", key, "attr_type"), ("t_attribute", key, "attr_classifier")
        if type_ is None or self.get(type_, "xmi:idref") is None or properties is None:
            reason = "no UML <type xmi:idref> or EXT <properties> to hold it (inserting one is not supported yet)"
            self.refuse(type_field, reason)
            self.refuse(classifier_field, reason)
            return
        idref = self.at(type_, "xmi:idref", "idref")
        self.locate(type_field, [self.at(properties, "type", "text"), self.at(type_, "xmi:idref", "idref_type")])
        self.locate(classifier_field, [idref])

    def attribute_columns(self, attribute: ET.Element) -> dict[str, Any]:
        """``t_attribute`` columns of EA's attribute element and its UML ``ownedAttribute``, in .qea form.
        A column whose XMI attribute is absent is left out (reads as None), as is one whose value does
        not parse (with a warning)."""
        guid = ea_guid(self.get(attribute, "xmi:idref"))

        def parsed(column: str, raw: str | None, parse) -> Any:
            return self.lenient("t_attribute", guid, column, raw, parse)

        scope = self.get(attribute, "scope")
        if scope is not None and scope not in _SCOPES.values():
            # an unevidenced value is left out, not guessed, and the rest of the model is still read
            warnings.warn(f"{self.doc.path}: attribute {guid}: unknown scope {scope!r}, not read", stacklevel=2)
            scope = None
        changeability = self.attr(attribute, "properties", "changeability")
        if changeability is not None and changeability not in _CHANGEABILITY:
            warnings.warn(
                f"{self.doc.path}: attribute {guid}: unknown changeability {changeability!r}, Const not read",
                stacklevel=2,
            )
            changeability = None
        columns: dict[str, Any] = {
            # EA's extension writes the .qea's scope name (Public); the UML visibility is lower case
            "attr_scope": scope,
            "attr_containment": self.attr(attribute, "containment", "containment"),
            "attr_styleex": self.attr(attribute, "styleex", "value"),
            "attr_allowduplicates": self.lenient(
                "t_attribute", guid, "attr_allowduplicates", self.attr(attribute, "properties", "duplicates"), _bool01
            ),
            "attr_const": None if changeability is None else _CHANGEABILITY[changeability],
            # text in the .qea ('0'), as written
            "attr_derived": self.attr(attribute, "properties", "derived"),
            "attr_length": parsed("attr_length", self.attr(attribute, "properties", "length"), _int),
            "attr_precision": parsed("attr_precision", self.attr(attribute, "properties", "precision"), _int),
            "attr_scale": parsed("attr_scale", self.attr(attribute, "coords", "scale"), _int),
            # the attribute's alias
            "attr_style": self.attr(attribute, "style", "value"),
            "attr_classifier": self.classifier(self.get(attribute, "xmi:idref")),
        }
        return {column: value for column, value in columns.items() if value is not None}

    def classifier(self, xmi_id: str | None) -> Ref | str | None:
        """Classifier of the UML ``ownedAttribute`` ``xmi_id``, from its ``type/@xmi:idref``: a Ref to an
        exported element's ``t_object``; ``'0'`` (the .qea's text for none) for a type that is not an
        element (``EAJava_int``) and for an ``ownedAttribute`` with no type (EA stores '0' for an enumeration
        literal, probe 4); None where the attribute has no UML ``ownedAttribute``."""
        owned = self.owned_attributes.get(xmi_id)
        if owned is None:
            return None
        type_ = self.child(owned, "type")
        idref = self.get(type_, "xmi:idref") if type_ is not None else None
        return _classifier(idref, "0") or "0"

    def read_operation(self, operation: ET.Element, object_key: str) -> None:
        """A ``t_operation`` row from EA's ``operation`` element, and its parameters. The return type's
        classifier is the UML ``ownedOperation``'s ``ownedParameter`` with ``direction="return"``."""
        xmi_id = self.get(operation, "xmi:idref")
        key = ea_guid(xmi_id)

        def parsed(column: str, raw: str | None, parse) -> Any:
            return self.lenient("t_operation", key, column, raw, parse)

        def text_flag(column: str, name: str) -> str | None:
            # text in the .qea ('0'), written as true/false
            flag = parsed(column, self.attr(operation, "type", name), _bool01)
            return None if flag is None else str(flag)

        scope = self.get(operation, "scope")
        if scope is not None and scope not in _SCOPES.values():
            warnings.warn(
                f"{self.doc.path}: t_operation {key}: unexpected attr_scope value {scope!r}, not read", stacklevel=2
            )
            scope = None
        stereotype = self.child(operation, "stereotype")
        owned = self.owned_operations.get(xmi_id)
        returned = next(
            (p for p in self.children(owned, "ownedParameter") if self.get(p, "direction") == "return"), None
        )
        columns: dict[str, Any] = {
            "attr_ea_guid": key,
            "attr_object_id": Ref("t_object", object_key),
            "attr_name": self.get(operation, "name"),
            # EA's extension writes the .qea's scope name (Public), as for attributes
            "attr_scope": scope,
            "attr_stereotype": self.get(stereotype, "stereotype") if stereotype is not None else None,
            "attr_pos": parsed("attr_pos", self.attr(operation, "properties", "position"), _int),
            "attr_type": self.attr(operation, "type", "type"),
            # as written: text in the .qea
            "attr_returnarray": self.attr(operation, "type", "returnarray"),
            "attr_synchronized": self.attr(operation, "type", "synchronised"),
            "attr_concurrency": self.attr(operation, "type", "concurrency"),
            "attr_isstatic": text_flag("attr_isstatic", "static"),
            "attr_abstract": text_flag("attr_abstract", "isAbstract"),
            "attr_const": parsed("attr_const", self.attr(operation, "type", "const"), _bool01),
            "attr_pure": parsed("attr_pure", self.attr(operation, "type", "pure"), _bool01),
            "attr_isquery": parsed("attr_isquery", self.attr(operation, "type", "isQuery"), _bool01),
            # a note, but not editable: not in EDITABLE or the SourceMap (stage 3)
            "attr_notes": self._note_value(operation),
            # a primitive return type is NULL in the .qea, unlike a parameter's '0'
            "attr_classifier": _classifier(self.get(returned, "type") if returned is not None else None, None),
        }
        self.add(
            "t_operation",
            key,
            {column: value for column, value in columns.items() if value is not None},
            rid=self.local_id(operation),
        )
        for parameter in self.children(self.child(operation, "parameters"), "parameter"):
            self.read_parameter(parameter, key)

    def read_parameter(self, parameter: ET.Element, operation_key: str) -> None:
        """A ``t_operationparams`` row: name, direction and type from the UML ``ownedParameter``, the
        rest from EA's ``parameter`` element. The return pseudo-parameter is not a row."""
        xmi_id = self.get(parameter, "xmi:idref")
        if xmi_id is None:
            raise UnsupportedXmiError(f"{self.doc.path}: operation parameter without an xmi:idref")
        if xmi_id.startswith(_RETURN_PARAMETER):
            return
        key = ea_guid(xmi_id)

        def parsed(column: str, raw: str | None, parse) -> Any:
            return self.lenient("t_operationparams", key, column, raw, parse)

        owned = self.owned_parameters.get(xmi_id)
        if owned is None:
            warnings.warn(
                f"{self.doc.path}: t_operationparams {key}: no UML ownedParameter, name, kind and classifier not read",
                stacklevel=2,
            )
        kind = self.get(owned, "direction") if owned is not None else None
        if kind is not None and kind not in _PARAMETER_KINDS:
            warnings.warn(
                f"{self.doc.path}: t_operationparams {key}: unexpected attr_kind value {kind!r}, not read", stacklevel=2
            )
            kind = None
        columns: dict[str, Any] = {
            "attr_ea_guid": key,
            "attr_operationid": Ref("t_operation", operation_key),
            "attr_name": self.get(owned, "name") if owned is not None else None,
            "attr_kind": kind,
            "attr_classifier": _classifier(self.get(owned, "type") if owned is not None else None, "0"),
            "attr_type": self.attr(parameter, "properties", "type"),
            "attr_pos": parsed("attr_pos", self.attr(parameter, "properties", "pos"), _int),
            "attr_const": parsed("attr_const", self.attr(parameter, "properties", "const"), _bool01),
            "attr_notes": self._note_value(parameter),
        }
        self.add("t_operationparams", key, {column: value for column, value in columns.items() if value is not None})

    def read_constraint(self, constraint: ET.Element, object_key: str) -> None:
        """A ``t_objectconstraint`` row, keyed by its element, type and name; ``@description`` is its notes."""
        owner = Ref("t_object", object_key)
        name, type_ = self.get(constraint, "name"), self.get(constraint, "type")
        key = (owner, type_, name)
        columns: dict[str, Any] = {
            "attr_object_id": owner,
            "attr_constraint": name,
            "attr_constrainttype": type_,
            "attr_weight": self.lenient(
                "t_objectconstraint", key, "attr_weight", self.get(constraint, "weight"), float
            ),
            "attr_status": self.get(constraint, "status"),
            "attr_notes": self._description(constraint),
        }
        self.add("t_objectconstraint", key, {column: value for column, value in columns.items() if value is not None})

    def read_requirement(self, requirement: ET.Element, object_key: str) -> None:
        """A ``t_objectrequires`` row (an internal requirement), keyed by its element, name and type;
        ``@description`` is its notes. ReqID, a surrogate, is not in the file."""
        owner = Ref("t_object", object_key)
        name, type_ = self.get(requirement, "name"), self.get(requirement, "reqtype")
        key = (owner, name, type_)
        columns: dict[str, Any] = {
            "attr_object_id": owner,
            "attr_requirement": name,
            "attr_reqtype": type_,
            "attr_status": self.get(requirement, "status"),
            "attr_stability": self.get(requirement, "stability"),
            "attr_difficulty": self.get(requirement, "difficulty"),
            "attr_priority": self.get(requirement, "priority"),
            "attr_lastupdate": self.lenient(
                "t_objectrequires", key, "attr_lastupdate", self.get(requirement, "lastupdate"), _date
            ),
            "attr_notes": self._description(requirement),
        }
        if self.rs.get("t_objectrequires", key) is not None:
            # EA has no unique index on t_objectrequires but its surrogate ReqID, which is not in the
            # file: a later requirement with the same key is left out (ruling S2b-R2)
            warnings.warn(
                f"{self.doc.path}: element {object_key}: another requirement with key {key_str(key)}, not read",
                stacklevel=2,
            )
            return
        self.add("t_objectrequires", key, {column: value for column, value in columns.items() if value is not None})

    def _description(self, owner: ET.Element) -> str | None:
        """``owner``'s ``@description`` (a constraint's or requirement's notes) in record form, or None."""
        value = self.get(owner, "description")
        return None if value is None else note_from_xmi(value)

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
            if aggregation is not None and aggregation not in _AGGREGATION:
                # an unevidenced value is left out, not guessed, and the rest of the model is still read
                warnings.warn(
                    f"{self.doc.path}: connector {key}: unknown aggregation {aggregation!r}, IsAggregate not read",
                    stacklevel=2,
                )
            else:
                values[prefix + "isaggregate"] = None if aggregation is None else _AGGREGATION[aggregation]
            values[prefix + "access"] = self.attr(end, "role", "visibility")
            values[prefix + "role"] = self.attr(end, "role", "name")
            values[prefix + "containment"] = self.attr(end, "type", "containment")
            values[prefix + "isordered"] = self.flag(end, "modifiers", "isOrdered")
        values.update(self.connector_columns(connector, key, source, target))
        self.add("t_connector", key, values, rid=self.local_id(connector))
        self.locate_in(("t_connector", key, "attr_notes"), connector, "documentation", "value", "note")
        xmi_id = self.get(connector, "xmi:idref")
        uml = self.packaged.get(xmi_id, (None, None))[0]
        labels = self.child(connector, "labels")
        name_field = ("t_connector", key, "attr_name")
        if values["attr_connector_type"] != "Association" or uml is None or labels is None:
            self.refuse(name_field, f"naming a {values['attr_connector_type']} connector is not evidenced")
        else:
            # probe 3: UML Association, EXT connector and its middle label
            names = [self.at(uml, "name", "text"), self.at(connector, "name", "text"), self.at(labels, "mt", "text")]
            self.locate(name_field, names)
        self.locate_ends(connector, key, values["attr_connector_type"], source, target, labels)
        for end in (source, target):
            # a connector end names its element: EA rewrites it on a rename (probe 3: Store, 10 ends)
            model = self.child(end, "model") if end is not None else None
            if end is not None and model is not None:
                has = self.get(model, "name") is not None
                self.name_copies.setdefault(self.get(end, "xmi:idref"), []).append(
                    self.at(model, "name", "text") if has else None
                )
        self.read_xrefs(connector)
        self.read_tags(connector, "t_connectortag", "attr_elementid", Ref("t_connector", key))

    def locate_ends(
        self,
        connector: ET.Element,
        key: Key,
        connector_type: str | None,
        source: ET.Element | None,
        target: ET.Element | None,
        labels: ET.Element | None,
    ) -> None:
        """An association's roles and multiplicities, per end (probe 3, the source end; the target end
        by symmetry). A role at the UML end's ``@name``, EXT ``role/@name`` and the label ``@lt``/``@rt``
        (visibility sign kept); a multiplicity at EXT ``type/@multiplicity`` and the label ``@lb``/``@rb``
        as written, and as bounds in the UML end's ``lowerValue`` and ``upperValue``. The target role
        label is read as ``attr_top_end_label`` too, so it is located as that column's mirror."""
        if labels is not None:
            label = self.at(labels, "rt", "text")
            self.locate(("t_connector", key, "attr_top_end_label"), [replace(label, mirror=True)])
        xmi_id = self.get(connector, "xmi:idref")
        for prefix, end, side, role_label, card_label in (
            ("attr_source", source, "src", "lt", "lb"),
            ("attr_dest", target, "dst", "rt", "rb"),
        ):
            role_field, card_field = ("t_connector", key, prefix + "role"), ("t_connector", key, prefix + "card")
            ends = self.uml_ends.get((xmi_id, side), [])
            if connector_type != "Association" or end is None or labels is None or len(ends) != 1:
                reason = (
                    f"the {side} end of a {connector_type} connector without one UML end and labels is not evidenced"
                )
                self.refuse(role_field, reason)
                self.refuse(card_field, reason)
                continue
            uml = ends[0]
            role = self.child(end, "role")
            if role is None:
                self.refuse(role_field, "no <role> element to hold it")
            else:
                roles = [self.at(uml, "name", "text"), self.at(role, "name", "text")]
                self.locate(role_field, [*roles, self.at(labels, role_label, "label_role")])
            type_ = self.child(end, "type")
            lower, upper = self.child(uml, "lowerValue"), self.child(uml, "upperValue")
            if type_ is None:
                self.refuse(card_field, "no <type> element to hold it")
            elif lower is None or upper is None or None in (self.get(lower, "value"), *self.attrs(upper)):
                self.refuse(
                    card_field, "the UML end has no lowerValue and upperValue (inserting them is not supported yet)"
                )
            else:
                cards = [self.at(type_, "multiplicity", "text"), self.at(labels, card_label, "text")]
                bounds = [
                    self.at(lower, "value", "card_lower"),
                    self.at(upper, "value", "card_upper"),
                    self.at(upper, "xmi:type", "card_upper_type"),
                ]
                self.locate(card_field, [*cards, *bounds])

    def connector_columns(
        self, connector: ET.Element, key: Key, source: ET.Element | None, target: ET.Element | None
    ) -> dict[str, Any]:
        """``t_connector`` columns of EA's connector ends, appearance, modifiers, labels, extendedProperties
        and style elements, in .qea form. A column whose XMI attribute is absent is left out (reads as
        None), as is one whose value does not parse (with a warning)."""
        extended = self.child(connector, "extendedProperties")

        def extended_value(name: str) -> str | None:
            return self.get(extended, name) if extended is not None else None

        def parsed(column: str, raw: str | None, parse) -> Any:
            return self.lenient("t_connector", key, column, raw, parse)

        columns: dict[str, Any] = {
            "attr_name": self.get(connector, "name"),
            "attr_headstyle": parsed("attr_headstyle", self.attr(connector, "appearance", "headStyle"), _int),
            "attr_linestyle": parsed("attr_linestyle", self.attr(connector, "appearance", "lineStyle"), _int),
            "attr_linecolor": parsed("attr_linecolor", self.attr(connector, "appearance", "linecolor"), _int),
            "attr_seqno": parsed("attr_seqno", self.attr(connector, "appearance", "seqno"), _int),
            "attr_routestyle": parsed("attr_routestyle", self.attr(connector, "appearance", "linemode"), _int),
            "attr_isroot": parsed("attr_isroot", self.attr(connector, "modifiers", "isRoot"), _bool01),
            "attr_isleaf": parsed("attr_isleaf", self.attr(connector, "modifiers", "isLeaf"), _bool01),
            # the stored label; labels/@mb is EA's display label (a stereotype shows there too)
            "attr_btm_mid_label": extended_value("conditional"),
            # EA's import stores the target role label here (EA baseline loss, see test_parity)
            "attr_top_end_label": self.attr(connector, "labels", "rt"),
            "attr_virtualinheritance": extended_value("virtualInheritance"),
            "attr_stateflags": extended_value("stateflags"),
            "attr_styleex": self.attr(connector, "style", "value"),
            "attr_notes": self._note_value(connector),
            # a sequence message's diagram
            "attr_diagramid": self.ref("t_diagram", extended_value("diagram")),
        }
        for n in range(1, 6):
            columns[f"attr_pdata{n}"] = extended_value(f"privatedata{n}")
        points = self.pairs("t_connector", key, "sequence_points", extended_value("sequence_points"))
        for name, column in _SEQUENCE_POINTS.items():
            columns[column] = parsed(column, points.get(name), int)
        for prefix, end in (("attr_source", source), ("attr_dest", target)):
            columns[prefix + "changeable"] = self.attr(end, "modifiers", "changeable")
            columns[prefix + "isnavigable"] = parsed(
                prefix + "isnavigable", self.attr(end, "modifiers", "isNavigable"), _bool01
            )
            columns[prefix + "style"] = self.attr(end, "style", "value")
            columns[prefix + "ts"] = self.attr(end, "role", "targetScope")
            # multiplicity, qualifier and role note as written; EA writes no role type
            columns[prefix + "card"] = self.attr(end, "type", "multiplicity")
            columns[prefix + "qualifier"] = self.attr(end, "constraints", "qualifier")
            columns[prefix + "rolenote"] = self._note_value(end)
        return {column: value for column, value in columns.items() if value is not None}

    def _note_value(self, owner: ET.Element | None) -> str | None:
        """``owner``'s ``documentation/@value`` in record form (CRLF), or None if absent."""
        value = self.attr(owner, "documentation", "value")
        return None if value is None else note_from_xmi(value)


# Parsers of one XMI value into .qea form; each raises ValueError for a value it does not know.


def _int(value: str) -> int:
    return int(value)


def _bool01(value: str) -> int:
    """XMI ``true``/``false`` (or digits) to a .qea integer flag."""
    if value.isdigit():
        return int(value)
    if value not in ("true", "false"):
        raise ValueError(value)
    return int(value == "true")


def _date(value: str) -> str:
    """EA writes dates as the .qea holds them, ``YYYY-MM-DD HH:MM:SS``."""
    if not _DATE.fullmatch(value):
        raise ValueError(value)
    return value


def _scope(value: str) -> str:
    """``public`` to ``Public``: XMI writes UML visibility, the .qea EA's scope name."""
    if value not in _SCOPES:
        raise ValueError(value)
    return _SCOPES[value]


def _classifier(idref: str | None, primitive: str | None) -> Ref | str | None:
    """A UML type reference as a .qea Classifier: a Ref to an exported element's ``t_object`` for an
    ``EAID_`` id; ``primitive`` (the .qea's value for none) for another type (``EAJava_int``); None for
    no type."""
    if not idref:
        return None
    return Ref("t_object", ea_guid(idref)) if idref.startswith("EAID_") else primitive


def refusal(
    table: str,
    values: dict[str, Any],
    changes: dict[str, tuple[Any, Any]],
    source: SourceMap | None = None,
    classifiers: dict[Key, str | None] | None = None,
    *,
    new_primitive: bool = False,
) -> str | None:
    """Why ``changes`` to the record with ``values`` cannot be patched in place, or None.

    An attribute's type and classifier share the UML ``type/@xmi:idref`` and must agree after the
    change: a classifier Ref names an element of ``source`` whose name is the type; classifier ``'0'``
    a primitive with an ``EAJava_<type>`` element. Adding that element is only planned for a new attribute
    (``new_primitive``: the structural planner adds it). ``classifiers`` gives the elements' names after
    the change set (default: ``source.classifiers``, as read).

    A tag's changes are not refused here: setting or clearing its effective value, or switching Value
    to or from ``<memo>``, is planned structurally (``eacore.xmi.structure``).
    """
    if table == "t_diagramobjects" and "attr_objectstyle" in changes:
        old, new = values.get("attr_objectstyle"), changes["attr_objectstyle"][1]
        if duid(old) is None or duid(new) != duid(old):
            return (
                f"attr_objectstyle: its DUID={duid(old)} is the diagram object's key and must be kept, "
                f"not {'dropped' if duid(new) is None else f'changed to DUID={duid(new)}'}"
            )
    if table == "t_attribute" and {"attr_lowerbound", "attr_upperbound"} & changes.keys():
        reason = _bounds_refusal(values, changes)
        if reason is not None:
            return reason
    if table == "t_attribute" and {"attr_type", "attr_classifier"} & changes.keys():
        source = source or SourceMap()
        known = source.classifiers if classifiers is None else classifiers
        return _type_refusal(values, changes, source, known, new_primitive)
    return None


def _bounds_refusal(values: dict[str, Any], changes: dict[str, tuple[Any, Any]]) -> str | None:
    """An attribute's lower bound may not exceed its upper (``*`` is unbounded); a bound that is no
    number is left to its form to refuse."""
    lower = changes["attr_lowerbound"][1] if "attr_lowerbound" in changes else values.get("attr_lowerbound")
    upper = changes["attr_upperbound"][1] if "attr_upperbound" in changes else values.get("attr_upperbound")
    if str(lower).isdigit() and str(upper).isdigit() and int(lower) > int(upper):
        return f"lower bound {lower!r} above upper bound {upper!r}"
    return None


def _type_refusal(
    values: dict[str, Any],
    changes: dict[str, tuple[Any, Any]],
    source: SourceMap,
    classifiers: dict[Key, str | None],
    new_primitive: bool = False,
) -> str | None:
    type_ = changes["attr_type"][1] if "attr_type" in changes else values.get("attr_type")
    classifier = changes["attr_classifier"][1] if "attr_classifier" in changes else values.get("attr_classifier")
    if isinstance(classifier, Ref):
        if classifier.table != "t_object" or classifier.key not in classifiers:
            return (
                f"attr_classifier {classifier!r} is not in this export as an element that can type an attribute "
                "(a class, data type, enumeration, interface, …)"
            )
        name = classifiers[classifier.key]
        if name != type_:
            return f"attr_type {type_!r} and attr_classifier (the element {name!r}) must agree: change them together"
        return None
    if classifier == "0":
        if type_ in source.primitives:
            return None
        if type_ in classifiers.values():
            return (
                f"attr_type {type_!r} names an element but attr_classifier is '0' (a primitive): "
                "they must agree, change them together"
            )
        if new_primitive:
            return None
        return (
            f"no PrimitiveType EAJava_{type_} in the file to type the attribute with "
            "(a new one is added only for a new attribute)"
        )
    return f"attr_classifier {classifier!r} is neither an element Ref nor '0'"


def read_records(doc: XmiDocument) -> tuple[RecordSet, SourceMap]:
    """Records of ``doc`` in ``.qea`` form, and the locations of every ``EDITABLE`` value and its mirrors."""
    return _Reader(doc).read()
