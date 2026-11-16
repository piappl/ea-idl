"""Probe 4 replayed through eaedit: the structural edits EA made between ``nafv4-probe4-before.xmi`` and
``nafv4-probe4-after.xmi``, made again by an eaedit ``Session`` on a copy of the "before" export, give EA's own
"after" records.

The GUIDs of the new elements, attributes, connectors and packages are EA's (passed as ``guid=``). eaedit makes its
own tag and ``t_xref`` GUIDs, so those rows are matched by owner and name (tags) and by client, name and type
(``t_xref``). Dates are ignored. Every other difference is listed in ``KNOWN`` with the reason.

EA's StereotypeEx edits map to eaedit's ops: Identifier's list became DataElement alone (``remove_stereotype`` of
idlTypedef); EA's profile-less ``optional`` is ``(unknown)::optional`` (a bare name resolves to SysML1.4::optional,
which the export also uses).

Not replayed:
- the reorder of ``zz_last_name_first`` to Pos 0: it already was at Pos 0 (a no-op in EA's export);
- the stereotype EA added to Mid: Mid is deleted in the same run, so nothing of it is in EA's export;
- the new Note and its NoteLink to Alpha: eaedit cannot create notes in an XMI export yet (``NOT_REPLAYED``).

Lives in ``tests/eaedit``, not ``tests/eacore/xmi``: it uses an eaedit ``Session``.
"""

import shutil
from pathlib import Path
from typing import Any

import pytest

from eacore.records import Ref, RecordSet
from eacore.xmi.document import open_xmi
from eacore.xmi.reader import read_records
from eaedit import Session

DATA = Path(__file__).resolve().parents[1] / "data"
BEFORE = DATA / "nafv4-probe4-before.xmi"
AFTER = DATA / "nafv4-probe4-after.xmi"

# existing records (in the "before" export)
PROBE = "{6C2D8279-3CBE-4ff4-9E5E-211D1FE8EF25}"  # package probe
DATA_PKG = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}"  # package data
DOOMED = "{786F91D1-915C-4c33-B799-0EFD78C1E04E}"  # package doomed (DoomedClass, its attribute, tag, association)
MOVER = "{921CAE5B-D59B-462f-96A2-56441F73D83B}"  # package mover (class Moved)
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
MID = "{06207E99-C2A1-4789-B474-745918A41194}"
REQ = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"  # Requirement REQ-1
IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"
NAME = "{C80FCE8A-8284-4170-8861-36ECC06D8915}"
CHILDREN = "{FE6E7731-F42B-46db-AFFC-CBDD49D38C53}"
SECOND = "{0B8380EF-9ABB-4ba6-B657-27D39107F602}"  # attribute aa_second of Alpha
LIMIT = "{84F30D97-157E-44a5-A3BB-5996D97693A6}"  # attribute limit of Alpha (tag unit)
LAST = "{031D90C7-5FAB-45c1-8CB7-061234790BB3}"  # attribute zz_last_name_first of Alpha
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # connector owns, Alpha -> Zeta
IMPLEMENTS = "{F610F724-B54B-493b-B763-ED4BD6079B71}"  # an Implements connector with tag URI
NODE_SELF = "{73C21C82-3D34-46f5-A7E4-4130E050BE84}"  # Node -> Node
NODE_OTHER = "{358C4C60-E39D-444c-A5AA-C65C1B2ECC71}"  # Node -> Children, deleted with Children
NODE_IDENTIFIER = "{8A0299CF-0289-42f6-984A-BCD72B6581B9}"  # Node -> Identifier, reconnected to Name

# EA's GUIDs of what the probe created
ADDED_INT = "{3995BBE2-4EF3-42a9-93A2-F92DDFD1A1BF}"
ADDED_CLASS = "{D4530F76-F8F4-460f-8451-42C1101BEAE9}"
ADDED_NEW_PRIM = "{99AA4EB8-1E27-4b32-B32A-9D3D2FDED1AF}"
FRESH = "{32E9D5EA-185B-43ec-9465-F08A6C63E14B}"
FRESH_ENUM = "{AAFF0628-B561-4118-A477-5619E8B297D3}"
LIT_A = "{DB25B864-C20D-4c4b-8AEF-599ED3AB30E8}"
LINKS = "{8DDC7CF1-005B-4c4f-958C-91F4DAF4B828}"  # Association Fresh -> Alpha
GENERALIZATION = "{6864E39F-5AC8-424b-A56A-F6A7F335F6DB}"  # Fresh -> Zeta
USES = "{B2ECD17A-F30C-4fb4-BFDC-1D73A09CB817}"  # Dependency Fresh -> Alpha
FRESH_PKG = "{967F9088-2ECC-489f-9264-0AFDDC6B9856}"
IN_FRESH = "{F72D9280-CF1B-486c-811F-37B5C9C54612}"

# what the probe created that eaedit cannot create in an XMI export (notes: stage 5)
NEW_NOTE = "{4BB77D14-ABDA-432e-854A-3BD0A4D48744}"
NEW_NOTE_LINK = "{325CDAC2-2CA1-4767-9C7C-BAFF4BBF081E}"
NOT_REPLAYED = {
    ("t_object", NEW_NOTE): "the new Note: eaedit cannot create a note in an XMI export",
    ("t_connector", NEW_NOTE_LINK): "its NoteLink to Alpha, from the note that is not created",
}

AUTHOR = "tester"  # not EA's user, whoever runs the test
EA_AUTHOR = "mmacias"  # the author of EA's new elements in nafv4-probe4-after.xmi

TAG_TABLES = {
    "t_objectproperties": "attr_object_id",
    "t_attributetag": "attr_elementid",
    "t_connectortag": "attr_elementid",
}


def replay(path: Path) -> Session:
    """Probe 4's ``edit`` pass, step by step, committed to ``path``."""
    s = Session.open(path, author=AUTHOR)
    # tags
    s.set_tag(ZETA, "newTag", "x")
    s.set_tag(ZETA, "newEmpty", "")
    s.set_tag(ZETA, "newMemo", "<memo>", notes="memo text")
    s.set_tag(ZETA, "newWithNotes", "y", notes="tag notes")
    s.delete_tag(ALPHA, "Bplain")
    s.set_tag(ALPHA, "aplain", "")
    s.set_tag(ALPHA, "emptyValue", "now set")
    s.set_tag(ALPHA, "withNotes", "<memo>", notes="now a memo")
    s.set_tag(SECOND, "newAttrTag", "1")
    s.delete_tag(LIMIT, "unit")
    s.set_tag(OWNS, "connTag", "c")
    s.delete_tag(IMPLEMENTS, "URI")
    # stereotypes (Mid's is not replayed: Mid is deleted below)
    s.add_stereotype(ZETA, "NAFv4-Core::DataElement")
    s.remove_stereotype(IDENTIFIER, "IDL::idlTypedef")  # EA set its list to DataElement alone
    s.add_stereotype(LAST, "(unknown)::optional")
    s.add_stereotype(OWNS, "union")
    s.add_stereotype(PROBE, "NAFv4-Core::DataModel")
    # attributes (the reorder of zz_last_name_first to Pos 0 is a no-op)
    s.add_attribute(ZETA, "added_int", "int", lower="0", upper="1", notes="attr note", guid=ADDED_INT)
    s.update_attribute(ADDED_INT, alias="AI")
    s.add_attribute(ZETA, "added_class", ALPHA, guid=ADDED_CLASS)
    s.add_attribute(ZETA, "added_new_prim", "float", guid=ADDED_NEW_PRIM)
    s.delete_attribute(LIMIT)
    # elements (the new Note and its NoteLink are not replayed)
    s.create_element(PROBE, "Fresh", type="Class", notes="fresh note", guid=FRESH, alias="F")
    s.create_element(PROBE, "FreshEnum", type="Enumeration", guid=FRESH_ENUM)
    s.add_attribute(FRESH_ENUM, "LIT_A", guid=LIT_A)
    s.delete_element(MID)
    s.delete_element(CHILDREN)
    s.move_element(REQ, DATA_PKG)
    # connectors
    s.connect(
        FRESH,
        ALPHA,
        type="Association",
        name="links",
        guid=LINKS,
        source_role="src",
        source_card="1",
        target_role="dst",
        target_card="0..*",
    )
    s.connect(FRESH, ZETA, type="Generalization", guid=GENERALIZATION)
    s.connect(FRESH, ALPHA, type="Dependency", name="uses", guid=USES)
    s.delete_connector(NODE_SELF)
    s.reconnect(NODE_IDENTIFIER, target=NAME)
    # packages
    s.create_package(PROBE, "fresh_pkg", guid=FRESH_PKG)
    s.create_element(FRESH_PKG, "InFresh", type="Class", guid=IN_FRESH)
    s.move_package(MOVER, DATA_PKG)
    s.delete_package(DOOMED, recursive=True)
    assert s.preview().unwritable == []
    s.commit()
    return s


def _plain(value: Any) -> Any:
    return value.key if isinstance(value, Ref) else value


def _identity(record) -> tuple:
    """How a record is matched across the two exports: tags by owner and name, ``t_xref`` by client, name and type,
    the rest by key."""
    values = record.values
    if record.table in TAG_TABLES:
        return (record.table, _plain(values.get(TAG_TABLES[record.table])), values.get("attr_property"))
    if record.table == "t_xref":
        return (record.table, values.get("attr_client"), values.get("attr_name"), values.get("attr_type"))
    return (record.table, record.key)


def _compared(record) -> dict[str, Any]:
    skip = {"attr_ea_guid"} if record.table in TAG_TABLES else {"attr_xrefid"} if record.table == "t_xref" else set()
    return {
        column: _plain(value)
        for column, value in record.values.items()
        if not column.endswith("date") and column not in skip and value not in (None, "")
    }


def _by_identity(records: RecordSet) -> dict[tuple, Any]:
    found: dict[tuple, Any] = {}
    for table in records.tables():
        for record in records.records(table):
            identity = _identity(record)
            assert identity not in found, f"two records match as {identity}"
            found[identity] = record
    return found


def differences(path: Path) -> dict[tuple, tuple[Any, Any]]:
    """(identity, column) -> (eaedit's value, EA's value); column ``*`` for a record only one side has."""
    ours = _by_identity(read_records(open_xmi(path))[0])
    eas = _by_identity(read_records(open_xmi(AFTER))[0])
    found: dict[tuple, tuple[Any, Any]] = {}
    for identity in ours.keys() | eas.keys():
        if identity not in eas:
            found[identity, "*"] = ("present", None)
        elif identity not in ours:
            found[identity, "*"] = (None, "present")
        else:
            a, b = _compared(ours[identity]), _compared(eas[identity])
            for column in a.keys() | b.keys():
                if a.get(column) != b.get(column):
                    found[identity, column] = (a.get(column), b.get(column))
    return found


#: a record only eaedit's result has, or only EA's export (column ``*``)
OURS_ONLY = ("present", None)
EA_ONLY = (None, "present")


def _known(reason: str, identities: list[tuple], values: dict[str, tuple[Any, Any]]) -> dict[tuple, tuple]:
    """KNOWN entries: each identity differs in each column of ``values`` as (eaedit's value, EA's value)."""
    return {(i, column): (reason, *pair) for i in identities for column, pair in values.items()}


def _tags(owner: str, names: str) -> list[tuple]:
    return [("t_objectproperties", owner, name) for name in names.split()]


NEW_ATTRIBUTES = [("t_attribute", g) for g in (ADDED_INT, ADDED_CLASS, ADDED_NEW_PRIM, LIT_A)]
NEW_CLASSES = [("t_object", g) for g in (FRESH, IN_FRESH)]
NEW_CONNECTORS = [("t_connector", g) for g in (LINKS, GENERALIZATION, USES)]
NEW_OBJECTS = [*NEW_CLASSES, ("t_object", FRESH_ENUM), ("t_object", FRESH_PKG)]
PART_CHILDREN = "{04468E7C-0837-4f18-926C-CDE648A3912B}"
PART_OTHER_CHILDREN = "{E0978C47-CD85-479b-87B5-55693D91EB09}"
_GUI_DEFAULTS = (
    "eaedit's connect writes the end defaults of EA's GUI-made connectors (nafv4.qea); EA's API leaves them unset"
)
_PLAIN_STYLE = "Union=0;Derived=0;AllowDuplicates=0;"

#: (identity, column) -> (why eaedit's result differs from EA's export there, eaedit's value, EA's value). Column
#: ``*``: a record only one side has (``OURS_ONLY``, ``EA_ONLY``). Every entry comes from eaedit's ops (shared with
#: ``.qea``), not from the XMI writer: the writer's re-read check proves each column reads back as eaedit's change
#: set has it.
KNOWN: dict[tuple, tuple[str, Any, Any]] = {
    # attributes
    **_known(
        "eaedit's add_attribute leaves Const, Derived, Length, Precision and Scale NULL; EA's API sets 0",
        NEW_ATTRIBUTES,
        {
            "attr_const": (None, 0),
            "attr_derived": (None, "0"),
            "attr_length": (None, 0),
            "attr_precision": (None, 0),
            "attr_scale": (None, 0),
        },
    ),
    **_known(
        "eaedit's add_attribute writes StyleEx 'volatile=0;'; EA's API none",
        NEW_ATTRIBUTES,
        {"attr_styleex": ("volatile=0;", None)},
    ),
    **_known(
        "EA's API adds a CustomProperties (isID) t_xref row to a new attribute; eaedit's add_attribute adds none",
        [("t_xref", g, "CustomProperties", "attribute property") for _, g in NEW_ATTRIBUTES],
        {"*": EA_ONLY},
    ),
    # connectors
    **_known(
        _GUI_DEFAULTS,
        NEW_CONNECTORS,
        {
            "attr_sourcechangeable": ("none", None),
            "attr_destchangeable": ("none", None),
            "attr_sourcecontainment": ("Unspecified", None),
            "attr_destcontainment": ("Unspecified", None),
            "attr_sourcets": ("instance", None),
            "attr_destts": ("instance", None),
            "attr_destisnavigable": (1, 0),
            "attr_pdata5": ("SX=0;SY=0;EX=0;EY=0;", None),
        },
    ),
    **_known(
        _GUI_DEFAULTS,
        [("t_connector", LINKS)],
        {
            "attr_sourcestyle": (_PLAIN_STYLE + "Owned=0;Navigable=Non-Navigable;", "Navigable=Unspecified;Owned=0;"),
            "attr_deststyle": (_PLAIN_STYLE + "Owned=0;Navigable=Navigable;", "Navigable=Unspecified;Owned=0;"),
        },
    ),
    **_known(
        _GUI_DEFAULTS,
        [("t_connector", GENERALIZATION)],
        {
            "attr_sourcestyle": (_PLAIN_STYLE, "Navigable=Non-Navigable;"),
            "attr_deststyle": (_PLAIN_STYLE, "Navigable=Navigable;"),
        },
    ),
    **_known(
        _GUI_DEFAULTS,
        [("t_connector", USES)],
        {
            # Same Navigable= values as EA's (the connector probe); eaedit adds the GUI rows' prefix.
            "attr_sourcestyle": (_PLAIN_STYLE + "Owned=0;Navigable=Non-Navigable;", "Navigable=Non-Navigable;Owned=0;"),
            "attr_deststyle": (_PLAIN_STYLE + "Owned=0;Navigable=Navigable;", "Navigable=Navigable;Owned=0;"),
        },
    ),
    **_known(
        "eaedit's connect writes isRoot, isLeaf and VirtualInheritance 0 on a generalization and a dependency; "
        "EA's API none",
        [("t_connector", GENERALIZATION), ("t_connector", USES)],
        {"attr_isroot": (0, None), "attr_isleaf": (0, None), "attr_virtualinheritance": ("0", None)},
    ),
    **_known(
        "eaedit's association is directed (Source -> Destination); EA's API makes it Unspecified",
        [("t_connector", LINKS)],
        {"attr_direction": ("Source -> Destination", "Unspecified")},
    ),
    **_known(
        "eaedit's add_stereotype also stores a connector's «stereotype» label in Btm_Mid_Label; EA does not",
        [("t_connector", OWNS)],
        {"attr_btm_mid_label": ("«union»", None)},
    ),
    # elements and packages
    **_known(
        "the author is eaedit's session author, not EA's user",
        NEW_OBJECTS,
        {"attr_author": (AUTHOR, EA_AUTHOR)},
    ),
    **_known(
        "eaedit's create_element and create_package leave TPos NULL; EA's API sets 0",
        [*NEW_OBJECTS, ("t_package", FRESH_PKG)],
        {"attr_tpos": (None, 0)},
    ),
    **_known(
        "eaedit's class BorderWidth is 1 (EA's GUI default); EA's API writes -1",
        NEW_CLASSES,
        {"attr_borderwidth": (1, -1)},
    ),
    **_known(
        "eaedit's create_package writes Version 1.0 on both rows; EA's API none",
        [("t_object", FRESH_PKG), ("t_package", FRESH_PKG)],
        {"attr_version": ("1.0", None)},
    ),
    **_known(
        "eaedit's create_package leaves BatchSave and BatchLoad NULL; EA's API sets 0",
        [("t_package", FRESH_PKG)],
        {"attr_batchsave": (None, 0), "attr_batchload": (None, 0)},
    ),
    # stereotypes and their tags
    **_known(
        "the catalogue inferred from the export gives DataElement every tag the export shows on it; EA's MDG "
        "adds isEncapsulated and URI only",
        _tags(
            ZETA,
            "callableElement documentation exclusive_maximum implementationRef max_items min_items minimum "
            "operationRefs pattern_ecma262",
        ),
        {"*": OURS_ONLY},
    ),
    **_known(
        "the inferred catalogue has no value lists: eaedit's new catalogue tag has no 'Values: …' notes, EA's MDG has",
        [("t_objectproperties", ZETA, "isEncapsulated")],
        {"attr_notes": (None, "Values: true,false\r\n")},
    ),
    **_known(
        "the inferred catalogue has no value lists: eaedit's new catalogue tag has no 'Values: …' notes, EA's MDG has",
        [("t_objectproperties", PROBE, "kind")],
        {"attr_notes": (None, "Values: Conceptual,Logical,Physical\r\n")},
    ),
    **_known(
        "EA names its project's t_stereotypes row of a profile-less stereotype (GUID=…); the export has no such "
        "row for eaedit to name",
        [("t_xref", LAST, "Stereotypes", "attribute property")],
        {
            "attr_description": (
                "@STEREO;Name=optional;@ENDSTEREO;",
                "@STEREO;Name=optional;GUID={FC7F4CC1-68E8-4f97-9D0E-028A80E683D6};@ENDSTEREO;",
            )
        },
    ),
    **_known(
        "EA names its project's t_stereotypes row of a profile-less stereotype (GUID=…); the export has no such "
        "row for eaedit to name",
        [("t_xref", OWNS, "Stereotypes", "connector property")],
        {
            "attr_description": (
                "@STEREO;Name=union;@ENDSTEREO;",
                "@STEREO;Name=union;GUID={D97D5739-0B4A-4e62-B86D-C87FD97C4F73};@ENDSTEREO;",
            )
        },
    ),
    # R6: references to deleted records
    **_known(
        "R6: eaedit clears a Part's PDATA1 naming the deleted Children; EA keeps it",
        [("t_object", PART_OTHER_CHILDREN)],
        {"attr_pdata1": (None, CHILDREN)},
    ),
    **_known(
        "R6: eaedit clears a CustomProperties t_xref's Supplier naming a deleted connector; EA keeps it",
        [("t_xref", PART_CHILDREN, "CustomProperties", "element property")],
        {"attr_supplier": ("<none>", NODE_SELF)},
    ),
    **_known(
        "R6: eaedit clears a CustomProperties t_xref's Supplier naming a deleted connector; EA keeps it",
        [("t_xref", PART_OTHER_CHILDREN, "CustomProperties", "element property")],
        {"attr_supplier": ("<none>", NODE_OTHER)},
    ),
}


@pytest.fixture
def replayed(tmp_path):
    path = tmp_path / "probe4.xmi"
    shutil.copyfile(BEFORE, path)
    replay(path)
    return path


def test_probe4_replay_matches_ea(replayed):
    found = differences(replayed)
    expected = {((t, k), "*"): EA_ONLY for t, k in NOT_REPLAYED}
    expected.update({k: (ours, ea) for k, (_, ours, ea) in KNOWN.items()})
    # every difference is expected, with the values it is expected to have, and every expected one occurs
    assert found == expected
