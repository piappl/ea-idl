"""Probe 5 replayed through eaedit: the diagram edits (and the stage 4 leftovers) EA made between
``nafv4-probe5-before.xmi`` and ``nafv4-probe5-after.xmi``, made again by an eaedit ``Session`` on a copy of the
"before" export, give EA's own "after" records.

The GUIDs of the new diagrams, Note, NoteLink and attributes are EA's (passed as ``guid=``, or queued for the
NoteLink, which ``link_note`` makes, and for the t_stereotypes row of the new stereotype). eaedit makes its own tag and
``t_xref`` GUIDs, so those rows are matched by owner and name (tags) and by client, name and type (``t_xref``). A
diagram object is matched by its diagram and element, a diagram link by its diagram and connector. Dates are
ignored. Every other difference is listed in ``KNOWN`` with the reason.

EA's API calls map to eaedit's ops: a new diagram is ``create_diagram`` (type Logical); EA's ``DiagramObjects.AddNew``
is ``place`` with the same rectangle; the new Note with its NoteLink to Alpha, shown on the diagram, is ``add_note``
and ``link_note``; a moved or resized object is ``set_bounds``, a new Sequence ``set_stacking``, a removed object
``remove_from_diagram``; ``IsHidden`` is ``hide_connector``, a new link ``show_connector``; a connector's new
SupplierID is ``reconnect``; an attribute's new Pos is ``move_attribute``; a new ParentID or PackageID is
``move_package`` or ``move_element``; EA's profile-less ``brandNew5`` is the bare name, which no catalogue has (eaedit
adds a t_stereotypes row the export cannot hold: accepted, not written, with a warning).

Not replayed (``NOT_REPLAYED``): what the probe changed that this export does not hold, or that EA makes up anew on
every export.

Lives in ``tests/eaedit``, not ``tests/eacore/xmi``: it uses an eaedit ``Session``.
"""

import re
import shutil
import warnings
from pathlib import Path
from typing import Any

import pytest

from eacore.records import Ref, RecordSet
from eacore.xmi.document import open_xmi
from eacore.xmi.reader import read_records
from eaedit import Session

DATA = Path(__file__).resolve().parents[1] / "data"
BEFORE = DATA / "nafv4-probe5-before.xmi"
AFTER = DATA / "nafv4-probe5-after.xmi"

# existing records (in the "before" export)
PROBE = "{6C2D8279-3CBE-4ff4-9E5E-211D1FE8EF25}"  # package probe
DATA_PKG = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}"  # package data
DPKG = "{44EFCE29-2B19-427c-9116-4A3B561F1095}"  # package in probe with class InD and diagram dpkgDiag
DDOOMED = "{D99D3470-6307-437f-B9BF-BBCA5B960579}"  # package in probe with class Gone and diagram ddoomedDiag
ALPHA = "{E56D4E40-2434-4220-9F64-EB3D947560B1}"
ZETA = "{2DD717E3-F3B0-46dd-BED5-79FA3C8F30D2}"
MID = "{06207E99-C2A1-4789-B474-745918A41194}"
REQ = "{BBBBFB98-B48F-4b99-B9EE-826BF07A8EB5}"  # Requirement REQ-1
OWNER = "{C087BDCE-0F76-4480-91A6-86193BF57ECA}"  # class in probe owning diagram ownerDiag
TARGET = "{9C5D33CB-BE08-4b54-835F-039879E88170}"  # class in probe, end of association toTarget
DATA_NOTE = "{145A428A-6EBC-4dc8-80B3-3CF43A35FAE8}"  # a Note in data, on diagram measurement
SECOND = "{0B8380EF-9ABB-4ba6-B657-27D39107F602}"  # attribute aa_second of Alpha
LAST = "{031D90C7-5FAB-45c1-8CB7-061234790BB3}"  # attribute zz_last_name_first of Alpha
OWNS = "{E3F34CDC-6714-48d4-A59B-6458D41189BC}"  # association Alpha -> Zeta
DEP = "{02798484-F527-4a81-85D0-06A185EB58DD}"  # dependency Mid -> Zeta, shown on canvas
GENERALIZATION = "{B3E37374-6E8E-43d6-8D44-6A90FDAE2FFE}"  # Mid -> Alpha
CANVAS = "{58886B34-799E-451f-9B7E-AEC68EB947B8}"  # diagram in probe: Alpha, Zeta, Mid, REQ-1
SCRAP = "{B806974D-1B41-40ca-9062-33DA48269399}"  # diagram in probe showing Zeta

# EA's GUIDs of what the probe created
FRESH = "{F4FD362E-A070-4f95-921D-21947A6247B6}"  # diagram in probe
ALPHA_OWNED = "{091CB7E7-83A3-4414-B803-83E496516CBF}"  # diagram owned by Alpha
NEW_NOTE = "{C6B855CE-BCE9-40b2-ABFF-96286AE87703}"  # Note on fresh
NEW_NOTE_LINK = "{66BC87EA-4215-433c-936F-E4C84EE2BE0E}"  # its NoteLink to Alpha
D_REAL = "{C16738A1-2167-447f-AD5F-D08C55EB7290}"
D_TEXT = "{09AE6418-5B56-4520-BC5B-8194AF7AB32E}"
D_NEG = "{C1944B42-99C0-466e-97D3-75BF44BD9496}"
BRAND_NEW = "{C9F9634F-9C7F-4752-99D0-069DB0C6C283}"  # EA's t_stereotypes row of brandNew5

#: what the probe changed that is not replayed, and why; none of it differs between the two exports' records
NOT_REPLAYED = {
    "p6: Message1 and Message2 swapped, Message4 added": "a package export does not hold its sequence messages "
    "(R6: eaedit refuses editing a message the export lacks); they are in p6's own export",
    "the DUIDs of the objects EA's API placed": "EA invents a new one for each on every export (R2): compared "
    "masked, in a diagram object's ObjectStyle and a link's SOID and EOID",
}

AUTHOR = "tester"  # not EA's user, whoever runs the test
EA_AUTHOR = "mmacias"  # the author of EA's new elements in nafv4-probe5-after.xmi

TAG_TABLES = {
    "t_objectproperties": "attr_object_id",
    "t_attributetag": "attr_elementid",
    "t_connectortag": "attr_elementid",
}


def replay(path: Path) -> Session:
    """Probe 5's edit pass, step by step, committed to ``path``."""
    s = Session.open(path, author=AUTHOR)
    # new diagram fresh (Alpha, a new Note linked to Alpha), and alphaOwned owned by Alpha
    s.create_diagram(PROBE, "fresh", type="Logical", guid=FRESH)
    s.place(FRESH, ALPHA, rect=(50, 50, 170, 120))
    s.add_note(FRESH, "note on fresh", rect=(250, 50, 400, 110), guid=NEW_NOTE)
    s.queue_guids([NEW_NOTE_LINK])
    s.link_note(NEW_NOTE, ALPHA)
    s.create_diagram(ALPHA, "alphaOwned", type="Logical", guid=ALPHA_OWNED)
    # canvas: renamed, notes; Alpha moved and wider, Zeta moved down, Mid to the front; REQ-1 removed
    s.update_diagram(CANVAS, name="canvas2", notes="diagram note")
    s.set_bounds(CANVAS, ALPHA, (80, 50, 230, 120))
    s.set_bounds(CANVAS, ZETA, (250, 90, 370, 160))
    s.set_stacking(CANVAS, MID, 1)
    s.remove_from_diagram(CANVAS, REQ)
    # canvas: dep hidden, the Mid->Alpha generalization shown (EA's "before" already shows it)
    s.hide_connector(CANVAS, DEP)
    s.show_connector(CANVAS, GENERALIZATION)
    s.reconnect(OWNS, target=MID)  # Mid is on canvas: the link stays
    s.delete_diagram(SCRAP)
    # (p6's sequence messages: not replayed)
    # owners of diagrams; a lone Note
    s.delete_element(OWNER)
    s.move_package(DPKG, DATA_PKG)
    s.delete_package(DDOOMED, recursive=True)
    s.delete_element(DATA_NOTE)
    # stage 4 leftovers
    s.move_attribute(SECOND, 0)
    s.move_attribute(LAST, 1)
    s.add_attribute(ZETA, "d_real", "double", default="1.5", guid=D_REAL)
    s.add_attribute(ZETA, "d_text", "string", default="abc", guid=D_TEXT)
    s.add_attribute(ZETA, "d_neg", "int", default="-3", guid=D_NEG)
    s.move_element(TARGET, DATA_PKG)
    s.queue_guids([BRAND_NEW])
    s.add_stereotype(ZETA, "brandNew5")
    assert s.preview().unwritable == []
    s.commit()
    return s


_DUID = re.compile(r"DUID=[0-9A-F]{8};")
_ENDS = re.compile(r"\b([SE]OID)=[0-9A-F]{8};")


def _plain(value: Any) -> Any:
    return value.key if isinstance(value, Ref) else value


def _identity(record) -> tuple:
    """How a record is matched across the two exports: tags by owner and name, ``t_xref`` by client, name and type,
    diagram objects by diagram and element, diagram links by diagram and connector, the rest by key."""
    values = record.values
    if record.table in TAG_TABLES:
        return (record.table, _plain(values.get(TAG_TABLES[record.table])), values.get("attr_property"))
    if record.table == "t_xref":
        return (record.table, values.get("attr_client"), values.get("attr_name"), values.get("attr_type"))
    if record.table == "t_diagramobjects":
        return (record.table, _plain(values["attr_diagram_id"]), _plain(values["attr_object_id"]))
    if record.table == "t_diagramlinks":
        return (record.table, _plain(values["attr_diagramid"]), _plain(values["attr_connectorid"]))
    return (record.table, record.key)


def _masked(column: str, value: Any) -> Any:
    """R2: the DUIDs EA invents for API-made objects on every export, masked."""
    if column == "attr_objectstyle" and isinstance(value, str):
        return _DUID.sub("", value)
    if column == "attr_style" and isinstance(value, str):
        return _ENDS.sub(r"\1=?;", value)
    return value


def _compared(record) -> dict[str, Any]:
    skip = {"attr_ea_guid"} if record.table in TAG_TABLES else {"attr_xrefid"} if record.table == "t_xref" else set()
    found = {}
    for column, value in record.values.items():
        if column.endswith("date") or column in skip:
            continue
        value = _masked(column, _plain(value))
        if value not in (None, ""):
            found[column] = value
    return found


def _by_identity(records: RecordSet) -> dict[tuple, Any]:
    found: dict[tuple, Any] = {}
    for table in records.tables():
        for record in records.records(table):
            identity = _identity(record)
            assert identity not in found, f"two records match as {identity}"
            found[identity] = record
    return found


def _records(path: Path) -> RecordSet:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return read_records(open_xmi(path))[0]


def differences(path: Path) -> dict[tuple, tuple[Any, Any]]:
    """(identity, column) -> (eaedit's value, EA's value); column ``*`` for a record only one side has."""
    ours, eas = _by_identity(_records(path)), _by_identity(_records(AFTER))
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


NEW_ATTRIBUTES = [("t_attribute", g) for g in (D_REAL, D_TEXT, D_NEG)]
NEW_DIAGRAMS = [("t_diagram", g) for g in (FRESH, ALPHA_OWNED)]
_GUI_DEFAULTS = (
    "eaedit's connect writes the end defaults of EA's GUI-made connectors (nafv4.qea); EA's API leaves them unset"
)
_PLAIN_STYLE = "Union=0;Derived=0;AllowDuplicates=0;"
#: the StyleEx of eaedit's new Logical diagram: the hand-made diagrams' of nafv4.qea
_DIAGRAM_STYLEEX = (
    "ExcludeRTF=0;DocAll=0;HideQuals=0;AttPkg=1;ShowTests=0;ShowMaint=0;SuppressFOC=1;MatrixActive=0;"
    "SwimlanesActive=1;KanbanActive=0;MatrixLineWidth=1;MatrixLineClr=0;MatrixLocked=0;TConnectorNotation=UML 2.1;"
    "TExplicitNavigability=0;AdvancedElementProps=1;AdvancedFeatureProps=1;AdvancedConnectorProps=1;"
    "m_bElementClassifier=1;SPT=1;STBLDgm=;ShowNotes=0;VisibleAttributeDetail=0;ShowOpRetType=1;SuppressBrackets=0;"
    "SuppConnectorLabels=0;PrintPageHeadFoot=0;ShowAsList=0;SuppressedCompartments=;Theme=:119;"
)

#: (identity, column) -> (why eaedit's result differs from EA's export there, eaedit's value, EA's value). Column
#: ``*``: a record only one side has (``OURS_ONLY``, ``EA_ONLY``). Every entry comes from eaedit's ops (shared with
#: ``.qea``), not from the XMI writer: the writer's re-read check proves each column reads back as eaedit's change
#: set has it.
KNOWN: dict[tuple, tuple[str, Any, Any]] = {
    # diagrams
    **_known(
        "eaedit's create_diagram writes the hand-made diagrams' defaults of nafv4.qea (Author the session's, "
        "Version 1.0, StyleEx, page size); EA's API writes no author, Version 1, no StyleEx and an 800x1100 page",
        NEW_DIAGRAMS,
        {
            "attr_author": (AUTHOR, None),
            "attr_version": ("1.0", "1"),
            "attr_styleex": (_DIAGRAM_STYLEEX, None),
            "attr_cx": (776, 800),
            "attr_cy": (1126, 1100),
        },
    ),
    **_known(
        "eaedit's create_diagram, create_element and add_note leave TPos NULL; EA's API sets 0",
        [*NEW_DIAGRAMS, ("t_object", NEW_NOTE)],
        {"attr_tpos": (None, 0)},
    ),
    **_known(
        "eaedit's place writes the hand-made objects' ObjectStyle (nafv4.qea) after the DUID; EA's API none",
        [("t_diagramobjects", FRESH, ALPHA)],
        {"attr_objectstyle": ("HideIcon=0;", None)},
    ),
    **_known(
        "eaedit writes a new link's routing (EDGE and label slots) and Style (Mode, its ends' DUIDs, colour and width) "
        "as the hand-made links of nafv4.qea; EA's API leaves them unset",
        [("t_diagramlinks", FRESH, NEW_NOTE_LINK)],
        {
            "attr_geometry": (
                "SX=0;SY=0;EX=0;EY=0;EDGE=2;$LLB=;LLT=;LMT=;LMB=;LRT=;LRB=;IRHS=;ILHS=;",
                "SX=0;SY=0;EX=0;EY=0;",
            ),
            "attr_style": ("Mode=3;EOID=?;SOID=?;Color=-1;LWidth=0;", None),
        },
    ),
    # the new Note and its NoteLink
    **_known(
        "the author is eaedit's session author, not EA's user",
        [("t_object", NEW_NOTE)],
        {"attr_author": (AUTHOR, EA_AUTHOR)},
    ),
    **_known(
        "eaedit's link_note runs a NoteLink from the element to the Note, as all six hand-made ones in nafv4.qea; the "
        "probe made it from the Note to Alpha",
        [("t_connector", NEW_NOTE_LINK)],
        {"attr_start_object_id": (ALPHA, NEW_NOTE), "attr_end_object_id": (NEW_NOTE, ALPHA)},
    ),
    **_known(
        _GUI_DEFAULTS,
        [("t_connector", NEW_NOTE_LINK)],
        {
            "attr_sourcechangeable": ("none", None),
            "attr_destchangeable": ("none", None),
            "attr_sourcecontainment": ("Unspecified", None),
            "attr_destcontainment": ("Unspecified", None),
            "attr_sourcets": ("instance", None),
            "attr_destts": ("instance", None),
            "attr_destisnavigable": (1, 0),
            "attr_pdata5": ("SX=0;SY=0;EX=0;EY=0;", None),
            "attr_virtualinheritance": ("0", None),
            "attr_sourcestyle": (_PLAIN_STYLE, "Navigable=Non-Navigable;"),
            "attr_deststyle": (_PLAIN_STYLE, "Navigable=Navigable;"),
        },
    ),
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
}


@pytest.fixture(scope="module")
def replayed(tmp_path_factory):
    path = tmp_path_factory.mktemp("probe5") / "probe5.xmi"
    shutil.copyfile(BEFORE, path)
    with pytest.warns(UserWarning) as caught:
        session = replay(path)
    return path, session, [str(w.message) for w in caught]


def test_probe5_replay_matches_ea(replayed):
    path, _, _ = replayed
    expected = {k: (ours, ea) for k, (_, ours, ea) in KNOWN.items()}
    # every difference is expected, with the values it is expected to have, and every expected one occurs
    assert differences(path) == expected


def test_probe5_replay_not_written(replayed):
    """What eaedit adds that the export cannot hold is accepted and not written, each with a warning: the
    t_stereotypes row of brandNew5 (EA's export has none either) and each new diagram's "diagram properties" t_xref
    row."""
    _, _, caught = replayed
    assert sum("t_stereotypes (brandNew5, Class) is not written" in m for m in caught) == 1
    assert sum('"diagram properties" t_xref row' in m for m in caught) == 2


def _diagram_order(path: Path) -> list[str]:
    return re.findall(r'<diagram xmi:id="([^"]+)">', path.read_text(encoding="cp1252"))


def _eaid(guid: str) -> str:
    return "EAID_" + guid.strip("{}").replace("-", "_")


def test_probe5_replay_diagram_order(replayed):
    """R3 (D6, D13): the new diagrams after probe's last, dpkgDiag in data's group, as EA ordered them; except that
    eaedit's change set lists its inserts by key (``eacore.diff``), not in the order the ops made them, so the two new
    diagrams of probe go in GUID order (alphaOwned, then fresh; EA made fresh first). Their Diagram_IDs follow the
    same order, as a ``.qea`` would number them."""
    path, _, _ = replayed
    eas = _diagram_order(AFTER)
    fresh, owned = eas.index(_eaid(FRESH)), eas.index(_eaid(ALPHA_OWNED))
    assert owned == fresh + 1
    eas[fresh], eas[owned] = eas[owned], eas[fresh]
    assert _diagram_order(path) == eas


def test_probe5_replay_keeps_duids(replayed):
    """The writer keeps the DUID of every object that stays (EA's export invents new ones for API-made objects)."""
    path, _, _ = replayed
    before = {_identity(r): r.values["attr_objectstyle"] for r in _records(BEFORE).records("t_diagramobjects")}
    ours = {_identity(r): r.values["attr_objectstyle"] for r in _records(path).records("t_diagramobjects")}
    kept = [i for i in ours if i in before]
    assert len(kept) > 10
    assert all(_DUID.search(ours[i]).group(0) == _DUID.search(before[i]).group(0) for i in kept)
