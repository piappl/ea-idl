"""Pydantic shapes of the browser UI's read model."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

LinkStatus = Literal["linked", "unlinked", "primitive", "unknown"]
#: How an item differs from the model file in the open session: inserted, or its row, attributes or tags changed.
ChangeMark = Literal["new", "modified"]
#: Which tree icon an item gets, decided here so the client holds no rule: ``package``, ``diagram``, the IDL kinds
#: from the element's stereotypes, else its EA object type; ``other`` for everything without an icon of its own.
Icon = Literal[
    "package", "diagram", "struct", "enum", "typedef", "union", "map",
    "class", "interface", "enumeration", "note", "part", "activity", "other",
]  # fmt: skip


class TreeNode(BaseModel):
    guid: str
    kind: Literal["package", "element", "diagram", "attribute"]
    name: str | None
    type: str | None
    stereotype: str | None
    has_notes: bool
    has_children: bool
    link: LinkStatus | None = None
    change: ChangeMark | None = None
    icon: Icon = "other"


class AttributeRow(BaseModel):
    guid: str
    name: str | None
    type: str | None
    lower: str | None
    upper: str | None
    notes: str | None
    default: str | None
    link: LinkStatus
    classifier: str | None
    position: int


class ConnectorRef(BaseModel):
    guid: str
    type: str | None
    name: str | None
    source: str
    target: str
    source_role: str | None
    target_role: str | None
    source_card: str | None
    target_card: str | None


class Details(BaseModel):
    guid: str
    kind: str
    name: str | None
    qualified_name: str
    type: str | None
    stereotypes: list[str]
    notes: str | None
    fields: dict[str, Any]
    tags: dict[str, Any]
    package: str | None
    attributes: list[AttributeRow] = []
    literals: list[str] = []
    connectors: list[ConnectorRef] = []
    link: LinkStatus | None = None
    change: ChangeMark | None = None
    icon: Icon = "other"


class DiagramObject(BaseModel):
    element: str | None
    kind: str
    name: str | None
    stereotypes: list[str]
    rect: tuple[int, int, int, int]
    z: int
    notes: str | None
    attributes: list[AttributeRow] = []
    literals: list[str] = []
    off_diagram: int = 0
    #: CSS fill as the server renderer draws it: the object's EA fill, else its stereotype's; None for notes and
    #: dangling objects without an EA fill (the canvas uses its theme there).
    fill: str | None = None
    #: The name as EA shows it in the header, e.g. ``types::Name`` for an element from another package.
    display_name: str | None = None
    #: The placed element's change mark.
    change: ChangeMark | None = None
    icon: Icon = "other"


class DiagramEntry(BaseModel):
    """One row of the diagram list: where a diagram lives and whether the canvas can draw it."""

    guid: str
    name: str | None
    #: Qualified name of the owning package.
    package: str
    #: False: the client shows the server SVG.
    editable: bool
    change: ChangeMark | None = None


class DiagramLine(BaseModel):
    connector: str
    type: str
    source: str
    target: str
    source_role: str | None
    target_role: str | None
    source_card: str | None
    target_card: str | None
    name: str | None
    #: EA's ``Direction``: "Source -> Destination", "Destination -> Source", "Bi-Directional" or "Unspecified".
    direction: str | None = None
    #: The connector's stereotype, as EA stores it (the short name the server SVG writes).
    stereotype: str | None = None
    #: Texts the server SVG draws at the line's middle: the name above it, «stereotype» below it.
    mid_top: str | None = None
    mid_bottom: str | None = None


class DiagramView(BaseModel):
    guid: str
    name: str | None
    type: str
    stereotype: str | None
    package: str
    notes: str | None
    objects: list[DiagramObject]
    lines: list[DiagramLine]
    editable: bool


class SessionInfo(BaseModel):
    open: bool
    #: GUIDs of the focus packages.
    focus: list[str]
    policy: str | None
    #: Operations in the session's log.
    pending: int
    #: The model file changed on disk since the session opened: commit is refused.
    stale: bool
    #: The last operation is the browser's own (actor ``ui``), so undo may take it back.
    undoable: bool


class SessionOpen(BaseModel):
    focus: list[str] | None = None
    policy: str | None = None
    #: Replay a session saved in ``working.yaml``; without it a saved session is a 409.
    resume: bool = False


class OpRequest(BaseModel):
    op: str
    args: dict[str, Any] = {}


class OpOutcome(BaseModel):
    #: Position of the operation in the session's log (0-based).
    index: int
    #: The operation's result: the item it created or changed. For an undo, the undone operation's subject: the
    #: first item it created, else the item its target argument names (the log keeps no result GUID).
    guid: str | None
    warnings: list[str]
    #: GUIDs of the model items the operation touched.
    touched: list[str]


class CommitOutcome(BaseModel):
    #: Rows written.
    changed: int


class ChangeEntry(BaseModel):
    index: int
    op: str
    summary: str
    actor: str | None
    at: datetime
    touched: list[str]


EventType = Literal["op", "undo", "session", "commit", "discard", "stale"]


class Event(BaseModel):
    #: Increases by one with every event of the model.
    seq: int
    type: EventType
    model: str
    touched: list[str]
    actor: str | None
