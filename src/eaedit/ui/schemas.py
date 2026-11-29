"""Pydantic shapes of the browser UI's read model."""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from eaedit.session import FOLLOW_ONS_LEVEL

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


class LiteralRow(BaseModel):
    """An enumeration literal as the attribute grid edits it."""

    guid: str
    name: str | None
    notes: str | None
    position: int


class ConnectorRef(BaseModel):
    guid: str
    type: str | None
    name: str | None
    source: str
    target: str
    #: The names of the elements at the ends, so a list can say what the connector joins.
    source_name: str | None = None
    target_name: str | None = None
    source_role: str | None
    target_role: str | None
    source_card: str | None
    target_card: str | None


class ItemRef(BaseModel):
    """Another element, as a list in the details pane shows it."""

    guid: str
    name: str | None
    icon: Icon = "other"
    #: Qualified name of its package.
    package: str | None = None
    #: Connectors joining it to the element the details are for (``Details.related``).
    connectors: int = 0


class KindOption(BaseModel):
    #: What the kind select shows, e.g. ``struct  «idlStruct»``.
    label: str
    #: The stereotype name to send for this kind (``replace_stereotype`` new / ``add_stereotype`` name).
    stereotype: str


class Choice(BaseModel):
    """One option of a select the properties pane offers: what to send, and what to show."""

    value: str
    label: str


class Operand(BaseModel):
    """One operand of a combined fragment, as EA stores it: its GUID, guard (as typed) and height in px."""

    guid: str
    guard: str
    size: int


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
    #: The literals with their GUIDs and notes, for editing (``literals`` keeps the names the views show).
    literal_rows: list[LiteralRow] = []
    connectors: list[ConnectorRef] = []
    link: LinkStatus | None = None
    change: ChangeMark | None = None
    icon: Icon = "other"
    #: GUIDs of related items by role: ``package`` (the owning package; a package's parent), for an attribute
    #: ``owner``, ``classifier`` (the element it is typed by, when its Classifier is set), ``type`` (the element
    #: its type resolves to, by classifier or name) and ``association`` (its linked one), for a connector
    #: ``source``, ``target``, ``attribute`` (the attribute it is linked to) and, for an Association end linked to an
    #: attribute of its element (EA's "Link to Element Feature"), ``source_feature`` / ``target_feature``; that
    #: attribute's name is then in ``fields`` under the same key.
    refs: dict[str, str] = {}
    #: Elements with an attribute typed by this element, or generalizing it.
    used_by: list[ItemRef] = []
    #: Elements at the other end of this element's connectors, with how many connectors join them.
    related: list[ItemRef] = []
    #: The diagrams showing it, by package then name: an element's own placements, an attribute's owner's, a
    #: connector's (both ends shown and the link not hidden; a sequence message, its own diagram).
    diagrams: list[ItemRef] = []
    #: The model tree's nodes from a root down to its parent (GUIDs), to expand the tree to it; empty for a root
    #: package and for a connector, which the tree does not list.
    path: list[str] = []
    #: The IDL kinds an element can take, when the IDL layer applies to it (an eaidl config is attached, or the
    #: element already has an IDL kind stereotype); empty otherwise.
    kind_options: list[KindOption] = []
    #: The element's current IDL kind stereotype, as ``stereotypes`` lists it (the ``old`` of a replace); the
    #: option for it carries this same name. (``kind`` is taken: it says what the item is.)
    idl_kind: str | None = None
    #: A sequence message: the operations it can be bound to (``set_message_operation``), those of its target
    #: lifeline's classifier and of the classes it generalizes; empty otherwise. The bound one is ``refs.operation``,
    #: its arguments and assign-to ``fields.arguments`` / ``fields.assign_to``.
    operation_options: list[Choice] = []
    #: A sequence message (not on an XMI export, which offers no binding): ``unbound``, ``bound``, or ``missing``
    #: (bound to an operation that is gone or no longer its target's classifier's: rebind it; its arguments wait).
    operation_state: Literal["unbound", "bound", "missing"] | None = None
    #: A lifeline element (EA type ``Sequence``, or an ``Object`` instance): the classes it can be classified by
    #: (``set_classifier``); empty otherwise. The current one is ``refs.classifier``.
    classifier_options: list[Choice] = []
    #: A combined fragment: its operands top to bottom (empty when it has none); None for anything else.
    operands: list[Operand] | None = None


class Row(BaseModel):
    """One line of a compartment, exactly as the server SVG writes it (an attribute: ``+ name: type [0..*]``)."""

    text: str
    #: The attribute this row shows; None for other rows (a note line).
    attribute: str | None = None


class Compartment(BaseModel):
    """A run of rows below a class header, as the server renderer draws them, top to bottom.

    ``attributes``: attribute rows; a ``title`` (``::Owner``) heads the attributes inherited from Owner.
    ``stereotype-group``: attributes of one stereotype under their ``«stereotype»`` title. ``notes``: the class
    notes the placement shows (``Notes=1``), wrapped. ``literals``: enumeration literals (the renderer draws none
    for an EA Enumeration yet, so the server sends none)."""

    kind: Literal["attributes", "literals", "notes", "stereotype-group"]
    title: str | None = None
    rows: list[Row] = []


EndKind = Literal["none", "arrow", "filled-arrow", "triangle", "diamond", "filled-diamond"]


class End(BaseModel):
    """What the server renderer draws at one end of a connector."""

    kind: EndKind = "none"


#: How the canvas draws an object: a class box, a note, a generic box, or on a sequence diagram a lifeline (a head
#: box and a dashed line down to the bottom of its rect) or a combined fragment (a frame with its operator in a tab).
Shape = Literal["class", "note", "box", "lifeline", "fragment"]


class DiagramObject(BaseModel):
    element: str | None
    kind: str
    #: The canvas shape for ``kind`` (dangling objects: a box).
    shape: Shape = "box"
    name: str | None
    stereotypes: list[str]
    rect: tuple[int, int, int, int]
    z: int
    notes: str | None
    #: The placement's DUID (EA's ObjectStyle ``DUID``): names this object to the diagram ops when its element is
    #: placed more than once. None when the row has none.
    duid: str | None = None
    #: Below the header, top to bottom, as the server renderer draws them (empty for notes and other shapes).
    compartments: list[Compartment] = []
    #: The general class the server renderer names above the header (italic): a generalization target that is
    #: not on the diagram.
    parent_name: str | None = None
    #: Height the server renderer draws the box with: EA grows an undersized class to show all its attribute
    #: rows. ``rect`` stays the stored placement.
    drawn_height: int = 0
    off_diagram: int = 0
    #: CSS fill as the server renderer draws it: the object's EA fill, else its stereotype's; None for notes and
    #: dangling objects without an EA fill (the canvas uses its theme there).
    fill: str | None = None
    #: The name as EA shows it in the header, e.g. ``types::Name`` for an element from another package.
    display_name: str | None = None
    #: The placed element's change mark.
    change: ChangeMark | None = None
    icon: Icon = "other"
    #: A combined fragment's operands top to bottom, as the server renderer draws them (empty for other shapes).
    operands: list[Operand] = []


class DropChoice(BaseModel):
    """What an element dragged from the tree onto the diagram can become: the op to run, with the dragged element's
    GUID as ``element_arg`` and the drop point as ``at`` added by the client."""

    label: str
    op: str
    args: dict[str, Any]
    #: The argument the dragged element's GUID goes in.
    element_arg: str
    #: The element types (the tree's ``type``) it applies to; the client offers it only for those.
    types: list[str]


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
    #: Every stereotype on the connector, primary first, by its short name (the canvas's tooltip: «a, b» Type).
    stereotypes: list[str] = []
    #: Texts the server SVG draws at the line's middle: the name above it, «stereotype» below it.
    mid_top: str | None = None
    mid_bottom: str | None = None
    #: What the server renderer draws at the source and target end (arrowhead, triangle, diamond).
    source_end: End = End()
    target_end: End = End()
    #: The SVG dash array the server renderer draws the line with (``"5,3"``); None for a solid line.
    dash: str | None = None


class SequenceMessage(BaseModel):
    """A message on a sequence diagram, in its order (``SeqNo``)."""

    guid: str
    name: str | None
    #: The text the server renderer writes above the arrow: the name and its arguments, ``name(args)``.
    label: str
    #: The return value the renderer writes below the arrow; None for none.
    returns: str | None = None
    #: GUIDs of the elements whose lifelines it goes from and to (the same for a self message).
    source: str
    target: str
    #: Where the canvas draws it (px down the diagram). As stored, where the renderer draws it. The canvas assumes,
    #: until EA's own layout of a reorder is known, that the messages keep the renderer's places in their order, so
    #: a reordered message moves to its new place (the stored positions do not change; ``DiagramView.notice`` says
    #: so).
    y: int
    #: Its number on the diagram (``SeqNo``).
    order: int
    #: As the renderer reads it: a reply when ``PDATA4`` is ``1`` (EA's return mark) or ``PDATA1`` is ``Reply``, else
    #: from ``PDATA1`` (``Asynchronous`` or synchronous). A reply is drawn dashed.
    kind: Literal["sync", "async", "reply"]


class DiagramView(BaseModel):
    guid: str
    name: str | None
    type: str
    stereotype: str | None
    package: str
    #: GUIDs of the diagram's package, then of every package owning an element shown on it: the focus a session
    #: opened for an edit on the canvas takes.
    packages: list[str] = []
    notes: str | None
    objects: list[DiagramObject]
    lines: list[DiagramLine]
    #: A sequence diagram's messages, in their order (empty on other diagrams).
    messages: list[SequenceMessage] = []
    editable: bool
    #: Whether eaedit can make room above or left of the drawing (``shift_diagram``) for a shape dropped past the
    #: diagram's top-left corner: not on a sequence diagram.
    can_make_room: bool = True
    #: Something the user should know about how the diagram is shown (its view settings file is unreadable, so the
    #: defaults apply; a sequence diagram's stored message positions no longer fit its order or lifelines, so the
    #: Server SVG shows them elsewhere); None normally.
    notice: str | None = None
    #: What a dragged element of a listed type becomes when dropped (a choice the canvas offers): on a sequence
    #: diagram, a class as an instance or as itself. Other drops ``place`` the element.
    drops: list[DropChoice] = []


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
    #: With no session open: operations saved in the working file (a session from before a restart), which the
    #: browser offers to resume or discard. 0 when a session is open.
    saved: int
    #: The open session's id (``ChangeEntry.session_id``); None with no session open.
    session_id: str | None = None
    #: The follow-on rules the session runs (``Session.follow_ons``): 3 all; lower for one resumed from an older
    #: change file (2: the element-rename follow-on into attributes only; 1: no element-rename follow-on; 0: no
    #: attribute-link follow-ons either).
    follow_ons: int = FOLLOW_ONS_LEVEL
    #: Only in the answer to an open: a resume that stopped at a failing operation says so here.
    notice: str | None = None
    #: Only in the answer to an open: the file a resume that stopped at a failing operation kept the full log in.
    rejected: str | None = None


class ResumePreview(BaseModel):
    """What resuming the saved session (or replaying a stale one onto the new file) would keep."""

    #: Operations that would replay.
    kept: int
    #: Operations in the working file.
    total: int
    #: ``op <i> <call>: <reason>`` of the first operation that would fail; None when all would replay.
    failing: str | None
    #: The file the full log would be kept in; None when all would replay.
    rejected: str | None


class SessionOpen(BaseModel):
    focus: list[str] | None = None
    policy: str | None = None
    #: Replay a session saved in ``working.yaml``; without it a saved session is a 409. On an open session whose
    #: model changed on disk, replay it onto the new file.
    resume: bool = False
    #: Give the open session ``focus`` and ``policy`` (None: keep it), keeping its changes.
    refocus: bool = False


class OpRequest(BaseModel):
    op: str
    args: dict[str, Any] = {}


class OpOutcome(BaseModel):
    #: Position of the operation in the session's log (0-based).
    index: int
    #: The operation's result: the item it created or changed. For an undo, the undone operation's subject: the
    #: first item it created, else the item its target argument names (the log keeps no result GUID). None for a
    #: ``batch`` (see ``guids``).
    guid: str | None
    #: What the operation returned: ``[guid]``, or a ``batch``'s, one per operation in order (those returning
    #: nothing left out). Empty for an undo.
    guids: list[str] = []
    warnings: list[str]
    #: GUIDs of the model items the operation touched, and of the elements listing them (an attribute's element, a
    #: connector's ends).
    touched: list[str]


class Refusal(BaseModel):
    """Why eaedit refused an op (a 400)."""

    detail: str
    #: For an edit outside the session's focus: GUIDs of the packages a wider focus would need (else empty).
    outside: list[str] = []
    #: For a refused revert: the index (0-based, as ``GET changes`` numbers them) of the later change that depends on
    #: the reverted one; None otherwise.
    depends_on: int | None = None


class RevertRequest(BaseModel):
    """The change to revert as the caller lists it (``GET changes``), by its serial: if the change at that index is
    no longer this one (another tab undid or reverted one before it), the revert is refused (409) instead of taking
    back another. A serial is never given to another change of the session, not across a resume either."""

    serial: int
    #: The session the caller listed it in (``ChangeEntry.session_id``): a serial counts only in that one; a
    #: commit or discard ends it, and the next session numbers from 1 again. Another session: 409.
    session_id: str


class OpPreview(BaseModel):
    """What an operation would do, from running it and undoing it: nothing is kept, logged or announced."""

    warnings: list[str]
    #: As ``OpOutcome.touched``.
    touched: list[str]
    #: GUIDs of the model items the operation would delete (an attribute's linked association, say).
    deletes: list[str]


class CommitOutcome(BaseModel):
    #: Rows written.
    changed: int


class ChangeEntry(BaseModel):
    index: int
    #: Names the change for good (``POST ops/{index}/revert`` takes it); never reused in the session.
    serial: int
    #: The session this change belongs to; ``POST ops/{index}/revert`` takes it along with the serial.
    session_id: str
    op: str
    summary: str
    actor: str | None
    at: datetime
    touched: list[str]


#: How a review group's item differs from the model as the session started: inserted by the session, changed, or gone.
ReviewChangeKind = Literal["new", "modified", "deleted"]


class FieldChange(BaseModel):
    """One column a change wrote, as text (a reference as the name of what it refers to)."""

    field: str
    before: str | None
    after: str | None


class ChangeEffect(BaseModel):
    """One row a change wrote, as the review lists it under "What it changed"."""

    #: What the row is: element, attribute, connector, package, diagram, tag, stereotypes, placement (a shape on a
    #: diagram), line (a connector drawn on a diagram), else the table's name.
    what: str
    action: Literal["add", "delete", "change"]
    #: The item the row belongs to (an element, attribute, connector, package or diagram), when one does.
    item: str | None
    #: Its name: the item's, the tag's, the shown element's.
    name: str | None
    #: About the change's own item (its subject); False for what it changed besides (a follow-on).
    own: bool
    #: For a change, the columns it changed; for a tag added or deleted, its value.
    fields: list[FieldChange] = []


class ReviewChange(BaseModel):
    """One logged change, as the review lists it under its item."""

    index: int
    serial: int
    actor: str | None
    at: datetime
    summary: str
    op: str
    #: The item it is about (its group's, or for a layout change the element or note it moved), for the diagrams to ring.
    item: str | None = None
    #: What it did to that item, from the rows it wrote: added it (or placed it), deleted it (or took it off a
    #: diagram), changed it; ``model`` for a change about no item (its group is "Model").
    kind: Literal["add", "delete", "change", "model"]
    #: The rows it wrote, its own item's first.
    effects: list[ChangeEffect] = []
    #: GUIDs of the diagrams it affects: one showing an element it changed, one showing both ends of a connector it
    #: changed, one whose own row, objects or links it changed (as shown before or after the session).
    diagrams: list[str]


class ReviewGroup(BaseModel):
    """The changes about one item (an attribute's go to its element), in the order they ran."""

    guid: str
    #: ``model``: the one group of the changes about no item (``guid`` "", named "Model").
    kind: Literal["package", "element", "attribute", "connector", "diagram", "model"]
    #: As it is now; a deleted item's as it was before the session.
    name: str | None
    icon: Icon = "other"
    change: ReviewChangeKind
    changes: list[ReviewChange]
    #: The layout of one diagram (``guid``, ``name``): its changes only move, resize, place, hide or stack shapes and
    #: lines on it (``t_diagramobjects`` / ``t_diagramlinks`` rows), so the review folds them together.
    layout: bool = False


class IssueOut(BaseModel):
    """An integrity issue the session's changes would add."""

    severity: str
    rule: str
    message: str
    #: GUID of the item it is about, when it names one that still stands.
    item: str | None = None


class Review(BaseModel):
    #: Ordered by each group's first change.
    groups: list[ReviewGroup]
    issues: list[IssueOut]
    warnings: list[str]
    #: Packages (qualified names) the changes reach outside the session's focus.
    outside_focus: list[str]
    pending: int
    session_id: str | None = None
    #: A review-only session: the package under review, as ``<package directory>/<change file>`` (None for a live
    #: session).
    package: str | None = None
    #: A review-only session whose package did not replay in full: the first operation that failed, and why (the
    #: operations before it are the ones reviewed).
    failing: str | None = None


class ReviewMarks(BaseModel):
    """What differs on a diagram between the model as the session started and the session, by element (objects) and
    connector (lines and sequence messages) GUID: added (shown only after), changed (shown on both, and its row,
    attributes, tags, placement rows or link row differ), removed (shown only before)."""

    added: list[str] = []
    changed: list[str] = []
    removed: list[str] = []


class ReviewDiagram(BaseModel):
    #: The diagram on the side asked for; None when it does not exist there (a new diagram before, a deleted after).
    view: DiagramView | None
    marks: ReviewMarks


EventType = Literal["op", "undo", "revert", "session", "commit", "discard", "stale", "view", "comment"]


class TagInfo(BaseModel):
    name: str
    #: The catalogue's tag type (e.g. ``Boolean``, ``enumeration``), None when it gives none.
    type: str | None
    #: The allowed values of an enumeration tag.
    enum: list[str] | None
    default: str | None


class StereotypeInfo(BaseModel):
    fqname: str
    name: str
    #: EA metaclasses it applies to (``Class``, ``Attribute``, ``Package``, ...); empty: unknown.
    applies_to: list[str]
    tags: list[TagInfo]


class TypeOption(BaseModel):
    """A name an attribute may be typed with: a model classifier (with its GUID) or a primitive (no GUID)."""

    name: str
    guid: str | None
    qualified_name: str | None


class Catalogue(BaseModel):
    stereotypes: list[StereotypeInfo]
    primitives: list[str]
    types: list[TypeOption]


class Tool(BaseModel):
    """One toolbox entry: what the canvas runs when the user picks it and drops it (or drags between two shapes)."""

    id: str
    label: str
    icon: Icon
    kind: Literal["element", "note", "connector"]
    #: The eaedit operation to run; the client adds what the user chose (``at``, the clicked point, or ``source``
    #: and ``target``) to ``args``. An element tool's ``args`` carry ``label``: eaedit names the new element
    #: ``New<label><n>``.
    op: str
    args: dict[str, Any]
    #: False when eaedit has no EA-made sample of the thing and warns when writing it.
    verified: bool
    #: What eaedit warns about when writing it that ``verified`` does not say, as ``code: text`` (e.g.
    #: ``unusual-ends: ...``).
    warns: list[str] = []


class ToolSection(BaseModel):
    title: str
    items: list[Tool]
    #: Whether the toolbox shows the section folded at first (connectors the → handle also draws); the user can
    #: unfold it.
    folded: bool = False


class Toolbox(BaseModel):
    sections: list[ToolSection]
    #: Things the user should know about the toolbox, e.g. an IDL config that could not be read.
    warnings: list[str] = []


class DiagramViewSettings(BaseModel):
    """How one diagram is shown to this model's users; kept in a file next to the model, never in the model."""

    #: Keys of the connector pairs drawn apart instead of bundled.
    separate: list[Annotated[str, StringConstraints(max_length=500)]] = Field(default=[], max_length=1000)
    notes_on_shapes: bool = False


class Event(BaseModel):
    #: Increases by one with every event of the model.
    seq: int
    type: EventType
    model: str
    touched: list[str]
    actor: str | None
    #: How many items the change itself touched (``touched`` adds their neighbours): 0 for an edit that took the
    #: last change back, so neither is left; None when no item is counted (no item named, or not an edit).
    items: int | None = None


class TextErrorOut(BaseModel):
    """A problem in a text: 1-based line and column span, and what is wrong."""

    line: int
    col: int
    end_line: int
    end_col: int
    message: str


class PlanItemOut(BaseModel):
    """One change a text would make."""

    kind: Literal["create", "update", "delete", "rename", "place", "conflict"]
    #: GUID of what it changes (for a create, the GUID it will have); None for the package or diagram itself.
    target: str | None
    summary: str
    #: ``{op, args}`` operations, in the order they run.
    ops: list[dict[str, Any]]
    line: int | None
    #: Id of a rename pairing (or a retype by name); send it back in ``flips`` to plan it the other way.
    flip: str | None = None
    #: What sending ``flip`` back does ("as delete + add", "as new class (old stays)", "as rename", "turn off",
    #: "turn on"), for the button offering it; None without a flip.
    flip_label: str | None = None
    #: For a conflict (in a plan): the model's current text of the refused item, as the text view renders it; None
    #: when the model no longer has it, and for the notes.
    model_text: str | None = None
    #: For such a conflict: the item as the user's text has it (re-rendered), and the 1-based lines it spans in
    #: that text (the item's own lines, ``user_end_line`` inclusive), for "take the model's".
    user_text: str | None = None
    user_start_line: int | None = None
    user_end_line: int | None = None
    #: What "take the model's" puts in place of those lines: ``model_text``, then the user's comment lines that sat
    #: between parts of the item (a comment between a typedef and its docstring, or a class and a stub after it),
    #: kept just after it.
    take_text: str | None = None


class PlanResultOut(BaseModel):
    items: list[PlanItemOut]
    #: Apply only when there are none.
    errors: list[TextErrorOut]
    conflicts: list[PlanItemOut]
    warnings: list[TextErrorOut]


class TextView(BaseModel):
    text: str
    #: Fingerprints of what the text shows; send them back with the edited text.
    base: dict[str, str]
    scope: Literal["package", "diagram"]
    target: str
    #: The kind words a class header may name (``class X(Struct):``) in this model's text profile; none for a model
    #: without the stereotypes they stand for.
    kind_words: list[str] = []


class TextPlanRequest(BaseModel):
    text: str
    #: The ``base`` the text was loaded with (``TextView.base``); without it nothing is checked for conflicts, and
    #: every difference from the model is planned.
    base: dict[str, str] | None = None
    flips: list[str] = []


class TextApplyOutcome(BaseModel):
    #: How many plan items ran (``PlanResult.items`` without the conflicts), all in one ``batch`` operation; an
    #: item may hold several operations, and adding an attribute can plan a create and an attribute-order update.
    applied: int
    conflicts: list[PlanItemOut]
    #: The batch's outcome; None when nothing was left to apply.
    outcome: OpOutcome | None
    #: How many classes and typedefs the apply created.
    created: int = 0
    #: The text to edit on: the model's after the apply, but each refused (conflicting) item as the request's text
    #: has it, so the user's edits for those stay while everything else (another actor's changes, applied
    #: ``del`` lines) reads as the model does.
    text: str
    #: The model's own text after the apply (``text`` without the refused edits).
    model_text: str
    #: The base to edit on: the fingerprints of ``model_text``, except that a refused item keeps the one the
    #: request had, so its kept edits are refused again instead of overwriting what changed in the model.
    base: dict[str, str]


class TextRefusal(Refusal):
    """Why a text was not applied: its errors, with a one-line summary in ``detail``; a refusal for another reason
    (an op outside the session's focus, say) carries no ``errors``."""

    errors: list[TextErrorOut] | None = None


class IdlItem(BaseModel):
    """The IDL of one element or attribute. ``available`` is false when the workspace has no eaidl config; ``error``
    is eaidl's message when it failed; ``text`` is empty for an item with no IDL of its own; ``config`` is the name of
    the eaidl config the text came from."""

    available: bool
    text: str = ""
    error: str | None = None
    config: str | None = None


class IdlDiffOut(BaseModel):
    config: str
    unified: str = ""
    error: str | None = None


class IdlReview(BaseModel):
    available: bool
    diffs: list[IdlDiffOut] = []


#: A GUID as EA writes it: braces around 36 hex digits and dashes.
Guid = Annotated[str, StringConstraints(pattern=r"^\{[0-9A-Fa-f-]{36}\}$")]


class ChangeTarget(BaseModel):
    """A comment's change: its serial and session, as the change list and the review name it."""

    model_config = ConfigDict(extra="forbid")
    serial: int
    session_id: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class ItemTarget(BaseModel):
    """A comment's element (or other item), by GUID."""

    model_config = ConfigDict(extra="forbid")
    guid: Guid


class Comment(BaseModel):
    """A comment on a change or an item. It never goes into the model: it is kept in a file of its own."""

    id: str
    target: ChangeTarget | ItemTarget
    #: The display name the commenter gave (no logins: names are self-declared).
    author: str
    at: datetime
    text: str


#: Characters that reorder or hide text (bidi embeddings, overrides and isolates): a comment never carries them.
_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c")


def _cleaned(value: str, keep: str = "") -> str:
    """``value`` without control and format characters (bidi controls, zero-width marks) but those in ``keep``."""
    return "".join(c for c in value if c in keep or (c not in _BIDI and unicodedata.category(c) not in ("Cc", "Cf")))


class CommentIn(BaseModel):
    target: ChangeTarget | ItemTarget
    #: The commenter's display name, kept by the browser; one line, without control or bidi characters.
    name: Annotated[str, StringConstraints(max_length=100)]
    #: Without control characters (but line breaks and tabs) and without bidi controls.
    text: Annotated[str, StringConstraints(max_length=20_000)]

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(_cleaned(value).split())
        if not value:
            raise ValueError("a comment needs the commenter's name")
        return value

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        value = _cleaned(value, keep="\n\t").strip()
        if not value:
            raise ValueError("a comment needs a text")
        return value
